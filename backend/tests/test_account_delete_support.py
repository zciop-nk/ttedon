"""계정·세션이 지워지면 support_store의 문의·신고도 정리한다 (메모리 + Postgres).

계정 삭제, 세션 삭제, 게스트 로그아웃, 게스트 만료, 게스트로 접수한 뒤 기존 계정에 로그인한 경우.
"""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.billing.store import BillingRegistry
from app.config import get_settings
from app.family.store import FamilyRegistry
from app.main import app
from app.market.registry import MarketRegistry
from app.session import COOKIE, PgSessionRegistry, SessionCreateLimiter, SessionRegistry
from app.support import service as support_service
from app.support.store import SupportRegistry

FIX = Path(__file__).parent / "fixtures"
ADMIN = {"x-admin-token": "test-admin-token"}


@pytest.fixture(params=["memory", "postgres"])
def support_env(request, monkeypatch):
    pool = None
    if request.param == "postgres":
        pool = request.getfixturevalue("pg_pool")
        with pool.connection() as conn:
            conn.execute("TRUNCATE users CASCADE")
    kw = {"ttl_s": 3600, "max_sessions": 50, "seed_fixtures": False}
    support = SupportRegistry(pool)
    support.clear()
    values = {
        "sessions": PgSessionRegistry(pool, FIX, **kw) if pool else SessionRegistry(FIX, **kw),
        "session_limiter": SessionCreateLimiter(limit=1000, window_s=600),
        "family_registry": FamilyRegistry(pool),
        "billing_registry": BillingRegistry(pool),
        "market_registry": MarketRegistry(pool),
        "support_registry": support,
        "oauth_provider": StubOAuthProvider(),
    }
    values["sessions"].on_guest_expired = partial(support_service.anonymize_sessions, support)
    monkeypatch.setattr(get_settings(), "usage_admin_token", "test-admin-token")
    old = {key: getattr(app.state, key, None) for key in values}
    for key, value in values.items():
        setattr(app.state, key, value)
    try:
        yield support
    finally:
        for key, value in old.items():
            setattr(app.state, key, value)
        support.clear()


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _login(c: TestClient, subject: str) -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return c


def _file(c: TestClient, tag: str) -> tuple[str, str]:
    """문의 1건과 신고 1건을 넣고 담당자 답변·처리 결과까지 붙인다."""
    t = c.post(
        "/api/support/tickets",
        json={"category": "payment", "subject": f"{tag} 제목", "body": f"{tag} 본문"},
    )
    assert t.status_code == 201, t.text
    r = c.post(
        "/api/reports",
        json={
            "target_type": "transaction",
            "target_id": f"{tag}-target",
            "transaction_id": f"{tag}-deal",
            "listing_id": f"{tag}-listing",
            "category": "dispute",
            "reason": f"{tag} 사유",
            "details": f"{tag} 상세",
        },
    )
    assert r.status_code == 201, r.text
    tid, rid = t.json()["ticket_id"], r.json()["report_id"]
    staff = TestClient(app)
    for path, body in (
        (f"/api/support/tickets/{tid}/status", {"status": "answered", "reply": f"{tag} 답변"}),
        (f"/api/reports/{rid}/status", {"status": "resolved", "resolution": f"{tag} 결과"}),
    ):
        res = staff.post(path, json=body, headers=ADMIN)
        assert res.status_code == 200, res.text
    return tid, rid


def test_account_delete_scrubs_own_support_records_only(support_env):
    mine, other = _login(_guest(), "sup-me"), _login(_guest(), "sup-other")
    uid = mine.get("/api/me").json()["user_id"]
    sid = app.state.sessions.session_id_for_cookie(mine.cookies.get(COOKIE))
    tid, rid = _file(mine, "내것")
    other_tid, other_rid = _file(other, "남의것")
    before = {
        "ticket": support_env.get("ticket", tid),
        "report": support_env.get("report", rid),
        "other_ticket": support_env.get("ticket", other_tid),
        "other_report": support_env.get("report", other_rid),
    }

    res = mine.delete("/api/account")
    assert res.status_code == 200, res.text

    ticket, report = support_env.get("ticket", tid), support_env.get("report", rid)
    stored = json.dumps([ticket, report], ensure_ascii=False)
    for leaked in (uid, sid, "내것"):
        assert leaked not in stored, f"문의·신고에 {leaked!r}가 남았다"
    assert res.json()["support"] == {"tickets_anonymized": 1, "reports_anonymized": 1}

    # 접수 번호·분류·처리 상태·시각은 그대로
    for key in ("ticket_id", "category", "status", "sla_due_at", "created_at", "updated_at"):
        assert ticket[key] == before["ticket"][key]
    for key in (
        "report_id",
        "category",
        "flow",
        "target_type",
        "status",
        "sla_due_at",
        "created_at",
        "updated_at",
        "resolved_at",
    ):
        assert report[key] == before["report"][key]
    for row, old in ((ticket, before["ticket"]), (report, before["report"])):
        assert [(e["status"], e["at"]) for e in row["events"]] == [
            (e["status"], e["at"]) for e in old["events"]
        ]
        assert row["anonymized_at"]

    # 다른 사용자의 기록은 한 글자도 바뀌지 않는다
    assert support_env.get("ticket", other_tid) == before["other_ticket"]
    assert support_env.get("report", other_rid) == before["other_report"]
    assert other.get(f"/api/support/tickets/{other_tid}").json()["body"] == "남의것 본문"


def test_records_filed_as_guest_before_first_login_are_scrubbed(support_env):
    """첫 로그인은 게스트 세션을 그대로 계정에 묶는다. 그 전에 낸 문의도 이 계정의 기록이다."""
    c = _guest()
    sid = c.cookies.get(COOKIE)
    tid, rid = _file(c, "로그인전")
    _login(c, "sup-guest-first")

    res = c.delete("/api/account")
    assert res.status_code == 200, res.text
    stored = json.dumps(
        [support_env.get("ticket", tid), support_env.get("report", rid)], ensure_ascii=False
    )
    assert sid not in stored and "로그인전" not in stored


def _sid(c: TestClient) -> str:
    return app.state.sessions.session_id_for_cookie(c.cookies.get(COOKIE))


def _rows(reg: SupportRegistry, ids: tuple[str, str]) -> tuple[dict, dict]:
    return reg.get("ticket", ids[0]), reg.get("report", ids[1])


def _assert_scrubbed(reg: SupportRegistry, ids: tuple[str, str], *leaks: str) -> None:
    rows = _rows(reg, ids)
    stored = json.dumps(rows, ensure_ascii=False)
    for leaked in leaks:
        assert leaked not in stored, f"문의·신고에 {leaked!r}가 남았다"
    assert rows[0]["status"] == "answered" and rows[1]["status"] == "resolved"
    assert all(row["anonymized_at"] for row in rows)


@pytest.mark.parametrize("how", ["logout", "delete_session"])
def test_guest_ending_session_scrubs_own_support_records_only(support_env, how):
    guest, other = _guest(), _guest()
    sid, ids, other_ids = _sid(guest), _file(guest, "내것"), _file(other, "남의것")
    before = _rows(support_env, other_ids)

    if how == "logout":
        assert guest.post("/api/auth/logout").status_code == 200
    else:
        assert guest.delete("/api/session").status_code == 204

    _assert_scrubbed(support_env, ids, sid, "내것")
    assert _rows(support_env, other_ids) == before


def test_account_session_delete_scrubs_but_logout_keeps(support_env):
    c = _login(_guest(), "sup-session")
    uid, sid, ids = c.get("/api/me").json()["user_id"], _sid(c), _file(c, "내것")
    before = _rows(support_env, ids)

    # 계정 로그아웃은 데이터를 지우지 않는다
    assert c.post("/api/auth/logout").status_code == 200
    assert _rows(support_env, ids) == before

    _login(c, "sup-session")
    assert c.delete("/api/session").status_code == 204
    _assert_scrubbed(support_env, ids, uid, sid, "내것")


def test_guest_expiry_scrubs_only_expired_sessions(support_env):
    reg = app.state.sessions
    start = reg.clock()
    now = [start]
    reg.clock = lambda: now[0]
    account = _login(_guest(), "sup-stays")
    account_ids = _file(account, "계정것")
    expired = _guest()
    sid, ids = _sid(expired), _file(expired, "만료")
    now[0] = start + 3000
    fresh = _guest()
    fresh_ids = _file(fresh, "최근")
    kept = _rows(support_env, account_ids), _rows(support_env, fresh_ids)

    now[0] = start + 3700  # expired만 ttl_s(3600)를 넘긴다
    _guest()  # 새 세션을 만들 때 만료된 게스트를 지운다

    _assert_scrubbed(support_env, ids, sid, "만료")
    assert (_rows(support_env, account_ids), _rows(support_env, fresh_ids)) == kept


def test_guest_records_follow_login_to_existing_account(support_env):
    first = _login(_guest(), "sup-merge")
    uid = first.get("/api/me").json()["user_id"]
    guest, other = _guest(), _guest()
    guest_sid, ids, other_ids = _sid(guest), _file(guest, "로그인전"), _file(other, "남의것")
    before = _rows(support_env, other_ids)

    _login(guest, "sup-merge")  # 게스트 세션이 기존 계정 세션으로 합쳐진다
    ticket, report = _rows(support_env, ids)
    assert ticket["owner_principal"] == report["reporter_principal"] == f"user:{uid}"
    assert ticket["owner_session_id"] == report["reporter_session_id"] == _sid(first)
    assert guest.get(f"/api/support/tickets/{ids[0]}").json()["body"] == "로그인전 본문"

    assert guest.delete("/api/account").status_code == 200
    _assert_scrubbed(support_env, ids, uid, guest_sid, "로그인전")
    assert _rows(support_env, other_ids) == before


def test_switching_accounts_does_not_move_support_records(support_env):
    c = _login(_guest(), "sup-a")
    ids = _file(c, "A것")
    before = _rows(support_env, ids)
    _login(c, "sup-b")
    assert _rows(support_env, ids) == before


def test_app_wires_guest_expiry_to_support_registry():
    from app.main import app as real_app

    assert real_app.state.sessions.on_guest_expired is not None
