"""계정·세션이 지워지면 점검 공유 링크(/api/r/{token})도 즉시 파기한다 (S-16, memory + Postgres).

계정 삭제, 세션 삭제, 게스트 로그아웃, 게스트로 만든 뒤 기존 계정에 로그인한 경우,
게스트 세션 만료, 비회원 점검 TTL 만료. 남의 링크는 그대로 둔다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.check import service as check_service
from app.check.store import CheckRegistry, GuestCheckCache
from app.main import app
from app.session import (
    COOKIE,
    PgSessionRegistry,
    SessionCreateLimiter,
    SessionRegistry,
    expired_hooks,
)

FIX = Path(__file__).parent / "fixtures"
TEXT = "제1조 (양도) 회원은 사업자 동의를 받아 양도할 수 있다. 제2조 (위약금) 20%."


@pytest.fixture(params=["memory", "postgres"])
def check_env(request):
    pool = None
    if request.param == "postgres":
        pool = request.getfixturevalue("pg_pool")
        with pool.connection() as conn:
            conn.execute("TRUNCATE users CASCADE")
    kw = {"ttl_s": 3600, "max_sessions": 50, "seed_fixtures": False}
    checks = CheckRegistry(pool)
    checks.clear()
    cache = GuestCheckCache(ttl_s=1800, pool=pool)
    cache.clear()
    cache.on_expired = lambda check_ids: check_service.purge_owned_shares(
        checks, check_ids=check_ids
    )
    sessions = PgSessionRegistry(pool, FIX, **kw) if pool else SessionRegistry(FIX, **kw)
    sessions.on_guest_expired = expired_hooks(
        lambda ids: check_service.purge_owned_shares(checks, session_ids=ids)
    )
    values = {
        "sessions": sessions,
        "session_limiter": SessionCreateLimiter(limit=1000, window_s=600),
        "check_registry": checks,
        "guest_check_cache": cache,
        "oauth_provider": StubOAuthProvider(),
    }
    old = {key: getattr(app.state, key, None) for key in values}
    for key, value in values.items():
        setattr(app.state, key, value)
    try:
        yield checks
    finally:
        for key, value in old.items():
            setattr(app.state, key, value)
        checks.clear()
        cache.clear()


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _login(c: TestClient, subject: str) -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return c


def _share(c: TestClient) -> str:
    made = c.post("/api/check/analyze", json={"text": TEXT})
    assert made.status_code == 201, made.text
    cid = made.json()["check_id"]
    share = c.post(f"/api/check/{cid}/share")
    assert share.status_code == 200, share.text
    token = share.json()["token"]
    assert TestClient(app).get(f"/api/r/{token}").status_code == 200
    return token


def test_account_delete_destroys_check_share_links(check_env):
    mine = _login(_guest(), "check-share-me")
    other = _login(_guest(), "check-share-other")
    token = _share(mine)
    other_token = _share(other)
    assert check_env.get_share(token)["owner_user_id"].startswith("usr-")

    res = mine.delete("/api/account")
    assert res.status_code == 200, res.text
    assert res.json()["check_shares"] == {"links_deleted": 1}

    assert check_env.get_share(token) is None
    assert TestClient(app).get(f"/api/r/{token}").status_code == 404
    # 남의 링크는 그대로 열린다
    assert check_env.get_share(other_token) is not None
    assert TestClient(app).get(f"/api/r/{other_token}").status_code == 200


def test_session_delete_destroys_check_share_links(check_env):
    mine = _login(_guest(), "check-share-session")
    other = _login(_guest(), "check-share-stays")
    token, other_token = _share(mine), _share(other)

    assert mine.delete("/api/session").status_code == 204
    assert check_env.get_share(token) is None
    assert TestClient(app).get(f"/api/r/{token}").status_code == 404
    assert check_env.get_share(other_token) is not None


def test_guest_logout_destroys_check_share_links(check_env):
    mine, other = _guest(), _guest()
    token, other_token = _share(mine), _share(other)

    assert mine.post("/api/auth/logout").status_code == 200
    assert check_env.get_share(token) is None
    assert TestClient(app).get(f"/api/r/{token}").status_code == 404
    assert TestClient(app).get(f"/api/r/{other_token}").status_code == 200


def test_account_logout_keeps_check_share_links(check_env):
    mine = _login(_guest(), "check-share-logout")
    token = _share(mine)
    assert mine.post("/api/auth/logout").status_code == 200
    assert TestClient(app).get(f"/api/r/{token}").status_code == 200


@pytest.mark.parametrize("path", ["/api/account", "/api/session"])
def test_guest_link_follows_login_to_existing_account(check_env, path):
    """게스트로 만든 링크는 기존 계정에 로그인해도 열리고, 그 계정을 지우면 함께 지워진다."""
    _login(_guest(), "check-share-existing")
    mine, other = _guest(), _guest()
    token, other_token = _share(mine), _share(other)

    _login(mine, "check-share-existing")
    assert TestClient(app).get(f"/api/r/{token}").status_code == 200

    assert mine.delete(path).status_code in (200, 204)
    assert check_env.get_share(token) is None
    assert TestClient(app).get(f"/api/r/{token}").status_code == 404
    assert TestClient(app).get(f"/api/r/{other_token}").status_code == 200


def test_guest_session_expiry_destroys_check_share_links(check_env):
    reg = app.state.sessions
    start = reg.clock()
    now = [start]
    reg.clock = lambda: now[0]
    expired = _guest()
    sid = reg.session_id_for_cookie(expired.cookies.get(COOKIE))
    token = _share(expired)

    now[0] = start + 3700  # ttl_s(3600)를 넘긴다
    _guest()  # 새 세션을 만들 때 만료된 게스트를 지운다

    assert check_env.get_share(token) is None
    assert TestClient(app).get(f"/api/r/{token}").status_code == 404
    assert sid  # 만료된 세션 ID로 지워졌다


def test_guest_check_ttl_expiry_destroys_check_share_links():
    """비회원 점검 임시 캐시가 TTL로 지워지면 그 점검의 공유 링크도 같이 지운다."""
    now = [1000.0]
    checks = CheckRegistry()
    cache = GuestCheckCache(ttl_s=60, clock=lambda: now[0])
    cache.on_expired = lambda check_ids: check_service.purge_owned_shares(
        checks, check_ids=check_ids
    )
    record = {"check_id": "chk-ttl-1", "items": []}
    cache.put(record, "access-token")
    share = check_service.create_share(record, checks, owner={"session_id": "s-guest"})
    assert checks.get_share(share["token"]) is not None

    now[0] += 61
    assert cache.get("chk-ttl-1", "access-token")[0] == "expired"
    assert checks.get_share(share["token"]) is not None  # 아직 정리 전(grace)
    now[0] += GuestCheckCache.GRACE_S + 10
    cache.put({"check_id": "chk-ttl-2", "items": []}, "access-token-2")
    assert checks.get_share(share["token"]) is None


def test_app_wires_guest_expiry_and_check_ttl_to_share_purge():
    """앱 시작 상태의 훅이 점검 공유 링크 정리에 연결돼 있다."""
    checks = app.state.check_registry
    checks.clear()
    check_service.create_share(
        {"check_id": "chk-wired", "items": []},
        checks,
        owner={"session_id": "s-wired", "user_id": "u-wired"},
    )
    app.state.sessions.on_guest_expired(["s-wired"])
    assert checks.list_shares() == []

    share = check_service.create_share(
        {"check_id": "chk-wired-ttl", "items": []}, checks, owner={"check_id": "x"}
    )
    assert app.state.guest_check_cache.on_expired is not None
    app.state.guest_check_cache.on_expired(["chk-wired-ttl"])
    assert checks.get_share(share["token"]) is None
