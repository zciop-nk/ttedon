"""게스트 세션별 저장소. 다른 사람의 이용권·사건·요청서·발송함이 섞이지 않게 한다 (점유표 #8).

- 세션 ID는 서버가 만들고 HttpOnly 쿠키로만 주고받는다 (화면 코드가 읽거나 바꿀 수 없음)
- 쿠키인 이유: SSE(EventSource)는 헤더를 붙일 수 없지만 쿠키는 보낸다
- 세션마다 InMemoryStore를 하나씩 두고, 만들 때 예제 이용권(fixtures)을 넣는다
- 세션 ID는 나중에 PersonalProfile·EventEnvelope의 owner_id가 된다
- DATABASE_URL이 없으면 서버를 다시 켜면 사라진다. 있으면 Postgres에 남는다 (PgSessionRegistry)

남의 세션을 지우지 않는다 (리뷰 006)
- 상한에 닿아도 쓰고 있는 세션을 밀어내지 않는다. 만료된 것만 정리하고,
  그래도 꽉 차면 새 세션을 거절(503)
- 만들고 한 번도 안 쓴 세션은 짧게(fresh_ttl_s) 두어, 반복 생성으로 자리를 오래 차지하지 못하게 한다
- 같은 곳(IP)에서 짧은 시간에 너무 많이 만들면 429 (SessionCreateLimiter)
- 세션을 지우면 저장소를 닫는다(closed). 진행 중인 파이프라인과 SSE는 다음 단계에서 멈춘다

로그인 쿠키 (운영 보안 검증)
- 로그인하면 데이터 세션 ID와 다른 새 로그인 토큰을 쿠키로 준다 (세션 고정 방지)
- 계정에 묶인 데이터 세션의 내부 ID는 쿠키로 받지 않는다. 로그인 토큰만 계정 세션을 연다
- 로그아웃하면 그 로그인 토큰을 서버에서 지운다. 마지막 사용 후 ttl_s가 지나도 만료된다
- 토큰 원문은 저장하지 않고 SHA-256 해시만 둔다
- 계정은 (provider, subject)로만 찾는다. 이메일이 같아도 subject가 다르면 다른 계정이다
"""

import hashlib
import logging
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from psycopg.types.json import Jsonb

from app.approval.pg_store import (
    Heartbeat,
    PgStore,
    init_db,
    merge_sessions,
    open_pool,
)
from app.approval.store import InMemoryStore
from app.auth.models import OAuthIdentity, User

if TYPE_CHECKING:
    from psycopg_pool import ConnectionPool

    from app.config import Settings

COOKIE = "kch_session"
log = logging.getLogger(__name__)


class CapacityFull(Exception):
    """세션 자리가 없음 → 503. 기존 세션은 건드리지 않는다."""


def _notify_expired(hook: Callable[[list[str]], object] | None, session_ids: list[str]) -> None:
    """만료로 지운 게스트 세션을 세션 밖 저장소(문의·신고·공유 링크)에 알린다. 실패해도 계속한다."""
    if hook is None or not session_ids:
        return
    try:
        hook(session_ids)
    except Exception:
        log.exception("만료된 게스트 세션 %d개의 외부 기록 정리 실패", len(session_ids))


def expired_hooks(*hooks: Callable[[list[str]], object]) -> Callable[[list[str]], None]:
    """여러 저장소의 정리를 ``on_guest_expired`` 하나로 묶는다. 하나가 실패해도 나머지는 돈다."""

    def run(session_ids: list[str]) -> None:
        for hook in hooks:
            _notify_expired(hook, session_ids)

    return run


def token_hash(token: str) -> str:
    """로그인 토큰은 해시로만 저장한다 (저장소가 새도 쿠키로 쓸 수 없게)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class _Login:
    session_id: str
    last_seen: float


@dataclass
class _Entry:
    store: InMemoryStore
    last_seen: float
    used: bool = False  # 만든 뒤 한 번이라도 썼는지
    user_id: str | None = None


class SessionRegistry:
    def __init__(
        self,
        fixtures_dir: Path,
        ttl_s: float,
        max_sessions: int,
        fresh_ttl_s: float = 600,
        clock: Callable[[], float] = time.monotonic,
        seed_fixtures: bool = True,
    ) -> None:
        self.fixtures_dir = fixtures_dir
        self.ttl_s = ttl_s
        self.fresh_ttl_s = min(fresh_ttl_s, ttl_s)
        self.max_sessions = max_sessions
        self.clock = clock
        self.seed_fixtures = bool(seed_fixtures)
        self.lock = threading.RLock()
        self.on_guest_expired: Callable[[list[str]], None] | None = None
        self._sessions: dict[str, _Entry] = {}
        self._users: dict[str, User] = {}
        self._oauth: dict[tuple[str, str], str] = {}
        self._user_sessions: dict[str, str] = {}
        self._logins: dict[str, _Login] = {}  # sha256(로그인 토큰) → 데이터 세션

    def __len__(self) -> int:
        return len(self._sessions)

    def _resolve_locked(self, cookie: str | None) -> tuple[str, _Entry, _Login | None] | None:
        """쿠키 → (데이터 세션 ID, 항목, 로그인). 로그인 토큰 또는 게스트 세션 ID만 받는다."""
        if not cookie:
            return None
        h = token_hash(cookie)
        login = self._logins.get(h)
        if login is not None:
            entry = self._sessions.get(login.session_id)
            if entry is None or self.clock() - login.last_seen >= self.ttl_s:
                self._logins.pop(h, None)
                return None
            return login.session_id, entry, login
        entry = self._sessions.get(cookie)
        if entry is None or entry.user_id is not None:
            return None  # 계정 세션의 내부 ID는 쿠키로 쓸 수 없다 (로그인 토큰만)
        return cookie, entry, None

    def _new_login_locked(self, session_id: str) -> str:
        token = secrets.token_urlsafe(32)
        self._logins[token_hash(token)] = _Login(session_id, self.clock())
        return token

    def create(self) -> tuple[str, InMemoryStore]:
        with self.lock:
            self._expire()
            if len(self._sessions) >= self.max_sessions:
                raise CapacityFull
            session_id = secrets.token_urlsafe(32)
            store = InMemoryStore()
            self._sessions[session_id] = _Entry(store, self.clock())
        if self.seed_fixtures:
            store.load_passes(self.fixtures_dir)
        return session_id, store

    def get(self, session_id: str | None) -> InMemoryStore | None:
        """있고 만료 전이면 저장소를 돌려주고 사용 시각을 갱신한다."""
        if not session_id:
            return None
        with self.lock:
            self._expire()
            hit = self._resolve_locked(session_id)
            if hit is None:
                return None
            _sid, entry, login = hit
            entry.last_seen, entry.used = self.clock(), True
            if login is not None:
                login.last_seen = entry.last_seen
            return entry.store

    def session_id_for_cookie(self, cookie: str | None) -> str | None:
        """서버 내부용: 쿠키(게스트 ID 또는 로그인 토큰)가 가리키는 데이터 세션 ID."""
        if not cookie:
            return None
        with self.lock:
            self._expire()
            hit = self._resolve_locked(cookie)
            return hit[0] if hit is not None else None

    def store_for_session_id(self, session_id: str | None) -> InMemoryStore | None:
        """서버 내부용(공유 링크 응답 등): 쿠키 없이 데이터 세션 ID로 저장소를 얻는다."""
        if not session_id:
            return None
        with self.lock:
            self._expire()
            entry = self._sessions.get(session_id)
            if entry is None or entry.store.closed:
                return None
            entry.last_seen, entry.used = self.clock(), True
            return entry.store

    def live_session_ids(self, session_ids: set[str]) -> set[str]:
        """서버 내부용: 아직 살아 있는 데이터 세션만 골라낸다. 사용 시각은 갱신하지 않는다."""
        with self.lock:
            self._expire()
            return {sid for sid in session_ids if sid in self._sessions}

    def drop(self, session_id: str | None) -> bool:
        with self.lock:
            hit = self._resolve_locked(session_id)
            if hit is None:
                return False
            sid = hit[0]
            entry = self._sessions.pop(sid)
            for h in [h for h, lg in self._logins.items() if lg.session_id == sid]:
                del self._logins[h]
            if entry.user_id and self._user_sessions.get(entry.user_id) == sid:
                self._user_sessions.pop(entry.user_id, None)
        entry.store.close()
        return True

    def list_stores(self) -> list[tuple[str, InMemoryStore]]:
        """스케줄러 tick용: 지금 살아 있는 세션의 (session_id, 저장소) 목록."""
        with self.lock:
            self._expire()
            return [(sid, e.store) for sid, e in self._sessions.items() if not e.store.closed]

    def list_usage_stores(self) -> list[tuple[str, str | None, InMemoryStore]]:
        """관리자 사용량 집계용: 살아 있는 세션의 (session_id, user_id, 저장소) 목록."""
        with self.lock:
            self._expire()
            return [
                (sid, e.user_id, e.store) for sid, e in self._sessions.items() if not e.store.closed
            ]

    def _expire(self) -> None:
        now = self.clock()
        dead = [
            sid
            for sid, e in self._sessions.items()
            if e.user_id is None
            and now - e.last_seen >= (self.ttl_s if e.used else self.fresh_ttl_s)
        ]
        for sid in dead:
            self._sessions.pop(sid).store.close()
        stale = [
            h
            for h, lg in self._logins.items()
            if now - lg.last_seen >= self.ttl_s or lg.session_id not in self._sessions
        ]
        for h in stale:
            del self._logins[h]
        _notify_expired(self.on_guest_expired, dead)

    # --- 계정 (OAuth 로그인) ---
    def user_for_session(self, session_id: str | None) -> User | None:
        if not session_id:
            return None
        with self.lock:
            hit = self._resolve_locked(session_id)
            if hit is None or not hit[1].user_id:
                return None
            return self._users.get(hit[1].user_id)

    def _user_for_identity_locked(self, identity: OAuthIdentity) -> User:
        key = (identity.provider, identity.subject)
        at = datetime.now(UTC)
        uid = self._oauth.get(key)
        # 계정은 (provider, subject)로만 찾는다. 이메일로 잇지 않는다: 같은 주소가 다른 사람에게
        # 다시 발급되면(조직 계정 삭제 후 재생성 등) 앞사람의 데이터를 넘겨받게 된다
        cur = self._users.get(uid) if uid else None
        if cur is None:
            uid = f"usr-{secrets.token_hex(6)}"
            user = User(
                user_id=uid,
                email=identity.email,
                name=identity.name,
                provider=identity.provider,
                created_at=at,
                updated_at=at,
            )
        else:
            uid = cur.user_id
            user = cur.model_copy(
                update={
                    "email": identity.email or cur.email,
                    "name": identity.name or cur.name,
                    "updated_at": at,
                }
            )
        self._users[uid] = user
        self._oauth[key] = uid
        return user

    def login_with_oauth(self, session_id: str | None, identity: OAuthIdentity) -> tuple[User, str]:
        """OAuth 신원을 계정에 연결하고, 새 로그인 토큰(쿠키 값)을 돌려준다.

        - 첫 로그인: 지금 게스트 세션을 그대로 사용자 세션으로 묶는다 (만든 데이터 승계)
        - 다시 로그인: 새 게스트 세션의 데이터를 기존 사용자 세션으로 합친다
        - 다른 사용자 세션이면 그 데이터를 섞지 않고 새 세션을 받아 그 계정에 묶는다
        - 어느 경우든 쿠키 값은 새로 만든 로그인 토큰이다. 로그인 전 쿠키(게스트 세션 ID)로는
          계정 세션을 열 수 없다 (세션 고정 방지)
        """
        with self.lock:
            canonical = self._login_locked(session_id, identity)
            user = self._users[self._sessions[canonical].user_id or ""]
            return user, self._new_login_locked(canonical)

    def _login_locked(self, session_id: str | None, identity: OAuthIdentity) -> str:
        """계정 연결 후 데이터 세션 ID (쿠키는 호출한 쪽에서 새 로그인 토큰으로 바꾼다)."""
        self._expire()
        user = self._user_for_identity_locked(identity)
        hit = self._resolve_locked(session_id)
        own_sid, cur = (hit[0], hit[1]) if hit is not None else ("", None)
        if cur is None or (cur.user_id is not None and cur.user_id != user.user_id):
            own_sid, _ = self.create()
            cur = self._sessions[own_sid]
        existing_sid = self._user_sessions.get(user.user_id)
        existing = self._sessions.get(existing_sid) if existing_sid else None
        if existing is not None and existing.user_id == user.user_id and own_sid != existing_sid:
            cur.store.merge_into(existing.store)
            self._sessions.pop(own_sid, None)
            cur.store.close()
            existing.last_seen, existing.used = self.clock(), True
            return existing_sid
        cur.user_id = user.user_id
        cur.last_seen, cur.used = self.clock(), True
        self._user_sessions[user.user_id] = own_sid
        return own_sid

    def logout(self, session_id: str | None) -> bool:
        """로그아웃. 게스트 세션은 지우고, 로그인 토큰은 서버에서 지운다 (계정 데이터는 남김)."""
        if not session_id:
            return False
        with self.lock:
            if self._logins.pop(token_hash(session_id), None) is not None:
                return True
            entry = self._sessions.get(session_id)
            if entry is None or entry.user_id is not None:
                return False
            self._sessions.pop(session_id, None)
        entry.store.close()
        return True

    def delete_account(self, session_id: str | None) -> dict | None:
        """로그인한 사용자의 계정과 연결된 모든 데이터를 지운다 (되돌릴 수 없음).

        - 본인 소유 데이터 세션 전부(이용권·사건·요청서·증빙·기억·연결 토큰 문서 등)를 닫고 지운다
        - 그 세션에 연결된 로그인 토큰(모든 기기), OAuth 연결, 계정 레코드를 함께 지운다
        - 다른 사용자의 세션·계정은 건드리지 않는다
        - 게스트 세션이거나 없는 세션이면 None (게스트는 DELETE /api/session)
        """
        closed: list[InMemoryStore] = []
        with self.lock:
            hit = self._resolve_locked(session_id)
            if hit is None:
                return None
            _sid, entry, login = hit
            if login is None or entry.user_id is None:
                return None
            uid = entry.user_id
            sids = [s for s, e in self._sessions.items() if e.user_id == uid]
            for s in sids:
                closed.append(self._sessions.pop(s).store)
                for h in [h for h, lg in self._logins.items() if lg.session_id == s]:
                    del self._logins[h]
            self._user_sessions.pop(uid, None)
            oauth_keys = [k for k, u in self._oauth.items() if u == uid]
            for k in oauth_keys:
                del self._oauth[k]
            self._users.pop(uid, None)
        for store in closed:
            store.close()
        return {"user_id": uid, "sessions": len(sids), "oauth_accounts": len(oauth_keys)}

    def account_counts(self) -> tuple[int, int]:
        """(users, oauth_accounts) — 진단·테스트용."""
        with self.lock:
            return len(self._users), len(self._oauth)


class PgSessionRegistry:
    """SessionRegistry와 같은 규칙을 Postgres sessions 테이블로 (DATABASE_URL이 있을 때).

    - 서버를 다시 켜도 쿠키의 세션 ID로 같은 데이터를 이어 쓴다
    - 시각은 벽시계(time.time)로 저장한다 (monotonic은 재시작하면 0부터라 못 씀)
    - 세션을 지우거나 만료되면 그 세션의 행을 모두 지운다 (ON DELETE CASCADE)
    - PgStore 객체는 이 프로세스에 캐시한다 (진행 이벤트·lock이 객체에 있음)
    """

    def __init__(
        self,
        pool: "ConnectionPool",
        fixtures_dir: Path,
        ttl_s: float,
        max_sessions: int,
        fresh_ttl_s: float = 600,
        clock: Callable[[], float] = time.time,
        seed_fixtures: bool = True,
    ) -> None:
        self.pool = pool
        self.fixtures_dir = fixtures_dir
        self.ttl_s = ttl_s
        self.fresh_ttl_s = min(fresh_ttl_s, ttl_s)
        self.max_sessions = max_sessions
        self.clock = clock
        self.seed_fixtures = bool(seed_fixtures)
        self.lock = threading.RLock()
        self.on_guest_expired: Callable[[list[str]], None] | None = None
        self._stores: dict[str, PgStore] = {}

    def __len__(self) -> int:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT count(*) FROM sessions").fetchone()
        return int(row[0]) if row else 0

    def create(self) -> tuple[str, "PgStore"]:
        with self.lock:
            self._expire()
            if len(self) >= self.max_sessions:
                raise CapacityFull
            session_id = secrets.token_urlsafe(32)
            t = self.clock()
            with self.pool.connection() as conn:
                conn.execute(
                    "INSERT INTO sessions (session_id, created_at, last_seen) VALUES (%s, %s, %s)",
                    (session_id, t, t),
                )
            store = self._stores[session_id] = PgStore(self.pool, session_id)
        if self.seed_fixtures:
            store.load_passes(self.fixtures_dir)
        return session_id, store

    def session_id_for_cookie(self, cookie: str | None) -> str | None:
        """서버 내부용: 쿠키(게스트 ID 또는 로그인 토큰)가 가리키는 데이터 세션 ID."""
        if not cookie:
            return None
        with self.pool.connection() as conn:
            hit = self._resolve(conn, cookie, self.clock())
        return hit[0] if hit is not None else None

    def store_for_session_id(self, session_id: str | None) -> "PgStore | None":
        """서버 내부용(공유 링크 응답 등): 쿠키 없이 데이터 세션 ID로 저장소를 얻는다."""
        if not session_id:
            return None
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM sessions WHERE session_id = %s", (session_id,)
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE sessions SET last_seen = %s, used = true WHERE session_id = %s",
                (self.clock(), session_id),
            )
        with self.lock:
            store = self._stores.get(session_id)
            if store is None:
                store = self._stores[session_id] = PgStore(self.pool, session_id)
            return store

    def get(self, session_id: str | None) -> "PgStore | None":
        """있고 만료 전이면 저장소를 돌려주고 사용 시각을 갱신한다."""
        if not session_id:
            return None
        t = self.clock()
        sid: str | None = None
        with self.pool.connection() as conn:
            login = conn.execute(
                "UPDATE session_logins SET last_seen = %s WHERE token_hash = %s"
                " AND %s - last_seen < %s RETURNING session_id",
                (t, token_hash(session_id), t, self.ttl_s),
            ).fetchone()
            if login is not None:
                row = conn.execute(
                    "UPDATE sessions SET last_seen = %s, used = true WHERE session_id = %s"
                    " RETURNING session_id",
                    (t, login[0]),
                ).fetchone()
            else:  # 게스트 세션 ID만 쿠키로 받는다 (계정 세션은 로그인 토큰으로만)
                row = conn.execute(
                    "UPDATE sessions SET last_seen = %s, used = true WHERE session_id = %s"
                    " AND user_id IS NULL"
                    " AND %s - last_seen < CASE WHEN used THEN %s ELSE %s END"
                    " RETURNING session_id",
                    (t, session_id, t, self.ttl_s, self.fresh_ttl_s),
                ).fetchone()
            if row is not None:
                sid = row[0]
            missing = (
                row is None
                and conn.execute(
                    "SELECT 1 FROM sessions WHERE session_id = %s", (session_id,)
                ).fetchone()
                is None
            )
        with self.lock:
            if sid is None:
                self._expire()
                # 지워진(만료된) 게스트 세션만 캐시에서 닫는다. 계정 세션 ID를 쿠키로 보낸
                # 요청이 그 계정의 살아 있는 저장소를 닫지 못하게 한다
                if missing and (gone := self._stores.pop(session_id, None)) is not None:
                    gone.close()
                return None
            store = self._stores.get(sid)
            if store is None:  # 재시작 뒤 첫 요청, 또는 다른 프로세스가 만든 세션
                store = self._stores[sid] = PgStore(self.pool, sid)
            return store

    def _resolve(self, conn, cookie: str | None, t: float) -> tuple[str, str | None, bool] | None:
        """쿠키 → (데이터 세션 ID, user_id, 로그인 토큰 여부). 갱신하지 않고 읽기만."""
        if not cookie:
            return None
        row = conn.execute(
            "SELECT s.session_id, s.user_id FROM session_logins l"
            " JOIN sessions s ON s.session_id = l.session_id"
            " WHERE l.token_hash = %s AND %s - l.last_seen < %s",
            (token_hash(cookie), t, self.ttl_s),
        ).fetchone()
        if row is not None:
            return row[0], row[1], True
        row = conn.execute(
            "SELECT session_id FROM sessions WHERE session_id = %s AND user_id IS NULL",
            (cookie,),
        ).fetchone()
        return (row[0], None, False) if row is not None else None

    def live_session_ids(self, session_ids: set[str]) -> set[str]:
        """서버 내부용: 아직 살아 있는 데이터 세션만 골라낸다. 사용 시각은 갱신하지 않는다."""
        if not session_ids:
            return set()
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT session_id FROM sessions WHERE session_id = ANY(%s)"
                " AND (user_id IS NOT NULL"
                " OR %s - last_seen < CASE WHEN used THEN %s ELSE %s END)",
                (list(session_ids), self.clock(), self.ttl_s, self.fresh_ttl_s),
            ).fetchall()
        return {r[0] for r in rows}

    def drop(self, session_id: str | None) -> bool:
        with self.lock:
            with self.pool.connection() as conn:
                hit = self._resolve(conn, session_id, self.clock())
                if hit is None:
                    return False
                row = conn.execute(
                    "DELETE FROM sessions WHERE session_id = %s RETURNING session_id",
                    (hit[0],),
                ).fetchone()
            store = self._stores.pop(hit[0], None)
        if store is not None:
            store.close()
        return row is not None

    def _expire(self) -> None:
        """lock 안에서 호출. 만료된 게스트 세션의 행을 지우고 캐시한 저장소를 닫는다."""
        t = self.clock()
        with self.pool.connection() as conn:
            rows = conn.execute(
                "DELETE FROM sessions WHERE user_id IS NULL"
                " AND %s - last_seen >= CASE WHEN used THEN %s ELSE %s END"
                " RETURNING session_id",
                (t, self.ttl_s, self.fresh_ttl_s),
            ).fetchall()
            conn.execute("DELETE FROM session_logins WHERE %s - last_seen >= %s", (t, self.ttl_s))
        for (sid,) in rows:
            if (store := self._stores.pop(sid, None)) is not None:
                store.close()
        _notify_expired(self.on_guest_expired, [r[0] for r in rows])

    def list_stores(self) -> list[tuple[str, "PgStore"]]:
        """스케줄러 tick용: Postgres에 남아 있는 세션의 (session_id, 저장소) 목록."""
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT session_id FROM sessions ORDER BY created_at").fetchall()
        out: list[tuple[str, PgStore]] = []
        with self.lock:
            for (sid,) in rows:
                store = self._stores.get(sid)
                if store is None:
                    store = self._stores[sid] = PgStore(self.pool, sid)
                if not store.closed:
                    out.append((sid, store))
        return out

    def list_usage_stores(self) -> list[tuple[str, str | None, "PgStore"]]:
        """관리자 사용량 집계용: Postgres 세션의 (session_id, user_id, 저장소) 목록."""
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT session_id, user_id FROM sessions ORDER BY created_at"
            ).fetchall()
        out: list[tuple[str, str | None, PgStore]] = []
        with self.lock:
            for sid, uid in rows:
                store = self._stores.get(sid)
                if store is None:
                    store = self._stores[sid] = PgStore(self.pool, sid)
                if not store.closed:
                    out.append((sid, uid, store))
        return out

    # --- 계정 (OAuth 로그인) ---
    @staticmethod
    def _row_user(row: tuple) -> User:
        return User.model_validate(
            {
                "user_id": row[0],
                "email": row[1],
                "name": row[2],
                "provider": row[3],
                "created_at": row[4],
                "updated_at": row[5],
            }
        )

    def user_for_session(self, session_id: str | None) -> User | None:
        if not session_id:
            return None
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT u.user_id, u.email, u.name, u.provider, u.created_at, u.updated_at"
                " FROM session_logins l JOIN sessions s ON s.session_id = l.session_id"
                " JOIN users u ON u.user_id = s.user_id"
                " WHERE l.token_hash = %s AND %s - l.last_seen < %s",
                (token_hash(session_id), self.clock(), self.ttl_s),
            ).fetchone()
        return self._row_user(row) if row else None

    def login_with_oauth(self, session_id: str | None, identity: OAuthIdentity) -> tuple[User, str]:
        """OAuth 신원으로 계정을 찾거나 만들고 새 로그인 토큰(쿠키 값)을 돌려준다."""
        with self.lock:
            self._expire()
            at = datetime.now(UTC)
            with self.pool.connection() as conn:
                row = conn.execute(
                    "SELECT u.user_id, u.email, u.name, u.provider, u.created_at, u.updated_at"
                    " FROM oauth_accounts a JOIN users u ON u.user_id = a.user_id"
                    " WHERE a.provider = %s AND a.subject = %s",
                    (identity.provider, identity.subject),
                ).fetchone()
                # 이메일로 잇지 않는다 (SessionRegistry와 같은 규칙: provider·subject만)
                if row is None:
                    uid = f"usr-{secrets.token_hex(6)}"
                    body = {
                        "email": identity.email,
                        "name": identity.name,
                        "provider": identity.provider,
                    }
                    conn.execute(
                        "INSERT INTO users (user_id, email, name, provider, created_at,"
                        " updated_at, body) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (
                            uid,
                            identity.email,
                            identity.name,
                            identity.provider,
                            at,
                            at,
                            Jsonb(body),
                        ),
                    )
                    row = (uid, identity.email, identity.name, identity.provider, at, at)
                else:
                    uid = row[0]
                    conn.execute(
                        "UPDATE users SET email = COALESCE(%s, email), name = COALESCE(%s, name),"
                        " updated_at = %s WHERE user_id = %s",
                        (identity.email, identity.name, at, uid),
                    )
                conn.execute(
                    "INSERT INTO oauth_accounts (provider, subject, user_id, email, created_at,"
                    " updated_at, body) VALUES (%s, %s, %s, %s, %s, %s, %s)"
                    " ON CONFLICT (provider, subject) DO UPDATE SET email = EXCLUDED.email,"
                    " updated_at = EXCLUDED.updated_at, body = EXCLUDED.body",
                    (
                        identity.provider,
                        identity.subject,
                        uid,
                        identity.email,
                        at,
                        at,
                        Jsonb(
                            {
                                "subject": identity.subject,
                                "email": identity.email,
                                "name": identity.name,
                            }
                        ),
                    ),
                )
                user_row = conn.execute(
                    "SELECT user_id, email, name, provider, created_at, updated_at FROM users"
                    " WHERE user_id = %s",
                    (uid,),
                ).fetchone()
            user = self._row_user(user_row)

            t = self.clock()
            with self.pool.connection() as conn:
                hit = self._resolve(conn, session_id, t)
            own_sid = hit[0] if hit is not None else ""
            if hit is None or (hit[1] is not None and hit[1] != user.user_id):
                own_sid, _ = self.create()
            with self.pool.connection() as conn:
                existing = conn.execute(
                    "SELECT session_id FROM sessions WHERE user_id = %s AND session_id <> %s"
                    " ORDER BY created_at LIMIT 1",
                    (user.user_id, own_sid),
                ).fetchone()
            if existing is not None:
                canonical = existing[0]
                merge_sessions(self.pool, own_sid, canonical)
                if (old := self._stores.pop(own_sid, None)) is not None:
                    old.close()
            else:
                canonical = own_sid
                with self.pool.connection() as conn:
                    conn.execute(
                        "UPDATE sessions SET user_id = %s, used = true, last_seen = %s"
                        " WHERE session_id = %s",
                        (user.user_id, t, own_sid),
                    )
            with self.pool.connection() as conn:
                conn.execute(
                    "UPDATE sessions SET used = true, last_seen = %s"
                    " WHERE session_id = %s AND user_id = %s",
                    (t, canonical, user.user_id),
                )
                token = secrets.token_urlsafe(32)
                conn.execute(
                    "INSERT INTO session_logins (token_hash, session_id, created_at, last_seen)"
                    " VALUES (%s, %s, %s, %s)",
                    (token_hash(token), canonical, t, t),
                )
            return user, token

    def logout(self, session_id: str | None) -> bool:
        if not session_id:
            return False
        with self.lock:
            with self.pool.connection() as conn:
                # 로그인 토큰은 서버에서 지운다. 사용자 세션 데이터는 남긴다 (다음 로그인에 이어 씀)
                if (
                    conn.execute(
                        "DELETE FROM session_logins WHERE token_hash = %s RETURNING session_id",
                        (token_hash(session_id),),
                    ).fetchone()
                    is not None
                ):
                    return True
                row = conn.execute(
                    "SELECT user_id FROM sessions WHERE session_id = %s", (session_id,)
                ).fetchone()
                if row is None or row[0] is not None:
                    return False
                conn.execute("DELETE FROM sessions WHERE session_id = %s", (session_id,))
            if (store := self._stores.pop(session_id, None)) is not None:
                store.close()
            return True

    def delete_account(self, session_id: str | None) -> dict | None:
        """로그인한 사용자의 계정과 연결된 모든 데이터를 지운다 (되돌릴 수 없음).

        - 본인 소유 세션 행을 지우면 ON DELETE CASCADE로 이용권·공지·사건·요청서·발송함·기록·문서·
          로그인 토큰이 모두 지워진다
        - oauth_accounts와 users도 같은 user_id 조건으로만 지운다 (다른 사용자 격리)
        - 게스트 세션이거나 없는 세션이면 None
        """
        if not session_id:
            return None
        closed: list[PgStore] = []
        with self.lock:
            t = self.clock()
            with self.pool.connection() as conn:
                hit = self._resolve(conn, session_id, t)
                if hit is None:
                    return None
                _sid, user_id, is_login = hit
                if not is_login or user_id is None:
                    return None
                sids = [
                    r[0]
                    for r in conn.execute(
                        "SELECT session_id FROM sessions WHERE user_id = %s", (user_id,)
                    ).fetchall()
                ]
                oauth = conn.execute(
                    "DELETE FROM oauth_accounts WHERE user_id = %s", (user_id,)
                ).rowcount
                conn.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))
                conn.execute("DELETE FROM users WHERE user_id = %s", (user_id,))
            for s in sids:
                if (store := self._stores.pop(s, None)) is not None:
                    closed.append(store)
        for store in closed:
            store.close()
        return {"user_id": user_id, "sessions": len(sids), "oauth_accounts": int(oauth or 0)}

    def account_counts(self) -> tuple[int, int]:
        with self.pool.connection() as conn:
            u = conn.execute("SELECT count(*) FROM users").fetchone()[0]
            a = conn.execute("SELECT count(*) FROM oauth_accounts").fetchone()[0]
        return int(u), int(a)


def make_registry(settings: "Settings") -> SessionRegistry | PgSessionRegistry:
    """DATABASE_URL이 있으면 Postgres(재시작해도 남음), 없으면 메모리 (테스트·키 없는 시연)."""
    kw = {
        "fixtures_dir": settings.fixtures_dir,
        "ttl_s": settings.session_ttl_s,
        "max_sessions": settings.max_sessions,
        "fresh_ttl_s": settings.session_fresh_ttl_s,
        # SEED_DEMO_FIXTURES=false 또는 PRODUCTION_MODE=true면 새 세션에 pass-a~d를 넣지 않는다
        "seed_fixtures": settings.demo_fixtures_enabled,
    }
    if not settings.database_url:
        return SessionRegistry(**kw)
    pool = open_pool(settings.database_url)
    if cleaned := init_db(pool):
        log.warning("멈춘 워커가 남긴 처리 중 사건 %d건을 오류로 정리했습니다", cleaned)
    Heartbeat(pool).start()  # 살아 있다는 표시 + 죽은 워커 작업 정리 (겹친 워커는 건드리지 않음)
    return PgSessionRegistry(pool, **kw)


class SessionCreateLimiter:
    """같은 곳(IP)에서 window_s 동안 limit개까지만 세션을 만든다. 넘으면 429."""

    def __init__(
        self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit, self.window_s, self.clock = limit, window_s, clock
        self.lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, client: str) -> bool:
        now = self.clock()
        with self.lock:
            for key in [k for k, q in self._hits.items() if q and now - q[-1] >= self.window_s]:
                del self._hits[key]  # 오래된 기록 정리 (메모리 상한)
            q = self._hits.setdefault(client, deque())
            while q and now - q[0] >= self.window_s:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True
