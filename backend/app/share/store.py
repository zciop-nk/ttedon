"""차용 상대방 공유 링크 저장소 (InMemory + Postgres DDL).

세션 저장소와 별도로 토큰으로 조회해야 하므로(상대방 계정 없음) 자체 저장소를 쓴다.
- 메모리: ``LoanShareRegistry()``
- Postgres: ``LoanShareRegistry(pool)`` → ``loan_share_links`` 테이블에 영속
토큰 원문은 링크 URL에만 쓰고, 서버 내부 소유자 세션 ID·응답 상태를 함께 보관한다.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from typing import Any

from psycopg.types.json import Jsonb

LOAN_SHARE_SCHEMA = """
CREATE TABLE IF NOT EXISTS loan_share_links (
    token text PRIMARY KEY,
    body jsonb NOT NULL,
    updated_at double precision NOT NULL
)
"""


class LoanShareRegistry:
    def __init__(self, pool: Any = None) -> None:
        self.pool = pool
        self.lock = threading.RLock()
        self._shares: dict[str, dict[str, Any]] = {}
        if pool is not None:
            with pool.connection() as conn:
                conn.execute(LOAN_SHARE_SCHEMA)

    def save(self, share: dict[str, Any]) -> None:
        token = str(share["token"])
        if self.pool is None:
            with self.lock:
                self._shares[token] = copy.deepcopy(share)
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO loan_share_links (token, body, updated_at) VALUES (%s, %s, %s)"
                " ON CONFLICT (token) DO UPDATE SET body = EXCLUDED.body,"
                " updated_at = EXCLUDED.updated_at",
                (token, Jsonb(share), time.time()),
            )

    def get(self, token: str) -> dict[str, Any] | None:
        if self.pool is None:
            with self.lock:
                hit = self._shares.get(token)
                return copy.deepcopy(hit) if hit is not None else None
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT body FROM loan_share_links WHERE token = %s", (token,)
            ).fetchone()
        return copy.deepcopy(dict(row[0])) if row is not None else None

    def update(
        self, token: str, fn: Callable[[dict[str, Any]], dict[str, Any]]
    ) -> dict[str, Any] | None:
        with self.lock:
            cur = self.get(token)
            if cur is None:
                return None
            nxt = fn(cur)
            self.save(nxt)
            return copy.deepcopy(nxt)

    def list_all(self) -> list[dict[str, Any]]:
        if self.pool is None:
            with self.lock:
                return [copy.deepcopy(v) for v in self._shares.values()]
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT body FROM loan_share_links ORDER BY updated_at").fetchall()
        return [copy.deepcopy(dict(r[0])) for r in rows]

    def clear(self) -> None:
        if self.pool is None:
            with self.lock:
                self._shares = {}
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM loan_share_links")


__all__ = ["LOAN_SHARE_SCHEMA", "LoanShareRegistry"]
