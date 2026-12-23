"""자동 수집 저장소 (InMemory + Postgres DDL).

세션 저장소와 별도로 수신 토큰·이벤트·타임라인·중복표를 보관한다.
- 메모리: ``IngestRegistry()``
- Postgres: ``IngestRegistry(pool)`` → ``ingest_store`` 테이블(컬렉션 + key + JSONB)에 영속

컬렉션:
- ``token``    key = 토큰 해시(SHA-256 hex). 원문 토큰은 저장하지 않는다.
- ``event``    key = event_id. 마스킹된 근거·분류 결과만.
- ``timeline`` key = timeline_id. 사람(sender_name)별 누적 기록.
- ``dedupe``   key = 중복 판별 키. 같은 external_id가 다시 오면 기존 event_id를 돌려준다.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Iterable
from typing import Any

from psycopg.types.json import Jsonb

COLLECTIONS = ("token", "event", "timeline", "dedupe")

INGEST_SCHEMA = """
CREATE TABLE IF NOT EXISTS ingest_store (
    collection text NOT NULL,
    key text NOT NULL,
    body jsonb NOT NULL,
    updated_at double precision NOT NULL,
    PRIMARY KEY (collection, key)
)
"""


class IngestRegistry:
    def __init__(self, pool: Any = None) -> None:
        self.pool = pool
        self.lock = threading.RLock()
        self._data: dict[str, dict[str, dict[str, Any]]] = {c: {} for c in COLLECTIONS}
        if pool is not None:
            with pool.connection() as conn:
                conn.execute(INGEST_SCHEMA)

    # --- 기본 읽기·쓰기 ---
    def get(self, collection: str, key: str) -> dict[str, Any] | None:
        if self.pool is None:
            with self.lock:
                hit = self._data[collection].get(key)
                return copy.deepcopy(hit) if hit is not None else None
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT body FROM ingest_store WHERE collection = %s AND key = %s",
                (collection, key),
            ).fetchone()
        return copy.deepcopy(dict(row[0])) if row is not None else None

    def put(self, collection: str, key: str, body: dict[str, Any]) -> None:
        if self.pool is None:
            with self.lock:
                self._data[collection][key] = copy.deepcopy(body)
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO ingest_store (collection, key, body, updated_at)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (collection, key)"
                " DO UPDATE SET body = EXCLUDED.body, updated_at = EXCLUDED.updated_at",
                (collection, key, Jsonb(body), time.time()),
            )

    def keys(self, collection: str) -> list[str]:
        """컬렉션의 키 목록 (토큰 레코드는 해시 키로 저장돼 키를 먼저 찾을 때 쓴다)."""
        if self.pool is None:
            with self.lock:
                return list(self._data[collection].keys())
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT key FROM ingest_store WHERE collection = %s ORDER BY key", (collection,)
            ).fetchall()
        return [r[0] for r in rows]

    def delete(self, collection: str, key: str) -> bool:
        if self.pool is None:
            with self.lock:
                return self._data[collection].pop(key, None) is not None
        with self.lock, self.pool.connection() as conn:
            cur = conn.execute(
                "DELETE FROM ingest_store WHERE collection = %s AND key = %s",
                (collection, key),
            )
            return cur.rowcount > 0

    def list(self, collection: str) -> list[dict[str, Any]]:
        if self.pool is None:
            with self.lock:
                return [copy.deepcopy(v) for v in self._data[collection].values()]
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT body FROM ingest_store WHERE collection = %s ORDER BY updated_at, key",
                (collection,),
            ).fetchall()
        return [copy.deepcopy(dict(r[0])) for r in rows]

    def list_where(self, collection: str, **equals: Any) -> list[dict[str, Any]]:
        """``body->>'필드' = 값`` 인 레코드만. 값이 None이면 키가 없는(null) 레코드."""
        if self.pool is None:
            out = []
            for body in self.list(collection):
                if all(body.get(k) == v for k, v in equals.items()):
                    out.append(body)
            return out
        clauses: list[str] = []
        params: list[Any] = [collection]
        for k, v in equals.items():
            if v is None:
                clauses.append("body->>%s IS NULL")
                params.append(k)
            else:
                clauses.append("body->>%s = %s")
                params.extend([k, str(v)])
        sql = (
            f"SELECT body FROM ingest_store WHERE collection = %s AND ({' AND '.join(clauses)})"
            " ORDER BY updated_at, key"
        )
        with self.pool.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [copy.deepcopy(dict(r[0])) for r in rows]

    # --- 보관 기간 정리 ---
    def delete_before(self, collection: str, field: str, cutoff: str) -> int:
        """``body->>field``(KST ISO 시각)가 cutoff보다 앞선 레코드를 지운다. 값이 없으면 남긴다."""
        if self.pool is None:
            with self.lock:
                rows = self._data[collection]
                dead = [k for k, b in rows.items() if b.get(field) and b[field] < cutoff]
                for key in dead:
                    del rows[key]
            return len(dead)
        with self.lock, self.pool.connection() as conn:
            return conn.execute(
                'DELETE FROM ingest_store WHERE collection = %s AND (body->>%s) COLLATE "C" < %s',
                (collection, field, cutoff),
            ).rowcount

    def delete_orphan_dedupe(self) -> int:
        """가리키는 이벤트가 지워진 중복표를 지운다."""
        if self.pool is None:
            with self.lock:
                events, rows = self._data["event"], self._data["dedupe"]
                dead = [k for k, b in rows.items() if b.get("event_id") not in events]
                for key in dead:
                    del rows[key]
            return len(dead)
        with self.lock, self.pool.connection() as conn:
            return conn.execute(
                "DELETE FROM ingest_store d WHERE d.collection = 'dedupe' AND NOT EXISTS"
                " (SELECT 1 FROM ingest_store e WHERE e.collection = 'event'"
                " AND e.key = d.body->>'event_id')"
            ).rowcount

    # --- 소유자 정리 ---
    def delete_owned(
        self,
        collection: str,
        *,
        user_ids: Iterable[str | None] = (),
        session_ids: Iterable[str | None] = (),
    ) -> int:
        """계정·세션이 지워질 때 그 소유자의 레코드를 모두 지운다. 반환: 지운 수."""
        uids = [u for u in user_ids if u]
        sids = [s for s in session_ids if s]
        if not uids and not sids:
            return 0
        if self.pool is None:
            with self.lock:
                dead = [
                    key
                    for key, body in self._data[collection].items()
                    if body.get("owner_user_id") in uids or body.get("owner_session_id") in sids
                ]
                for key in dead:
                    del self._data[collection][key]
            return len(dead)
        with self.lock, self.pool.connection() as conn:
            cur = conn.execute(
                "DELETE FROM ingest_store WHERE collection = %s AND"
                " (body->>'owner_user_id' = ANY(%s) OR body->>'owner_session_id' = ANY(%s))",
                (collection, uids, sids),
            )
            return cur.rowcount

    def transfer_guest(
        self,
        collection: str,
        *,
        guest_session_id: str,
        user_id: str,
        session_id: str,
    ) -> int:
        """게스트로 만든 레코드를 로그인한 계정 소유로 옮긴다."""
        owner = {"owner_user_id": user_id, "owner_session_id": session_id}
        if self.pool is None:
            with self.lock:
                mine = [
                    body
                    for body in self._data[collection].values()
                    if body.get("owner_session_id") == guest_session_id
                    and not body.get("owner_user_id")
                ]
                for body in mine:
                    body.update(owner)
            return len(mine)
        with self.lock, self.pool.connection() as conn:
            cur = conn.execute(
                "UPDATE ingest_store SET body = body || %s WHERE collection = %s"
                " AND body->>'owner_session_id' = %s AND COALESCE(body->>'owner_user_id', '') = ''",
                (Jsonb(owner), collection, guest_session_id),
            )
            return cur.rowcount

    def clear(self) -> None:
        """테스트용: 모든 컬렉션을 비운다."""
        if self.pool is None:
            with self.lock:
                for c in COLLECTIONS:
                    self._data[c].clear()
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM ingest_store")
