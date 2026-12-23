"""계정 삭제(DELETE /api/account)가 support_store의 문의·신고도 정리한다 (메모리 + Postgres)."""

from __future__ import annotations

import json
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
