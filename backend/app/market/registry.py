"""장터 공용 저장소와 요청별 뷰 (두 사람 거래, F06).

매물·양수 희망·신청·대화·협의·인계는 서로 다른 두 사용자가 함께 봐야 하므로 세션 저장소가 아니라
``market_store``(메모리 또는 Postgres)에 둔다. 찜·시세 제보·알림은 지금처럼 세션 저장소에 남는다.

``MarketStore``는 세션 저장소와 같은 문서 메서드(list_docs/get_doc/put_doc/delete_doc/lock)를 주고,
공용 컬렉션은 **지금 사용자가 볼 수 있는 행만** 돌려준다.

- 사용자는 세션 저장소에 만든 불투명 식별자(``mku-…``)로 구분한다. 로그인해 게스트 세션이 계정
  세션으로 합쳐지면 이 문서도 함께 넘어가 소유권이 이어진다
- 식별자·세션 ID는 응답에 넣지 않는다. 화면에는 ``is_mine`` · ``my_role``만 준다
- 세션이 끝난(만료·삭제) 사용자의 매물은 다른 사람에게 보이지 않는다
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from psycopg.types.json import Jsonb

from app.approval.store import new_id

LISTING = "market_listing"
WANTED = "market_wanted"
APPLICATION = "market_application"
CHAT = "market_chat"
CHAT_MESSAGE = "market_chat_message"
NEGOTIATION = "market_negotiation"
HANDOVER = "market_handover"
IDENTITY = "market_identity"
# 제휴 항목·제휴 클릭/예약 기록 (B14·B15). 제휴 항목은 공개 목록이고, 이벤트는 운영 집계용이다.
PARTNER_OFFER = "market_partner_offer"
PARTNER_EVENT = "market_partner_event"
# 매칭 정확도 기록 (F06-04) — 성립한 매칭 쌍의 점수·결과. 집계에만 쓰고 개인 식별자는 넣지 않는다
MATCH_LOG = "market_match_log"

DEAL_COLLECTIONS = (APPLICATION, CHAT, CHAT_MESSAGE, NEGOTIATION, HANDOVER)
SHARED_COLLECTIONS = (LISTING, WANTED, *DEAL_COLLECTIONS, PARTNER_OFFER)

MARKET_SCHEMA = """
CREATE TABLE IF NOT EXISTS market_store (
    collection text NOT NULL,
    key text NOT NULL,
    body jsonb NOT NULL,
    created_at double precision NOT NULL,
    updated_at double precision NOT NULL,
    PRIMARY KEY (collection, key)
)
"""
# 여러 서버 프로세스가 같은 거래를 동시에 바꾸지 못하게 하는 advisory lock 번호
_LOCK_KEY = 7_406_005


class MarketRegistry:
    def __init__(self, pool: Any = None) -> None:
        self.pool = pool
        self._lock = threading.RLock()
        self._local = threading.local()
        self._data: dict[str, dict[str, dict[str, Any]]] = {}
        if pool is not None:
            with pool.connection() as conn:
                conn.execute(MARKET_SCHEMA)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """읽고-확인하고-쓰는 한 묶음을 직렬로 실행한다(같은 스레드에서 다시 들어와도 된다)."""
        with self._lock:
            if self.pool is None or getattr(self._local, "conn", None) is not None:
                yield
                return
            with self.pool.connection() as conn:
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
                self._local.conn = conn
                try:
                    yield
                finally:
                    self._local.conn = None

    @contextmanager
    def _conn(self) -> Iterator[Any]:
        current = getattr(self._local, "conn", None)
        if current is not None:
            yield current
            return
        with self.pool.connection() as conn:
            yield conn

    def get(self, collection: str, key: str) -> dict[str, Any] | None:
        if self.pool is None:
            with self._lock:
                return copy.deepcopy(self._data.get(collection, {}).get(key))
        with self._conn() as conn:
            row = conn.execute(
                "SELECT body FROM market_store WHERE collection = %s AND key = %s",
                (collection, key),
            ).fetchone()
        return dict(row[0]) if row is not None else None

    def list(self, collection: str) -> list[tuple[str, dict[str, Any]]]:
        """(key, 본문), 만든 순서."""
        if self.pool is None:
            with self._lock:
                return [(k, copy.deepcopy(v)) for k, v in self._data.get(collection, {}).items()]
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT key, body FROM market_store WHERE collection = %s ORDER BY created_at, key",
                (collection,),
            ).fetchall()
        return [(r[0], dict(r[1])) for r in rows]

    def put(self, collection: str, key: str, body: dict[str, Any]) -> None:
        if self.pool is None:
            with self._lock:
                self._data.setdefault(collection, {})[key] = copy.deepcopy(body)
            return
        now = time.time()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO market_store (collection, key, body, created_at, updated_at)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (collection, key)"
                " DO UPDATE SET body = EXCLUDED.body, updated_at = EXCLUDED.updated_at",
                (collection, key, Jsonb(body), now, now),
            )

    def delete(self, collection: str, key: str) -> bool:
        if self.pool is None:
            with self._lock:
                return self._data.get(collection, {}).pop(key, None) is not None
        with self._conn() as conn:
            row = conn.execute(
                "DELETE FROM market_store WHERE collection = %s AND key = %s RETURNING key",
                (collection, key),
            ).fetchone()
        return row is not None

    def clear(self) -> None:
        if self.pool is None:
            with self._lock:
                self._data = {}
            return
        with self._conn() as conn:
            conn.execute("DELETE FROM market_store")


def identities_of(session_store: Any) -> list[str]:
    """이 세션이 가진 장터 식별자. 로그인으로 세션이 합쳐졌으면 여러 개일 수 있다."""
    return [doc_id for doc_id, _v, _b in session_store.list_docs(IDENTITY)]


class MarketStore:
    """한 요청에서 쓰는 장터 저장소. 공용 컬렉션은 볼 수 있는 행만 보인다."""

    def __init__(self, registry: MarketRegistry, sessions: Any, session_id: str, session: Any):
        self.registry = registry
        self.sessions = sessions
        self.session = session
        with session.lock:
            ids = identities_of(session)
            created = not ids
            if created:
                ids = [new_id("mku")]
                session.put_doc(IDENTITY, ids[0], {"identity_id": ids[0]})
        self.ids = frozenset(ids)
        self.me = ids[0]
        for identity in ids:
            if (registry.get(IDENTITY, identity) or {}).get("session_id") != session_id:
                registry.put(IDENTITY, identity, {"session_id": session_id})
        if created:
            self._adopt_session_rows()

    def _adopt_session_rows(self) -> None:
        """예전에 세션 저장소에만 있던 매물·양수 희망을 옮긴다.

        그때의 동의는 '나만 보이는 목록' 기준이었으므로 공개하지 않고, 다시 동의받게 한다.
        """
        for collection in (LISTING, WANTED):
            for doc_id, _v, body in self.session.list_docs(collection):
                row = {**body, "owner_id": self.me, "consent_given_at": None, "published_at": None}
                if row.get("status") != "closed":
                    row["status"] = "draft"
                for consent in ("publish_consent", "consent_to_match", "match_consent"):
                    if consent in row:
                        row[consent] = False
                self.registry.put(collection, doc_id, row)
                self.session.delete_doc(collection, doc_id)

    @property
    def lock(self):
        return self.registry.transaction()

    # --- 권한 ---
    def is_mine(self, row: dict[str, Any]) -> bool:
        return row.get("owner_id") in self.ids

    def role_in(self, row: dict[str, Any]) -> str | None:
        """거래 행에서 내 역할. 당사자가 아니면 None."""
        if row.get("seller_id") in self.ids:
            return "seller"
        if row.get("buyer_id") in self.ids:
            return "buyer"
        return None

    def listing_agreed_elsewhere(
        self, listing_id: str, negotiation_id: str | None, application_id: str | None = None
    ) -> bool:
        """이 매물이 다른 구매자와 이미 합의됐는지. 상대가 누구인지·얼마인지는 알려 주지 않는다."""
        return any(
            r.get("listing_id") == listing_id
            and r.get("is_final")
            and k != negotiation_id
            and (application_id is None or r.get("application_id") != application_id)
            for k, r in self.registry.list(NEGOTIATION)
        )

    def _alive(self, identities: Iterable[str | None]) -> set[str]:
        wanted = {i for i in identities if i}
        if not wanted:
            return set()
        by_identity = {
            k: str(b["session_id"]) for k, b in self.registry.list(IDENTITY) if k in wanted
        }
        live = self.sessions.live_session_ids(set(by_identity.values()))
        return {i for i, sid in by_identity.items() if sid in live}

    def _visible(
        self, collection: str, rows: list[tuple[str, dict[str, Any]]]
    ) -> list[tuple[str, dict[str, Any]]]:
        if collection == PARTNER_OFFER:
            # B14: 제휴 항목은 모든 사용자에게 공개한다(숨김은 등록한 사람에게만 보인다)
            return [(k, r) for k, r in rows if not r.get("hidden") or self.is_mine(r)]
        if collection in DEAL_COLLECTIONS:
            return [(k, r) for k, r in rows if self.role_in(r) is not None]
        consent = "publish_consent" if collection == LISTING else "match_consent"
        public = {k for k, r in rows if r.get("status") == "active" and r.get(consent)}
        alive = self._alive(r.get("owner_id") for k, r in rows if k in public)
        in_deal: set[str] = set()
        if collection == LISTING and any(k not in public for k, _r in rows):
            # 거래가 끝나 닫힌 매물도 당사자는 계속 볼 수 있다
            in_deal = {str(b.get("listing_id")) for _i, _v, b in self.list_docs(APPLICATION)}
        return [
            (k, r)
            for k, r in rows
            if self.is_mine(r) or (k in public and r.get("owner_id") in alive) or k in in_deal
        ]

    # --- 문서 메서드 (세션 저장소와 같은 모양) ---
    def list_docs(self, kind: str) -> list[tuple[str, int, dict[str, Any]]]:
        if kind not in SHARED_COLLECTIONS:
            return self.session.list_docs(kind)
        return [(k, 1, r) for k, r in self._visible(kind, self.registry.list(kind))]

    def get_doc(self, kind: str, doc_id: str) -> tuple[int, dict[str, Any]] | None:
        if kind not in SHARED_COLLECTIONS:
            return self.session.get_doc(kind, doc_id)
        row = self.registry.get(kind, doc_id)
        if row is None or not self._visible(kind, [(doc_id, row)]):
            return None
        return 1, row

    def put_doc(
        self, kind: str, doc_id: str, body: dict[str, Any], expected_version: int | None = None
    ) -> int:
        if kind not in SHARED_COLLECTIONS:
            return self.session.put_doc(kind, doc_id, body, expected_version=expected_version)
        self.registry.put(kind, doc_id, body)
        return 1

    def delete_doc(self, kind: str, doc_id: str) -> bool:
        if kind not in SHARED_COLLECTIONS:
            return self.session.delete_doc(kind, doc_id)
        return self.registry.delete(kind, doc_id)

    # --- 알림 ---
    def notify(self, identity: str | None, record: dict[str, Any]) -> bool | None:
        """그 사용자의 알림함에 넣는다. 새로 넣음 True · 이미 있음 False · 세션이 끝남 None."""
        from app.notifications.store import put_notification

        if identity in self.ids:
            return put_notification(self.session, record)
        if not identity or identity not in self._alive([identity]):
            return None
        session_id = (self.registry.get(IDENTITY, identity) or {}).get("session_id")
        target = self.sessions.store_for_session_id(session_id)
        return put_notification(target, record) if target is not None else None


def purge_identities(registry: MarketRegistry, identities: Iterable[str]) -> dict[str, int]:
    """계정 삭제·내 데이터 지우기 때 이 사용자의 장터 데이터를 정리한다.

    매물·양수 희망과 내가 쓴 문구는 지운다. 상대방의 거래 기록은 남기되 내 식별자를 지우고,
    끝나지 않은 신청·협의는 닫는다. 상대방이 쓴 메시지는 건드리지 않는다.
    """
    ids = set(identities)
    out = {
        "listings_deleted": 0,
        "wanted_deleted": 0,
        "deals_anonymized": 0,
        "messages_deleted": 0,
        "match_logs_deleted": 0,
        "partner_events_anonymized": 0,
    }
    if not ids:
        return out
    with registry.transaction():
        owned_listing_ids = {
            str(row.get("listing_id"))
            for _k, row in registry.list(LISTING)
            if row.get("owner_id") in ids
        }
        owned_wanted_ids = {
            str(row.get("wanted_id"))
            for _k, row in registry.list(WANTED)
            if row.get("owner_id") in ids
        }
        for collection, counter in ((LISTING, "listings_deleted"), (WANTED, "wanted_deleted")):
            for key, row in registry.list(collection):
                if row.get("owner_id") in ids:
                    registry.delete(collection, key)
                    out[counter] += 1
        for collection in DEAL_COLLECTIONS:
            for key, row in registry.list(collection):
                roles = [r for r in ("seller", "buyer") if row.get(f"{r}_id") in ids]
                if not roles:
                    continue
                if collection == CHAT_MESSAGE and row.get("sender") in roles:
                    registry.delete(collection, key)
                    out["messages_deleted"] += 1
                    continue
                for role in roles:
                    row[f"{role}_id"] = None
                    if collection == HANDOVER:
                        row["confirmations"][role]["note"] = None
                if collection == APPLICATION:
                    if "buyer" in roles:
                        row["message"] = None
                    if row.get("status") == "pending":
                        row["status"] = "rejected"
                elif collection == CHAT:
                    row.update(status="blocked", blocked=True)
                elif collection == NEGOTIATION and not row.get("is_final"):
                    row["status"] = "declined"
                elif collection == HANDOVER and row.get("created_by") in roles:
                    row["note"] = None
                registry.put(collection, key, row)
                out["deals_anonymized"] += 1
        for key, row in registry.list(MATCH_LOG):
            if (
                str(row.get("listing_id") or "") in owned_listing_ids
                or str(row.get("wanted_id") or "") in owned_wanted_ids
                or row.get("decided_by_identity") in ids
            ):
                registry.delete(MATCH_LOG, key)
                out["match_logs_deleted"] += 1
        # 제휴 클릭·예약은 건수만 남기고, 누가 남겼는지와 메모는 지운다
        for key, row in registry.list(PARTNER_EVENT):
            if row.get("owner_id") in ids:
                row.update(
                    owner_id=None, visitor_id=f"deleted-{key}", idempotency_key=None, note=None
                )
                registry.put(PARTNER_EVENT, key, row)
                out["partner_events_anonymized"] += 1
        for identity in ids:
            registry.delete(IDENTITY, identity)
    return out


__all__ = [
    "APPLICATION",
    "CHAT",
    "CHAT_MESSAGE",
    "DEAL_COLLECTIONS",
    "HANDOVER",
    "IDENTITY",
    "LISTING",
    "MARKET_SCHEMA",
    "MATCH_LOG",
    "NEGOTIATION",
    "SHARED_COLLECTIONS",
    "WANTED",
    "MarketRegistry",
    "MarketStore",
    "identities_of",
    "purge_identities",
]
