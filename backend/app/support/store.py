"""고객 문의 티켓·신고 접수 저장소 (InMemory + Postgres).

- ``support_store`` 테이블: 컬렉션(ticket · ticket_event · report · report_event) +
  key + JSONB 본문.
- 세션 저장소와 달리 담당자(관리자)가 모든 접수 건을 볼 수 있어야 해서 공용 저장소를 쓴다.
- 개인식별 정보는 저장하지 않는다: 작성자 식별자는 principal(계정·게스트 세션)과 알림을 보낼
  세션 ID만 두고, 문의·신고 자유 문구는 마스킹한 값만 저장한다.
"""

from __future__ import annotations

import copy
import threading
import time
from typing import Any

from psycopg.types.json import Jsonb

COLLECTIONS = ("ticket", "ticket_event", "report", "report_event")

SUPPORT_SCHEMA = """
CREATE TABLE IF NOT EXISTS support_store (
    collection text NOT NULL,
    key text NOT NULL,
    body jsonb NOT NULL,
    updated_at double precision NOT NULL,
    PRIMARY KEY (collection, key)
)
"""


class SupportRegistry:
    def __init__(self, pool: Any = None) -> None:
        self.pool = pool
        self.lock = threading.RLock()
        self._data: dict[str, dict[str, dict[str, Any]]] = {c: {} for c in COLLECTIONS}
        if pool is not None:
            with pool.connection() as conn:
                conn.execute(SUPPORT_SCHEMA)

    def get(self, collection: str, key: str) -> dict[str, Any] | None:
        if self.pool is None:
            with self.lock:
                hit = self._data[collection].get(key)
                return copy.deepcopy(hit) if hit is not None else None
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT body FROM support_store WHERE collection = %s AND key = %s",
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
                "INSERT INTO support_store (collection, key, body, updated_at)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (collection, key)"
                " DO UPDATE SET body = EXCLUDED.body, updated_at = EXCLUDED.updated_at",
                (collection, key, Jsonb(body), time.time()),
            )

    def list(self, collection: str) -> list[dict[str, Any]]:
        if self.pool is None:
            with self.lock:
                return [copy.deepcopy(v) for v in self._data[collection].values()]
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT body FROM support_store WHERE collection = %s ORDER BY updated_at, key",
                (collection,),
            ).fetchall()
        return [copy.deepcopy(dict(r[0])) for r in rows]

    def list_where(self, collection: str, **equals: Any) -> list[dict[str, Any]]:
        return [b for b in self.list(collection) if all(b.get(k) == v for k, v in equals.items())]

    def list_owned(self, collection: str, owners: dict[str, list[str]]) -> list[dict[str, Any]]:
        """``{필드: 값들}`` 중 하나라도 맞는 접수 건. 세션 만료 때마다 부르므로 DB에서 거른다."""
        if self.pool is None:
            return [
                b for b in self.list(collection) if any(b.get(k) in v for k, v in owners.items())
            ]
        where = " OR ".join("body->>%s = ANY(%s)" for _ in owners)
        params = [p for k, v in owners.items() for p in (k, v)]
        with self.pool.connection() as conn:
            rows = conn.execute(
                f"SELECT body FROM support_store WHERE collection = %s AND ({where})",
                (collection, *params),
            ).fetchall()
        return [dict(r[0]) for r in rows]

    def clear(self) -> None:
        if self.pool is None:
            with self.lock:
                self._data = {c: {} for c in COLLECTIONS}
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM support_store")


__all__ = ["COLLECTIONS", "SUPPORT_SCHEMA", "SupportRegistry"]
