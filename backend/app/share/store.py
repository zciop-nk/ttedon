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
from collections.abc import Callable, Iterable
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
        """읽기와 저장을 묶는다. 그사이 지워진 링크를 다시 만들지 않는다 (다른 워커 포함)."""
        if self.pool is None:
            with self.lock:
                cur = self.get(token)
                if cur is None:
                    return None
                nxt = fn(cur)
                self.save(nxt)
                return copy.deepcopy(nxt)
        with self.lock, self.pool.connection() as conn:
            row = conn.execute(
                "SELECT body FROM loan_share_links WHERE token = %s FOR UPDATE", (token,)
            ).fetchone()
            if row is None:
                return None
            nxt = fn(dict(row[0]))
            conn.execute(
                "UPDATE loan_share_links SET body = %s, updated_at = %s WHERE token = %s",
                (Jsonb(nxt), time.time(), token),
            )
        return copy.deepcopy(nxt)

    def delete_owned(
        self, *, user_ids: Iterable[str | None] = (), session_ids: Iterable[str | None] = ()
    ) -> int:
        """계정·세션이 지워질 때 그 소유자의 링크를 통째로 지운다 (상대 별칭·답 포함).

        계정과 데이터 세션 중 하나라도 맞으면 그 소유자의 링크로 본다. 반환: 지운 링크 수.
        """
        uids, sids = [u for u in user_ids if u], [s for s in session_ids if s]
        if not uids and not sids:
            return 0
        if self.pool is None:
            with self.lock:
                dead = [
                    token
                    for token, s in self._shares.items()
                    if s.get("owner_user_id") in uids or s.get("owner_session_id") in sids
                ]
                for token in dead:
                    del self._shares[token]
            return len(dead)
        with self.lock, self.pool.connection() as conn:
            return conn.execute(
                "DELETE FROM loan_share_links WHERE body->>'owner_user_id' = ANY(%s)"
                " OR body->>'owner_session_id' = ANY(%s)",
                (uids, sids),
            ).rowcount

    def transfer_guest(self, *, guest_session_id: str, user_id: str, session_id: str) -> int:
        """게스트로 만든 링크를 로그인한 계정으로 옮긴다 (약속 데이터 승계와 같은 규칙).

        기존 계정에 로그인하면 게스트 세션이 사라지므로, 옮기지 않으면 상대가 답할 수 없다.
        """
        owner = {"owner_user_id": user_id, "owner_session_id": session_id}
        if self.pool is None:
            with self.lock:
                mine = [
                    s
                    for s in self._shares.values()
                    if s.get("owner_session_id") == guest_session_id
                ]
                for share in mine:
                    share.update(owner)
            return len(mine)
        with self.lock, self.pool.connection() as conn:
            return conn.execute(
                "UPDATE loan_share_links SET body = body || %s"
                " WHERE body->>'owner_session_id' = %s",
                (Jsonb(owner), guest_session_id),
            ).rowcount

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
