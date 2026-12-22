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
from collections.abc import Callable
from typing import Any

from psycopg.types.json import Jsonb

COLLECTION_CHECK = "check"
COLLECTION_SHARE = "share"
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

    def clear(self) -> None:
        if self.pool is None:
            with self.lock:
                self._data = {COLLECTION_CHECK: {}, COLLECTION_SHARE: {}}
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM public_checks")


def _token_hash(token: str | None) -> str | None:
    if not token:
        return None
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


class GuestCheckCache:
    """비회원 점검 임시 캐시(메모리 전용·TTL). 영속 저장하지 않는다.

    - 저장: ``put(record, access_token)`` — 만료 시각(monotonic)과 소유 토큰 해시를 함께 둔다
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
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_s = max(int(ttl_s), 1)
        self.max_entries = max(int(max_entries), 1)
        self.clock = clock
        self.lock = threading.RLock()
        self._data: dict[str, dict[str, Any]] = {}

    def _purge_locked(self) -> None:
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
        with self.lock:
            self._data[rec["check_id"]] = {
                "record": rec,
                "access_hash": _token_hash(access_token),
                "expires_at": expires_at,
                "created_at": now,
            }
            self._purge_locked()
        return copy.deepcopy(rec)

    def get(self, check_id: str, access_token: str | None) -> tuple[str, dict[str, Any] | None]:
        with self.lock:
            self._purge_locked()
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

    def update(
        self,
        check_id: str,
        access_token: str | None,
        fn: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> tuple[str, dict[str, Any] | None]:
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

    def delete(self, check_id: str) -> bool:
        """승계·만료·삭제 때 임시 레코드를 실제로 지운다."""
        with self.lock:
            return self._data.pop(check_id, None) is not None

    def pop_for_claim(self, check_id: str) -> tuple[str, dict[str, Any] | None]:
        """로그인 계정 승계 전용 1회 소비 — 성공하면 임시 레코드를 즉석에서 지운다(원자적).

        승계는 로그인한 사용자가 check_id(1회용 승계 토큰)를 제시하는 방식도 허용한다.
        다른 조회(GET·공유·PDF)는 반드시 소유 브라우저 쿠키가 있어야 한다.
        """
        with self.lock:
            entry = self._data.get(check_id)
            if entry is None:
                return "missing", None
            if self.clock() >= entry["expires_at"]:
                return "expired", None
            rec = copy.deepcopy(entry["record"])
            self._data.pop(check_id, None)
            return "ok", rec

    def peek(self, check_id: str) -> dict[str, Any] | None:
        """소유 토큰 검사 없이 서버 내부용(공유 리포트 paid 재평가)으로 현재 레코드를 본다.

        외부 응답에 직접 싣지 않는다. 만료된 레코드는 None.
        """
        with self.lock:
            entry = self._data.get(check_id)
            if entry is None:
                return None
            if self.clock() >= entry["expires_at"]:
                return None
            return copy.deepcopy(entry["record"])

    def exists(self, check_id: str) -> bool:
        with self.lock:
            return check_id in self._data

    def count(self) -> int:
        with self.lock:
            return len(self._data)

    def clear(self) -> None:
        with self.lock:
            self._data = {}


__all__ = ["GUEST_ACCESS_COOKIE", "CheckRegistry", "GuestCheckCache"]
