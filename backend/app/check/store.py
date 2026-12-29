"""비회원 점검 기록·공유 토큰 저장소.

세션 저장소와 달리 로그인 전(쿠키 없음)에도 점검 결과를 돌려줘야 하므로 별도 저장소를 쓴다.
- 메모리: ``CheckRegistry()`` (기본, 테스트·개발)
- Postgres: ``CheckRegistry(pool)`` (DATABASE_URL이 있을 때 ``public_checks`` 테이블에 영속)

비회원 점검은 **기본으로 영속 저장하지 않는다** (P0):
- ``GuestCheckCache`` — 프로세스 메모리에만 TTL(--guest check ttl) 동안 보관하는 임시 캐시.
  소유 브라우저에 발급한 1회성 쿠키(``kch_check``)의 해시와 묶어 다른 클라이언트의 재사용을 막는다.
  만료되면 410 check_expired로 거절하고 정리한다.
- ``CheckRegistry`` — 공유 토큰만 둔다. 비회원 기본 점검은 넣지 않는다.
check_id는 추측할 수 없는 값(``chk-`` + 토큰)이라 일회성 접근 키 역할을 하고,
공유 토큰은 만료일·조회수를 따로 가진다.
"""

from __future__ import annotations

import copy
import hashlib
import secrets
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

from psycopg.types.json import Jsonb

COLLECTION_CHECK = "check"
COLLECTION_SHARE = "share"
# 확장 컬렉션(B09 퍼널 이벤트·B10 A/B 배정·노출·전환·B12 점검→목표 초안)
COLLECTION_FUNNEL = "funnel_event"
COLLECTION_EXPERIMENT = "experiment_doc"
COLLECTION_GOAL_DRAFT = "check_goal_draft"
GUEST_ACCESS_COOKIE = "kch_check"
SCHEMA = """
CREATE TABLE IF NOT EXISTS public_checks (
    collection text NOT NULL,
    key text NOT NULL,
    body jsonb NOT NULL,
    updated_at double precision NOT NULL,
    PRIMARY KEY (collection, key)
)
"""
# 비회원 점검 임시 캐시(TTL)의 PostgreSQL 공유 테이블 (DATABASE_URL이 있을 때)
GUEST_SCHEMA = """
CREATE TABLE IF NOT EXISTS guest_checks (
    check_id text PRIMARY KEY,
    body jsonb NOT NULL,
    access_hash text,
    expires_at double precision NOT NULL,
    created_at double precision NOT NULL
)
"""


class CheckRegistry:
    def __init__(self, pool: Any = None) -> None:
        self.pool = pool
        self.lock = threading.RLock()
        self._data: dict[str, dict[str, dict[str, Any]]] = {
            COLLECTION_CHECK: {},
            COLLECTION_SHARE: {},
            COLLECTION_FUNNEL: {},
            COLLECTION_EXPERIMENT: {},
            COLLECTION_GOAL_DRAFT: {},
        }
        if pool is not None:
            with pool.connection() as conn:
                conn.execute(SCHEMA)

    def _get(self, collection: str, key: str) -> dict[str, Any] | None:
        if self.pool is None:
            with self.lock:
                hit = self._data[collection].get(key)
                return copy.deepcopy(hit) if hit is not None else None
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT body FROM public_checks WHERE collection = %s AND key = %s",
                (collection, key),
            ).fetchone()
        return copy.deepcopy(dict(row[0])) if row is not None else None

    def _put(self, collection: str, key: str, body: dict[str, Any]) -> None:
        if self.pool is None:
            with self.lock:
                self._data[collection][key] = copy.deepcopy(body)
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO public_checks (collection, key, body, updated_at)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (collection, key)"
                " DO UPDATE SET body = EXCLUDED.body, updated_at = EXCLUDED.updated_at",
                (collection, key, Jsonb(body), time.time()),
            )

    def save_check(self, record: dict[str, Any]) -> None:
        self._put(COLLECTION_CHECK, record["check_id"], record)

    def get_check(self, check_id: str) -> dict[str, Any] | None:
        return self._get(COLLECTION_CHECK, check_id)

    def update_check(
        self, check_id: str, fn: Callable[[dict[str, Any]], dict[str, Any]]
    ) -> dict[str, Any] | None:
        with self.lock:
            cur = self._get(COLLECTION_CHECK, check_id)
            if cur is None:
                return None
            nxt = fn(cur)
            self._put(COLLECTION_CHECK, check_id, nxt)
            return copy.deepcopy(nxt)

    def save_share(self, share: dict[str, Any]) -> None:
        self._put(COLLECTION_SHARE, share["token"], share)

    def get_share(self, token: str) -> dict[str, Any] | None:
        return self._get(COLLECTION_SHARE, token)

    def list_shares(self) -> list[dict[str, Any]]:
        if self.pool is None:
            with self.lock:
                return [copy.deepcopy(v) for v in self._data[COLLECTION_SHARE].values()]
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT body FROM public_checks WHERE collection = %s", (COLLECTION_SHARE,)
            ).fetchall()
        return [copy.deepcopy(dict(r[0])) for r in rows]

    def increment_share_views(self, token: str) -> dict[str, Any] | None:
        with self.lock:
            cur = self._get(COLLECTION_SHARE, token)
            if cur is None:
                return None
            cur["views"] = int(cur.get("views") or 0) + 1
            self._put(COLLECTION_SHARE, token, cur)
            return cur

    def delete_share(self, token: str) -> bool:
        """공유 링크 1건을 통째로 지운다(계정·세션 삭제·비회원 점검 만료 정리)."""
        if self.pool is None:
            with self.lock:
                return self._data[COLLECTION_SHARE].pop(token, None) is not None
        with self.lock, self.pool.connection() as conn:
            cur = conn.execute(
                "DELETE FROM public_checks WHERE collection = %s AND key = %s",
                (COLLECTION_SHARE, token),
            )
            return bool(cur.rowcount)

    def delete_owned_shares(
        self,
        *,
        user_ids: Iterable[str | None] = (),
        session_ids: Iterable[str | None] = (),
        check_ids: Iterable[str | None] = (),
    ) -> list[str]:
        """계정·세션이 지워질 때 그 사용자의 점검 공유 링크를 통째로 지운다 (S-16).

        소유 표시(`owner_user_id`·`owner_session_id`)나 그 사용자의 점검(`check_id`)으로 찾는다.
        반환: 지운 공유 토큰 목록(응답 캐시 무효화에 쓴다).
        """
        uids = {str(u) for u in user_ids if u}
        sids = {str(s) for s in session_ids if s}
        cids = {str(c) for c in check_ids if c}
        if not (uids or sids or cids):
            return []
        tokens = []
        for share in self.list_shares():
            owner_user = str(share.get("owner_user_id") or "")
            owner_session = str(share.get("owner_session_id") or "")
            check_id = str(share.get("check_id") or "")
            if (
                (owner_user and owner_user in uids)
                or (owner_session and owner_session in sids)
                or (check_id and check_id in cids)
            ):
                token = str(share.get("token") or "")
                if token:
                    tokens.append(token)
        return [t for t in tokens if self.delete_share(t)]

    def transfer_guest_shares(self, *, guest_session_id: str, user_id: str, session_id: str) -> int:
        """게스트로 만든 점검 공유 링크를 로그인한 계정으로 옮긴다 (S-16).

        기존 계정에 로그인하면 게스트 세션이 사라진다. 옮기지 않으면 그 계정을 지울 때 못 찾는다.
        """
        owner = {"owner_user_id": user_id, "owner_session_id": session_id}
        if self.pool is None:
            with self.lock:
                mine = [
                    s
                    for s in self._data[COLLECTION_SHARE].values()
                    if s.get("owner_session_id") == guest_session_id
                ]
                for share in mine:
                    share.update(owner)
            return len(mine)
        with self.lock, self.pool.connection() as conn:
            return conn.execute(
                "UPDATE public_checks SET body = body || %s"
                " WHERE collection = %s AND body->>'owner_session_id' = %s",
                (Jsonb(owner), COLLECTION_SHARE, guest_session_id),
            ).rowcount

    # ---- 확장 컬렉션 공용 읽기/쓰기 (퍼널·실험·목표 초안) ------------------------------
    def put_kv(self, collection: str, key: str, body: dict[str, Any]) -> None:
        """collection이 위 상수 중 하나일 때만 저장한다(임의 테이블 오염 방지)."""
        if collection not in (
            COLLECTION_FUNNEL,
            COLLECTION_EXPERIMENT,
            COLLECTION_GOAL_DRAFT,
        ):
            raise ValueError(f"허용되지 않은 컬렉션: {collection!r}")
        with self.lock:
            self._put(collection, key, body)

    def get_kv(self, collection: str, key: str) -> dict[str, Any] | None:
        if collection not in (
            COLLECTION_FUNNEL,
            COLLECTION_EXPERIMENT,
            COLLECTION_GOAL_DRAFT,
        ):
            raise ValueError(f"허용되지 않은 컬렉션: {collection!r}")
        return self._get(collection, key)

    def list_kv(self, collection: str) -> list[dict[str, Any]]:
        if collection not in (
            COLLECTION_FUNNEL,
            COLLECTION_EXPERIMENT,
            COLLECTION_GOAL_DRAFT,
        ):
            raise ValueError(f"허용되지 않은 컬렉션: {collection!r}")
        if self.pool is None:
            with self.lock:
                return [copy.deepcopy(v) for v in self._data[collection].values()]
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT body FROM public_checks WHERE collection = %s", (collection,)
            ).fetchall()
        return [copy.deepcopy(dict(r[0])) for r in rows]

    def clear(self) -> None:
        if self.pool is None:
            with self.lock:
                self._data = {
                    COLLECTION_CHECK: {},
                    COLLECTION_SHARE: {},
                    COLLECTION_FUNNEL: {},
                    COLLECTION_EXPERIMENT: {},
                    COLLECTION_GOAL_DRAFT: {},
                }
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM public_checks")


def _token_hash(token: str | None) -> str | None:
    if not token:
        return None
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


class GuestCheckCache:
    """비회원 점검 임시 캐시(TTL·소유 토큰 바인딩). 영속 저장하지 않는다.

    - pool이 없으면 프로세스 메모리에만 둔다(기본, 테스트·키 없는 시연).
    - pool(PostgreSQL)이 있으면 ``guest_checks`` 공유 테이블에 둔다 — 여러 워커·재시작을 넘어
      같은 TTL·소유 토큰 규칙을 유지한다(디스크 영속이 아니라 TTL이 지나면 만료·삭제된다).
    - 저장: ``put(record, access_token)`` — 만료 시각과 소유 토큰 해시를 함께 둔다
    - 조회: ``get(check_id, access_token)`` → ("ok"|"expired"|"missing", record|None)
      토큰이 없거나 다르면 "missing"으로 본다(존재 여부를 흘리지 않는다)
    - 만료된 항목은 410을 알려 줄 수 있게 잠시(grace) 두었다가 정리한다
    - 상한(max_entries)을 넘으면 만료된 것 → 가장 오래된 것 순으로 지운다
    """

    GRACE_S = 3600.0

    def __init__(
        self,
        ttl_s: int = 1800,
        *,
        max_entries: int = 2000,
        clock: Callable[[], float] | None = None,
        pool: Any = None,
    ) -> None:
        self.ttl_s = max(int(ttl_s), 1)
        self.max_entries = max(int(max_entries), 1)
        self.pool = pool
        # 메모리는 monotonic, PostgreSQL은 벽시계(epoch)를 쓴다 — 워커 사이·재시작 뒤에도 같은 시각.
        if clock is None:
            clock = time.time if pool is not None else time.monotonic
        self.clock = clock
        self.lock = threading.RLock()
        self._data: dict[str, dict[str, Any]] = {}
        # 비회원 점검이 만료돼 지워질 때 그 check_id를 알려 줄 콜백(공유 링크 즉시 파기, S-16)
        self.on_expired: Callable[[list[str]], object] | None = None
        if pool is not None:
            with pool.connection() as conn:
                conn.execute(GUEST_SCHEMA)

    def _notify_expired(self, check_ids: list[str]) -> None:
        if not check_ids or self.on_expired is None:
            return
        try:
            self.on_expired(check_ids)
        except Exception:  # noqa: BLE001 — 정리 실패가 캐시 동작을 막지 않는다
            pass

    def _purge_locked(self) -> list[str]:
        now = self.clock()
        dead = [cid for cid, e in self._data.items() if now - e["expires_at"] > self.GRACE_S]
        for cid in dead:
            self._data.pop(cid, None)
        if len(self._data) > self.max_entries:
            # 만료된 것 먼저, 그다음 오래된 것부터
            order = sorted(
                self._data.items(),
                key=lambda kv: (kv[1]["expires_at"] > now, kv[1]["created_at"]),
            )
            overflow = len(self._data) - self.max_entries
            for cid, _e in order[:overflow]:
                self._data.pop(cid, None)
                dead.append(cid)
        return dead

    def _pg_purge(self, conn, now: float) -> list[str]:
        rows = conn.execute(
            "DELETE FROM guest_checks WHERE expires_at < %s RETURNING check_id",
            (now - self.GRACE_S,),
        ).fetchall()
        return [str(r[0]) for r in rows]

    def _pg_purge_overflow(self, conn, now: float) -> list[str]:
        # 상한 초과: 만료된 것 → 오래된 것부터 지운다 (살아 있는 최신 max_entries건만 유지)
        rows = conn.execute(
            "DELETE FROM guest_checks WHERE check_id IN ("
            " SELECT check_id FROM guest_checks ORDER BY (expires_at > %s) DESC, created_at DESC"
            " OFFSET %s) RETURNING check_id",
            (now, self.max_entries),
        ).fetchall()
        return [str(r[0]) for r in rows]

    def put(
        self,
        record: dict[str, Any],
        access_token: str | None,
        *,
        ttl_s: int | None = None,
    ) -> dict[str, Any]:
        """임시 캐시에 넣고 ``expires_at``(ISO)을 붙인 사본을 돌려준다."""
        from datetime import timedelta

        from app.v15.common import now_kst

        ttl = max(int(ttl_s or self.ttl_s), 1)
        now = self.clock()
        expires_at = now + ttl
        expires_iso = (now_kst() + timedelta(seconds=ttl)).isoformat()
        rec = copy.deepcopy(record)
        rec["storage"] = "ephemeral_guest_ttl"
        rec["expires_at"] = expires_iso
        rec["ttl_s"] = ttl
        if self.pool is None:
            with self.lock:
                self._data[rec["check_id"]] = {
                    "record": rec,
                    "access_hash": _token_hash(access_token),
                    "expires_at": expires_at,
                    "created_at": now,
                }
                expired = self._purge_locked()
            self._notify_expired(expired)
            return copy.deepcopy(rec)
        with self.lock, self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO guest_checks"
                " (check_id, body, access_hash, expires_at, created_at)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (check_id) DO UPDATE SET"
                " body = EXCLUDED.body, access_hash = EXCLUDED.access_hash,"
                " expires_at = EXCLUDED.expires_at, created_at = EXCLUDED.created_at",
                (rec["check_id"], Jsonb(rec), _token_hash(access_token), expires_at, now),
            )
            expired = self._pg_purge(conn, now) + self._pg_purge_overflow(conn, now)
        self._notify_expired(expired)
        return copy.deepcopy(rec)

    def _pg_row(self, check_id: str, *, lock: bool = False):
        sql = "SELECT body, access_hash, expires_at FROM guest_checks WHERE check_id = %s"
        if lock:
            sql += " FOR UPDATE"
        with self.pool.connection() as conn:
            return conn.execute(sql, (check_id,)).fetchone()

    def get(self, check_id: str, access_token: str | None) -> tuple[str, dict[str, Any] | None]:
        if self.pool is None:
            with self.lock:
                expired = self._purge_locked()
                self._notify_expired(expired)
                entry = self._data.get(check_id)
                if entry is None:
                    return "missing", None
                supplied = _token_hash(access_token)
                stored = entry.get("access_hash")
                if not supplied or not stored or not secrets.compare_digest(supplied, stored):
                    return "missing", None
                if self.clock() >= entry["expires_at"]:
                    return "expired", None
                return "ok", copy.deepcopy(entry["record"])
        row = self._pg_row(check_id)
        if row is None:
            return "missing", None
        body, stored, expires_at = row
        supplied = _token_hash(access_token)
        if not supplied or not stored or not secrets.compare_digest(supplied, str(stored)):
            return "missing", None
        if self.clock() >= float(expires_at):
            return "expired", None
        return "ok", copy.deepcopy(dict(body))

    def update(
        self,
        check_id: str,
        access_token: str | None,
        fn: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> tuple[str, dict[str, Any] | None]:
        if self.pool is None:
            with self.lock:
                entry = self._data.get(check_id)
                if entry is None:
                    return "missing", None
                supplied = _token_hash(access_token)
                stored = entry.get("access_hash")
                if not supplied or not stored or not secrets.compare_digest(supplied, stored):
                    return "missing", None
                if self.clock() >= entry["expires_at"]:
                    return "expired", None
                nxt = fn(copy.deepcopy(entry["record"]))
                entry["record"] = copy.deepcopy(nxt)
                return "ok", copy.deepcopy(nxt)
        # 여러 워커가 동시에 같은 점검을 바꾸면 한 줄씩 직렬화한다 (SELECT ... FOR UPDATE)
        with self.lock, self.pool.connection() as conn:
            row = conn.execute(
                "SELECT body, access_hash, expires_at FROM guest_checks"
                " WHERE check_id = %s FOR UPDATE",
                (check_id,),
            ).fetchone()
            if row is None:
                return "missing", None
            body, stored, expires_at = row
            supplied = _token_hash(access_token)
            if not supplied or not stored or not secrets.compare_digest(supplied, str(stored)):
                return "missing", None
            if self.clock() >= float(expires_at):
                return "expired", None
            nxt = fn(copy.deepcopy(dict(body)))
            conn.execute(
                "UPDATE guest_checks SET body = %s WHERE check_id = %s", (Jsonb(nxt), check_id)
            )
            return "ok", copy.deepcopy(nxt)

    def delete(self, check_id: str) -> bool:
        """승계·만료·삭제 때 임시 레코드를 실제로 지운다."""
        if self.pool is None:
            with self.lock:
                return self._data.pop(check_id, None) is not None
        with self.lock, self.pool.connection() as conn:
            cur = conn.execute("DELETE FROM guest_checks WHERE check_id = %s", (check_id,))
            return cur.rowcount > 0

    def pop_for_claim(
        self, check_id: str, access_token: str | None
    ) -> tuple[str, dict[str, Any] | None]:
        """소유 쿠키를 확인하고 임시 점검을 원자적으로 1회 이관한다.

        check_id는 식별자일 뿐 소유권 증빙이 아니다. 조회와 동일하게
        access_hash를 검증하고, 다르면 존재 여부도 노출하지 않는다.
        """
        supplied = _token_hash(access_token)
        if not supplied:
            return "missing", None
        if self.pool is None:
            with self.lock:
                entry = self._data.get(check_id)
                if entry is None:
                    return "missing", None
                stored = entry.get("access_hash")
                if not stored or not secrets.compare_digest(supplied, stored):
                    return "missing", None
                if self.clock() >= entry["expires_at"]:
                    return "expired", None
                rec = copy.deepcopy(entry["record"])
                self._data.pop(check_id, None)
                return "ok", rec
        with self.lock, self.pool.connection() as conn:
            row = conn.execute(
                "SELECT body, access_hash, expires_at FROM guest_checks"
                " WHERE check_id = %s FOR UPDATE",
                (check_id,),
            ).fetchone()
            if row is None:
                return "missing", None
            body, stored, expires_at = row
            if not stored or not secrets.compare_digest(supplied, str(stored)):
                return "missing", None
            if self.clock() >= float(expires_at):
                return "expired", None
            conn.execute("DELETE FROM guest_checks WHERE check_id = %s", (check_id,))
            return "ok", copy.deepcopy(dict(body))

    def peek(self, check_id: str) -> dict[str, Any] | None:
        """소유 토큰 검사 없이 서버 내부용(공유 리포트 paid 재평가)으로 현재 레코드를 본다.

        외부 응답에 직접 싣지 않는다. 만료된 레코드는 None.
        """
        if self.pool is None:
            with self.lock:
                entry = self._data.get(check_id)
                if entry is None:
                    return None
                if self.clock() >= entry["expires_at"]:
                    return None
                return copy.deepcopy(entry["record"])
        row = self._pg_row(check_id)
        if row is None or self.clock() >= float(row[2]):
            return None
        return copy.deepcopy(dict(row[0]))

    def exists(self, check_id: str) -> bool:
        if self.pool is None:
            with self.lock:
                return check_id in self._data
        return self._pg_row(check_id) is not None

    def count(self) -> int:
        if self.pool is None:
            with self.lock:
                return len(self._data)
        with self.pool.connection() as conn:
            row = conn.execute("SELECT count(*) FROM guest_checks").fetchone()
        return int(row[0]) if row else 0

    def clear(self) -> None:
        if self.pool is None:
            with self.lock:
                self._data = {}
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM guest_checks")


__all__ = ["GUEST_ACCESS_COOKIE", "GUEST_SCHEMA", "CheckRegistry", "GuestCheckCache"]
