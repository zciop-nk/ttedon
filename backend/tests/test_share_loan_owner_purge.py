"""세션·계정이 지워지면 그 소유자의 차용 공유 링크도 닫고 지운다 (메모리 + Postgres).

세션 삭제, 계정 삭제, 게스트 로그아웃, 게스트 만료, 게스트로 만든 뒤 로그인한 경우.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.billing.store import BillingRegistry
from app.events.event_log import EventLogRegistry
from app.family.store import FamilyRegistry
from app.main import app
from app.market.registry import MarketRegistry
from app.session import (
    COOKIE,
    PgSessionRegistry,
    SessionCreateLimiter,
    SessionRegistry,
    expired_hooks,
)
from app.share.store import LoanShareRegistry
from app.support.store import SupportRegistry

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(params=["memory", "postgres"])
def share_env(request):
    pool = None
    if request.param == "postgres":
        pool = request.getfixturevalue("pg_pool")
        with pool.connection() as conn:
            conn.execute("TRUNCATE users CASCADE")
    kw = {"ttl_s": 3600, "max_sessions": 50, "seed_fixtures": False}
    shares = LoanShareRegistry(pool)
    shares.clear()
    values = {
        "sessions": PgSessionRegistry(pool, FIX, **kw) if pool else SessionRegistry(FIX, **kw),
        "session_limiter": SessionCreateLimiter(limit=1000, window_s=600),
        "family_registry": FamilyRegistry(pool),
        "billing_registry": BillingRegistry(pool),
        "market_registry": MarketRegistry(pool),
        "support_registry": SupportRegistry(pool),
        "share_registry": shares,
        "event_log_registry": EventLogRegistry(pool),
        "oauth_provider": StubOAuthProvider(),
    }
    values["sessions"].on_guest_expired = lambda ids: shares.delete_owned(session_ids=ids)
    old = {key: getattr(app.state, key, None) for key in values}
    for key, value in values.items():
        setattr(app.state, key, value)
    try:
        yield shares
    finally:
        for key, value in old.items():
            setattr(app.state, key, value)
        shares.clear()


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _login(c: TestClient, subject: str) -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return c


def _sid(c: TestClient) -> str:
    return app.state.sessions.session_id_for_cookie(c.cookies.get(COOKIE))


def _link(c: TestClient, alias: str) -> str:
    """약속 하나와 최대 기한(168시간) 공유 링크."""
    loan = c.post(
        "/api/loans",
        json={
            "role": "lender",
            "counterparty_ref": alias,
            "principal": 1_000_000,
            "due_on": "2027-01-15",
            "interest_kind": "none_explicit",
            "interest_basis": "msg-1",
            "funded": True,
        },
    )
    assert loan.status_code == 201, loan.text
    share = c.post(
        "/api/share/loan",
        json={"loan_id": loan.json()["loan"]["loan_id"], "expires_in_hours": 168},
    )
    assert share.status_code == 201, share.text
    token = share.json()["token"]
    assert _view(token).status_code == 200
    return token


def _view(token: str):
    return TestClient(app).get(f"/api/share/loan/{token}")


def _reply(token: str, tag: str):
    return TestClient(app).post(
        f"/api/share/loan/{token}/respond",
        json={"action": "request_change", "message": f"{tag} 답장", "idempotency_key": f"k-{tag}"},
    )


def _assert_gone(reg: LoanShareRegistry, token: str, tag: str, *leaks: str) -> None:
    for res in (_view(token), _reply(token, tag)):  # 같은 key 재전송으로도 내용이 나오지 않는다
        assert res.status_code == 404, res.text
    stored = json.dumps(reg.list_all(), ensure_ascii=False)
    for leaked in (token, f"{tag}별칭", f"{tag} 답장", *leaks):
        assert leaked not in stored, f"공유 링크 저장소에 {leaked!r}가 남았다"


@pytest.mark.parametrize("how", ["logout", "delete_session"])
def test_guest_ending_session_closes_own_links_only(share_env, how):
    guest, other = _guest(), _guest()
    sid = _sid(guest)
    token, open_token, other_token = (
        _link(guest, "내것별칭"),
        _link(guest, "내것별칭"),
        _link(other, "남의것별칭"),
    )
    assert _reply(token, "내것").status_code == 200
    before = share_env.get(other_token)

    if how == "logout":
        assert guest.post("/api/auth/logout").status_code == 200
    else:
        assert guest.delete("/api/session").status_code == 204

    _assert_gone(share_env, token, "내것", sid)
    _assert_gone(share_env, open_token, "내것", sid)
    assert share_env.get(other_token) == before
    assert _view(other_token).status_code == 200


def test_account_delete_closes_links_from_before_and_after_login(share_env):
    mine, other = _guest(), _login(_guest(), "share-other")
    first = _link(mine, "내것별칭")
    _login(mine, "share-me")
    uid, sid = mine.get("/api/me").json()["user_id"], _sid(mine)
    second, other_token = _link(mine, "내것별칭"), _link(other, "남의것별칭")
    assert _reply(second, "내것").status_code == 200
    before = share_env.get(other_token)

    res = mine.delete("/api/account")
    assert res.status_code == 200, res.text
    assert res.json()["loan_shares"] == {"links_deleted": 2}

    for token in (first, second):
        _assert_gone(share_env, token, "내것", uid, sid)
    assert share_env.get(other_token) == before


def test_account_session_delete_closes_links_but_logout_keeps(share_env):
    c = _login(_guest(), "share-session")
    uid, token = c.get("/api/me").json()["user_id"], _link(c, "내것별칭")

    # 계정 로그아웃은 데이터를 지우지 않으므로 상대가 계속 보고 답할 수 있다
    assert c.post("/api/auth/logout").status_code == 200
    assert _view(token).status_code == 200
    assert _reply(token, "내것").status_code == 200

    _login(c, "share-session")
    assert c.get("/api/share/loan/links").json()["count"] == 1
    assert c.delete("/api/session").status_code == 204
    _assert_gone(share_env, token, "내것", uid)


def test_guest_expiry_deletes_only_expired_links(share_env):
    reg = app.state.sessions
    start = reg.clock()
    now = [start]
    reg.clock = lambda: now[0]
    account_token = _link(_login(_guest(), "share-stays"), "계정별칭")
    expired = _guest()
    sid, token = _sid(expired), _link(expired, "만료별칭")
    now[0] = start + 3000
    fresh_token = _link(_guest(), "최근별칭")

    now[0] = start + 3700  # expired만 ttl_s(3600)를 넘긴다
    _guest()  # 새 세션을 만들 때 만료된 게스트를 지운다

    _assert_gone(share_env, token, "만료", sid)
    assert _view(account_token).status_code == 200
    assert _view(fresh_token).status_code == 200


@pytest.mark.parametrize("replied", [False, True])
def test_expired_guest_link_is_closed_before_cleanup_runs(share_env, replied):
    """만료 정리는 다른 요청이 와야 돈다. 그 전에 상대가 먼저 열어도 내용을 주지 않는다."""
    reg = app.state.sessions
    start = reg.clock()
    now = [start]
    reg.clock = lambda: now[0]
    token = _link(_guest(), "만료별칭")
    if replied:
        assert _reply(token, "만료").status_code == 200
    now[0] = start + 3700

    for res in (_reply(token, "만료"), _view(token)):
        assert res.status_code in (404, 410), res.text
        assert "별칭" not in res.text and "답장" not in res.text


def test_link_without_living_owner_is_closed(share_env):
    """정리가 실패했거나 이 수정 전에 세션이 지워져 남은 링크도 열리지 않는다."""
    guest = _guest()
    token = _link(guest, "고아별칭")
    app.state.sessions.drop(guest.cookies.get(COOKIE))

    for res in (_view(token), _reply(token, "고아")):
        assert res.status_code == 410
        assert res.json()["error"] == "share_owner_unavailable"


def test_guest_links_follow_login_to_existing_account(share_env):
    first = _login(_guest(), "share-merge")
    uid = first.get("/api/me").json()["user_id"]
    guest, other = _guest(), _guest()
    guest_sid = _sid(guest)
    token, other_token = _link(guest, "로그인전별칭"), _link(other, "남의것별칭")
    before = share_env.get(other_token)

    _login(guest, "share-merge")  # 게스트 세션이 기존 계정 세션으로 합쳐진다
    assert _view(token).status_code == 200
    assert _reply(token, "로그인전").status_code == 200
    links = guest.get("/api/share/loan/links").json()["items"]
    assert [x["token"] for x in links] == [token]

    assert guest.delete("/api/account").status_code == 200
    _assert_gone(share_env, token, "로그인전", uid, guest_sid)
    assert share_env.get(other_token) == before


def test_switching_accounts_does_not_move_links(share_env):
    c = _login(_guest(), "share-a")
    token = _link(c, "A별칭")
    before = share_env.get(token)
    _login(c, "share-b")
    assert share_env.get(token) == before
    assert c.get("/api/share/loan/links").json()["count"] == 0


def test_update_does_not_bring_back_deleted_link(share_env):
    """조회수·응답 저장과 삭제가 겹쳐도 지운 링크가 되살아나지 않는다 (다른 워커 포함)."""
    share_env.save({"token": "t-race", "owner_session_id": "s-race", "views": 0})
    other = LoanShareRegistry(share_env.pool) if share_env.pool else share_env
    worker = threading.Thread(target=other.delete_owned, kwargs={"session_ids": ["s-race"]})

    def bump(cur):
        worker.start()
        worker.join(0.5)  # 삭제가 끼어들 틈을 준다
        return {**cur, "views": 1}

    share_env.update("t-race", bump)
    worker.join(10)
    assert not worker.is_alive()
    assert share_env.get("t-race") is None
    assert share_env.update("t-race", lambda cur: cur) is None


def test_app_wires_guest_expiry_to_share_registry():
    reg = app.state.share_registry
    reg.save({"token": "t-wired", "owner_session_id": "s-wired"})
    app.state.sessions.on_guest_expired(["s-wired"])
    assert reg.get("t-wired") is None


def test_one_failing_expiry_hook_does_not_stop_the_next():
    seen: list[str] = []

    def broken(_ids):
        raise RuntimeError("db down")

    expired_hooks(broken, seen.extend)(["s-1"])
    assert seen == ["s-1"]
