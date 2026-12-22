"""비회원 점검 기록·공유 토큰 저장소.

세션 저장소와 달리 로그인 전(쿠키 없음)에도 점검 결과를 돌려줘야 하므로 별도 저장소를 쓴다.
- 메모리: ``CheckRegistry()`` (기본, 테스트·개발)
- Postgres: ``CheckRegistry(pool)`` (DATABASE_URL이 있을 때 ``public_checks`` 테이블에 영속)
check_id는 추측할 수 없는 값(``chk-`` + 토큰)이라 일회성 접근 키 역할을 하고,
공유 토큰은 만료일·조회수를 따로 가진다.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from typing import Any

from psycopg.types.json import Jsonb

COLLECTION_CHECK = "check"
COLLECTION_SHARE = "share"
SCHEMA = """
CREATE TABLE IF NOT EXISTS public_checks (
    collection text NOT NULL,
    key text NOT NULL,
    body jsonb NOT NULL,
    updated_at double precision NOT NULL,
    PRIMARY KEY (collection, key)
)
"""


class CheckRegistry:
    def __init__(self, pool: Any = None) -> None:
        self.pool = pool
        self.lock = threading.RLock()
        self._data: dict[str, dict[str, dict[str, Any]]] = {
            COLLECTION_CHECK: {},
            COLLECTION_SHARE: {},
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

    def increment_share_views(self, token: str) -> dict[str, Any] | None:
        with self.lock:
            cur = self._get(COLLECTION_SHARE, token)
            if cur is None:
                return None
            cur["views"] = int(cur.get("views") or 0) + 1
            self._put(COLLECTION_SHARE, token, cur)
            return cur

    def clear(self) -> None:
        if self.pool is None:
            with self.lock:
                self._data = {COLLECTION_CHECK: {}, COLLECTION_SHARE: {}}
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM public_checks")


__all__ = ["CheckRegistry"]
