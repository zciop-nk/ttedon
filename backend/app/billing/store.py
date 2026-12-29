"""결제·구독·멱등키 저장소 (InMemory + Postgres DDL).

- 메모리: ``BillingRegistry()``
- Postgres: ``BillingRegistry(pool)`` → ``billing_store`` 테이블에 영속

컬렉션: ``payment`` · ``subscription`` · ``idem`` (결제 시도 멱등키) ·
``refund_idem`` (환불 멱등키) · ``webhook`` (PG Webhook 이벤트 멱등 기록) ·
``settlement_batch`` · ``reconciliation_run`` (B16 정산 대사 — 운영자 CSV 배치·대조 결과).
소유자 확인은 ``service.py``에서 한다.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from typing import Any

from psycopg.types.json import Jsonb

COLLECTIONS = (
    "payment",
    "subscription",
    "idem",
    "work_grant",
    "pilot_visit",
    "refund_idem",
    "webhook",
    "settlement_batch",
    "reconciliation_run",
)

BILLING_SCHEMA = """
CREATE TABLE IF NOT EXISTS billing_store (
    collection text NOT NULL,
    key text NOT NULL,
    body jsonb NOT NULL,
    updated_at double precision NOT NULL,
    PRIMARY KEY (collection, key)
)
"""


class BillingRegistry:
    def __init__(self, pool: Any = None) -> None:
        self.pool = pool
        self.lock = threading.RLock()
        self._data: dict[str, dict[str, dict[str, Any]]] = {c: {} for c in COLLECTIONS}
        if pool is not None:
            with pool.connection() as conn:
                conn.execute(BILLING_SCHEMA)

    def _get(self, collection: str, key: str) -> dict[str, Any] | None:
        if self.pool is None:
            with self.lock:
                hit = self._data[collection].get(key)
                return copy.deepcopy(hit) if hit is not None else None
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT body FROM billing_store WHERE collection = %s AND key = %s",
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
                "INSERT INTO billing_store (collection, key, body, updated_at)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (collection, key)"
                " DO UPDATE SET body = EXCLUDED.body, updated_at = EXCLUDED.updated_at",
                (collection, key, Jsonb(body), time.time()),
            )

    def get(self, collection: str, key: str) -> dict[str, Any] | None:
        return self._get(collection, key)

    def put(self, collection: str, key: str, body: dict[str, Any]) -> None:
        self._put(collection, key, body)

    def claim_once(self, collection: str, key: str, body: dict[str, Any]) -> bool:
        """Atomic across PG workers. Retries must never overwrite an earlier binding."""
        if self.pool is None:
            with self.lock:
                if key in self._data[collection]:
                    return False
                self._data[collection][key] = copy.deepcopy(body)
                return True
        with self.pool.connection() as conn:
            cur = conn.execute(
                "INSERT INTO billing_store (collection, key, body, updated_at)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (collection, key) DO NOTHING",
                (collection, key, Jsonb(body), time.time()),
            )
            return cur.rowcount == 1

    def update(
        self, collection: str, key: str, fn: Callable[[dict[str, Any]], dict[str, Any]]
    ) -> dict[str, Any] | None:
        with self.lock:
            cur = self._get(collection, key)
            if cur is None:
                return None
            nxt = fn(cur)
            self._put(collection, key, nxt)
            return copy.deepcopy(nxt)

    def list(self, collection: str) -> list[dict[str, Any]]:
        if self.pool is None:
            with self.lock:
                return [copy.deepcopy(v) for v in self._data[collection].values()]
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT body FROM billing_store WHERE collection = %s ORDER BY updated_at, key",
                (collection,),
            ).fetchall()
        return [copy.deepcopy(dict(r[0])) for r in rows]

    def list_where(self, collection: str, **equals: Any) -> list[dict[str, Any]]:
        return [
            body
            for body in self.list(collection)
            if all(body.get(k) == v for k, v in equals.items())
        ]

    def keys(self, collection: str) -> list[str]:
        """컬렉션의 key 목록(계정 삭제 시 멱등키 정리에만 쓴다)."""
        if self.pool is None:
            with self.lock:
                return list(self._data[collection].keys())
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT key FROM billing_store WHERE collection = %s ORDER BY key",
                (collection,),
            ).fetchall()
        return [str(r[0]) for r in rows]

    def delete(self, collection: str, key: str) -> bool:
        if self.pool is None:
            with self.lock:
                return self._data[collection].pop(key, None) is not None
        with self.lock, self.pool.connection() as conn:
            cur = conn.execute(
                "DELETE FROM billing_store WHERE collection = %s AND key = %s",
                (collection, key),
            )
            return bool(cur.rowcount)

    def clear(self) -> None:
        if self.pool is None:
            with self.lock:
                self._data = {c: {} for c in COLLECTIONS}
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM billing_store")


__all__ = ["BILLING_SCHEMA", "COLLECTIONS", "BillingRegistry"]
