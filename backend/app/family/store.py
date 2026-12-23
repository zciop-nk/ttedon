"""가족 그룹·구성원·초대·공유·감사 기록 저장소 (InMemory + Postgres DDL).

세션 저장소와 달리 여러 계정(가족 구성원)이 같은 가족 레코드를 봐야 하므로 별도 저장소를 쓴다.
- 메모리: ``FamilyRegistry()`` (기본, 테스트·개발)
- Postgres: ``FamilyRegistry(pool)`` → ``family_store`` 테이블에 영속 (DATABASE_URL이 있을 때)

컬렉션: ``group`` · ``member`` · ``invite`` · ``share`` · ``audit``.
초대 토큰은 추측할 수 없는 비밀값이라 ``invite`` 컬렉션의 key로 쓴다.
모든 접근 권한(가족 소속·동의 범위·철회)은 ``service.py``에서 검사한다.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from typing import Any

from psycopg.types.json import Jsonb

COLLECTIONS = ("group", "member", "invite", "share", "audit", "billing")

FAMILY_SCHEMA = """
CREATE TABLE IF NOT EXISTS family_store (
    collection text NOT NULL,
    key text NOT NULL,
    body jsonb NOT NULL,
    updated_at double precision NOT NULL,
    PRIMARY KEY (collection, key)
)
"""


class FamilyRegistry:
    def __init__(self, pool: Any = None) -> None:
        self.pool = pool
        self.lock = threading.RLock()
        self._data: dict[str, dict[str, dict[str, Any]]] = {c: {} for c in COLLECTIONS}
        if pool is not None:
            with pool.connection() as conn:
                conn.execute(FAMILY_SCHEMA)

    def _get(self, collection: str, key: str) -> dict[str, Any] | None:
        if self.pool is None:
            with self.lock:
                hit = self._data[collection].get(key)
                return copy.deepcopy(hit) if hit is not None else None
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT body FROM family_store WHERE collection = %s AND key = %s",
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
                "INSERT INTO family_store (collection, key, body, updated_at)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (collection, key)"
                " DO UPDATE SET body = EXCLUDED.body, updated_at = EXCLUDED.updated_at",
                (collection, key, Jsonb(body), time.time()),
            )

    def get(self, collection: str, key: str) -> dict[str, Any] | None:
        return self._get(collection, key)

    def put(self, collection: str, key: str, body: dict[str, Any]) -> None:
        self._put(collection, key, body)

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
                "SELECT body FROM family_store WHERE collection = %s ORDER BY updated_at, key",
                (collection,),
            ).fetchall()
        return [copy.deepcopy(dict(r[0])) for r in rows]

    def list_where(self, collection: str, **equals: Any) -> list[dict[str, Any]]:
        out = []
        for body in self.list(collection):
            if all(body.get(k) == v for k, v in equals.items()):
                out.append(body)
        return out

    def delete(self, collection: str, key: str) -> bool:
        """레코드 1건을 지운다(계정 삭제 시 그룹 해체·초대 토큰 삭제)."""
        if self.pool is None:
            with self.lock:
                return self._data[collection].pop(key, None) is not None
        with self.lock, self.pool.connection() as conn:
            cur = conn.execute(
                "DELETE FROM family_store WHERE collection = %s AND key = %s",
                (collection, key),
            )
            return bool(cur.rowcount)

    def clear(self) -> None:
        if self.pool is None:
            with self.lock:
                self._data = {c: {} for c in COLLECTIONS}
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM family_store")


__all__ = ["COLLECTIONS", "FAMILY_SCHEMA", "FamilyRegistry"]
