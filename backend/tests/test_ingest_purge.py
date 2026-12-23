"""세션·계정이 지워지면 자동 수집 데이터(수신 토큰·이벤트·타임라인·중복표)도 즉시 파기된다.

메모리 + Postgres 같은 규칙. 게스트 세션 삭제·게스트 로그아웃·게스트 만료·계정 삭제·
게스트로 만든 뒤 로그인(소유 승계)을 확인한다. 다른 사용자의 기록은 남는다.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.ingest import service as ingest_service
from app.ingest.store import COLLECTIONS, IngestRegistry
from app.main import app
from app.session import (
    COOKIE,
    PgSessionRegistry,
    SessionCreateLimiter,
    SessionRegistry,
)

FIX = app.state.settings.fixtures_dir


@pytest.fixture(params=["memory", "postgres"])
def ingest_env(request):
    pool = None
    if request.param == "postgres":
        pool = request.getfixturevalue("pg_pool")
        with pool.connection() as conn:
            conn.execute("TRUNCATE users CASCADE")
    kw = {"ttl_s": 3600, "max_sessions": 50, "seed_fixtures": False}
    reg = IngestRegistry(pool)
    reg.clear()
    sessions = PgSessionRegistry(pool, FIX, **kw) if pool else SessionRegistry(FIX, **kw)
    sessions.on_guest_expired = lambda ids: ingest_service.purge_owner(reg, session_ids=ids)
    values = {
        "sessions": sessions,
        "ingest_registry": reg,
        "session_limiter": SessionCreateLimiter(limit=1000, window_s=600),
        "oauth_provider": StubOAuthProvider(),
    }
    old = {k: getattr(app.state, k, None) for k in values}
    for k, v in values.items():
        setattr(app.state, k, v)
    try:
        yield reg, sessions
    finally:
        for k, v in old.items():
            setattr(app.state, k, v)
        reg.clear()


def _guest() -> TestClient:
    c = TestClient(app)
    r = c.post("/api/session")
    assert r.status_code == 201, r.text
    return c


def _login(c: TestClient, subject: str) -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    r = c.get("/api/auth/google/login", follow_redirects=True)
    assert r.status_code == 200, r.text
    return c


def _sid(c: TestClient) -> str:
    return app.state.sessions.session_id_for_cookie(c.cookies.get(COOKIE))


def _token(c: TestClient, label: str = "테스트 기기") -> dict:
    r = c.post("/api/ingest/tokens", json={"label": label})
    assert r.status_code == 201, r.text
    return r.json()


def _send(token: str, text: str, external_id: str, sender: str = "김민수"):
    return TestClient(app).post(
        "/api/ingest/event",
        json={"source": "ios_sms", "sender_name": sender, "text": text, "external_id": external_id},
        headers={"Authorization": f"Bearer {token}"},
    )


def _seed(c: TestClient, tag: str) -> str:
    token = _token(c, f"토큰 {tag}")["token"]
    first = _send(token, "50만 원 빌려줄 수 있어?", f"{tag}-1")
    assert first.status_code == 201, first.text
    second = _send(token, "30만 원 보냈어", f"{tag}-2")
    assert second.status_code == 201, second.text
    return token


def _total(reg: IngestRegistry) -> int:
    return sum(len(reg.list(c)) for c in COLLECTIONS)


def test_delete_session_purges_guest_ingest_data(ingest_env):
    reg, _sessions = ingest_env
    c = _guest()
    token = _seed(c, "guest")
    assert _total(reg) == 6  # token 1·event 2·timeline 1·dedupe 2

    res = c.delete("/api/session")
    assert res.status_code == 204
    assert _total(reg) == 0
    # 지운 토큰으로는 바로 거절
    rejected = _send(token, "10만 원 빌려줄 수 있어?", "after-delete")
    assert rejected.status_code == 401 and rejected.json()["error"] == "invalid_ingest_token"


def test_guest_logout_purges_ingest_data(ingest_env):
    reg, _sessions = ingest_env
    c = _guest()
    _seed(c, "logout")
    assert _total(reg) == 6
    assert c.post("/api/auth/logout").status_code == 200
    assert _total(reg) == 0


def test_delete_account_purges_ingest_data_and_keeps_others(ingest_env):
    reg, _sessions = ingest_env
    a = _guest()
    a_token = _seed(a, "alice")
    a = _login(a, "alice")
    uid_a = a.get("/api/me").json()["user_id"]

    b = _guest()
    b_token = _seed(b, "bob")
    b = _login(b, "bob")
    uid_b = b.get("/api/me").json()["user_id"]
    assert uid_a != uid_b

    res = a.delete("/api/account")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["deleted"] is True
    assert body["ingest"]["total"] == 6  # token 1·event 2·timeline 1·dedupe 2
    assert body["ingest"]["token"] == 1 and body["ingest"]["timeline"] == 1
    # 남은 것은 B의 기록뿐이다 (6건)
    assert _total(reg) == 6
    assert all(e.get("owner_user_id") == uid_b for e in reg.list("token"))
    assert _send(a_token, "50만 원 빌려줄 수 있어?", "alice-after").status_code == 401
    assert _send(b_token, "10만 원 빌려줄 수 있어?", "bob-after").status_code == 201

    b.delete("/api/account")
    assert _total(reg) == 0


def test_guest_login_transfers_ingest_ownership(ingest_env):
    reg, _sessions = ingest_env
    c = _guest()
    token = _seed(c, "carry")  # 게스트로 토큰·이벤트·타임라인 생성
    c = _login(c, "carry-user")
    uid = c.get("/api/me").json()["user_id"]
    sid = _sid(c)

    for coll in ("token", "event", "timeline", "dedupe"):
        rows = reg.list(coll)
        assert rows, coll
        assert all(r.get("owner_user_id") == uid for r in rows), coll
        assert all(r.get("owner_session_id") == sid for r in rows), coll

    # 로그인 뒤에도 같은 토큰이 그대로 동작하고, 같은 사람 타임라인에 이어진다
    more = _send(token, "다음 달 15일까지 갚을게", "carry-3")
    assert more.status_code == 201, more.text
    timelines = c.get("/api/ingest/timelines").json()["timelines"]
    assert len(timelines) == 1 and len(timelines[0]["entries"]) == 3
    assert c.get("/api/ingest/tokens").json()["tokens"][0]["used_today"] == 3


def test_guest_session_expiry_purges_ingest_data():
    reg = IngestRegistry(None)
    clock = [1000.0]
    sessions = SessionRegistry(
        FIX, ttl_s=10, max_sessions=10, seed_fixtures=False, clock=lambda: clock[0]
    )
    sessions.on_guest_expired = lambda ids: ingest_service.purge_owner(reg, session_ids=ids)
    old = {
        k: getattr(app.state, k, None) for k in ("sessions", "ingest_registry", "session_limiter")
    }
    app.state.sessions = sessions
    app.state.ingest_registry = reg
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    try:
        c = _guest()
        _seed(c, "expire")
        assert _total(reg) == 6
        clock[0] += 11  # 마지막 사용 뒤 TTL이 지났다
        assert c.get("/api/ingest/tokens").status_code == 401
        assert _total(reg) == 0
    finally:
        for k, v in old.items():
            setattr(app.state, k, v)
