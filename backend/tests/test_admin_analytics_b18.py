"""B18 운영 분석 · B09 공유 유입 집계 · B10 실험 집계 — 관리자 키·일별 지표·합계."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.billing.store import BillingRegistry
from app.check import extensions as check_ext
from app.check.store import CheckRegistry
from app.config import get_settings
from app.main import app
from app.market.registry import MarketRegistry
from app.session import SessionCreateLimiter, SessionRegistry
from app.support.store import SupportRegistry
from app.v15.common import now_kst

FIX = Path(__file__).parent / "fixtures"
ADMIN = {"x-admin-token": "test-admin-token"}


@pytest.fixture
def analytics_env(monkeypatch):
    old = {
        key: getattr(app.state, key, None)
        for key in (
            "sessions",
            "session_limiter",
            "billing_registry",
            "check_registry",
            "support_registry",
            "market_registry",
            "guest_check_cache",
        )
    }
    app.state.sessions = SessionRegistry(FIX, ttl_s=3600, max_sessions=100, seed_fixtures=False)
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    app.state.billing_registry = BillingRegistry()
    app.state.check_registry = CheckRegistry()
    app.state.support_registry = SupportRegistry()
    app.state.market_registry = MarketRegistry()
    app.state.guest_check_cache = None
    monkeypatch.setattr(get_settings(), "usage_admin_token", "test-admin-token")
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    try:
        yield
    finally:
        for key, value in old.items():
            setattr(app.state, key, value)


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def test_analytics_requires_admin_key_and_disables_cache(analytics_env, monkeypatch):
    c = _guest()
    for headers in ({}, {"x-admin-token": "wrong"}):
        for path in (
            "/api/admin/analytics/daily",
            "/api/admin/analytics/share-funnel",
            "/api/admin/analytics/experiments",
            "/api/admin/analytics/partners",
            "/api/admin/analytics/overview",
        ):
            r = c.get(path, headers=headers)
            assert r.status_code == 403 and r.json()["error"] == "admin_required"
    ok = c.get("/api/admin/analytics/overview", headers=ADMIN)
    assert ok.status_code == 200 and ok.headers["cache-control"] == "no-store"

    monkeypatch.setattr(get_settings(), "usage_admin_token", "")
    missing = c.get("/api/admin/analytics/daily", headers={"x-admin-token": ""})
    assert missing.status_code == 503 and missing.json()["error"] == "admin_not_configured"


def test_empty_analytics_is_honest_and_days_are_validated(analytics_env):
    c = _guest()
    empty = c.get("/api/admin/analytics/daily", headers=ADMIN).json()
    assert empty["days"] == 14 and len(empty["daily"]) == 14
    assert all(v == 0 for v in empty["totals"].values())
    assert empty["to"] == now_kst().date().isoformat()
    assert [m["key"] for m in empty["metrics"]][:4] == [
        "payments_created",
        "payments_paid_count",
        "payments_paid_krw",
        "refunds_count",
    ]
    for bad in (0, 91):
        r = c.get(f"/api/admin/analytics/daily?days={bad}", headers=ADMIN)
        assert r.status_code == 422


def test_overview_aggregates_payments_funnel_experiments_support_and_partners(analytics_env):
    owner, visitor = _guest(), _guest()

    # 결제·환불(모의) 1건
    created = owner.post(
        "/api/billing/payments", json={"plan_id": "report_single", "idempotency_key": "an-pay-1"}
    )
    assert created.status_code == 201
    pid = created.json()["payment_id"]
    assert owner.post(f"/api/billing/payments/{pid}/approve").status_code == 200
    assert (
        owner.post(f"/api/billing/payments/{pid}/refund", json={"reason": "테스트"}).status_code
        == 200
    )

    # 점검 → 공유 링크 → 유입 이벤트 click → free
    analyzed = owner.post(
        "/api/check/analyze", json={"text": "제1조 위약금은 계약금액의 30%로 한다."}
    )
    assert analyzed.status_code == 201, analyzed.text
    cid = analyzed.json()["check_id"]
    share = owner.post(f"/api/check/{cid}/share")
    assert share.status_code == 200, share.text
    token = share.json()["token"]
    for stage in ("click", "free"):
        ev = visitor.post(f"/api/r/{token}/events", json={"stage": stage, "visitor_id": "v-1"})
        assert ev.status_code == 201, ev.text

    # 실험 배정·노출·전환
    assigned = visitor.get("/api/experiments/check_checkout/assignment?subject_id=s-1").json()
    assert assigned["variant"] in ("A", "B")
    assert (
        visitor.post(
            "/api/experiments/check_checkout/exposures",
            json={"subject_id": "s-1", "context": "check"},
        ).status_code
        == 201
    )
    assert (
        visitor.post(
            "/api/experiments/check_checkout/conversions", json={"subject_id": "s-1"}
        ).status_code
        == 201
    )

    # 문의 접수 1건
    ticket = visitor.post(
        "/api/support/tickets", json={"category": "bug", "subject": "오류", "body": "안 열려요"}
    )
    assert ticket.status_code == 201, ticket.text

    # 제휴 항목 + 클릭 + 예약
    offer = owner.post(
        "/api/market/partner-offers",
        headers=ADMIN,
        json={
            "vendor_name": "연남 필라테스",
            "title": "체험권",
            "industry": "필라테스",
            "region": "마포구",
            "price": 500_000,
            "link": "https://partner.example.com/x",
            "affiliate": True,
            "label": "제휴",
        },
    )
    assert offer.status_code == 201, offer.text
    oid = offer.json()["offer_id"]
    assert (
        visitor.post(
            f"/api/market/partner-offers/{oid}/clicks", json={"visitor_id": "v-1"}
        ).status_code
        == 201
    )
    assert (
        visitor.post(
            f"/api/market/partner-offers/{oid}/bookings",
            json={"visitor_id": "v-1", "idempotency_key": "bk-1"},
        ).status_code
        == 201
    )

    body = owner.get("/api/admin/analytics/overview?days=7", headers=ADMIN).json()
    daily = body["daily"]
    assert daily["days"] == 7 and len(daily["daily"]) == 7
    today = daily["daily"][-1]
    assert today["date"] == now_kst().date().isoformat()
    assert today["payments_created"] == 1 and today["payments_paid_count"] == 1
    assert today["payments_paid_krw"] == 2900
    assert today["refunds_count"] == 1 and today["refunds_krw"] == 2900
    assert today["share_links_created"] == 1
    assert today["funnel_click"] == 1 and today["funnel_free"] == 1 and today["funnel_paid"] == 0
    assert today["experiment_assigned"] == 1
    assert today["experiment_exposed"] == 1 and today["experiment_converted"] == 1
    assert today["support_opened"] == 1 and today["support_closed"] == 0
    assert today["partner_clicks"] == 1 and today["partner_bookings"] == 1
    assert daily["totals"] == {k: today[k] for k in daily["totals"]}

    funnel = body["share_funnel"]
    assert funnel["share_count"] == 1 and funnel["active_share_count"] == 1
    assert funnel["counts"] == {"click": 1, "free": 1, "paid": 0}
    assert funnel["conversion"]["click_to_free"] == 1.0
    assert funnel["conversion"]["free_to_paid"] == 0.0
    assert funnel["shares"][0]["check_id"] == cid
    assert funnel["shares"][0]["counts"]["click"] == 1
    assert funnel["checks"][0]["check_id"] == cid

    experiments = body["experiments"]
    assert experiments["experiment_count"] == 1
    exp = experiments["experiments"][0]
    assert exp["experiment"] == "check_checkout"
    assert exp["total_assigned"] == 1 and exp["total_exposed"] == 1 and exp["total_converted"] == 1
    group = next(g for g in exp["groups"] if g["variant"] == assigned["variant"])
    assert group["assigned"] == 1 and group["converted"] == 1
    assert group["conversion_rate"] == 1.0

    partners = body["partners"]
    assert partners["clicks"] == 1 and partners["bookings"] == 1
    assert partners["conversion_rate"] == 1.0
    assert partners["days"][-1]["day"] == now_kst().date().isoformat()


def test_share_funnel_splits_by_token_and_marks_revoked(analytics_env):
    owner = _guest()
    analyzed = owner.post("/api/check/analyze", json={"text": "제1조 위약금 30%."})
    cid = analyzed.json()["check_id"]
    first = owner.post(f"/api/check/{cid}/share").json()["token"]
    second = owner.post(f"/api/check/{cid}/share").json()["token"]
    for visitor, stage in (("v1", "click"), ("v2", "click"), ("v1", "free")):
        assert (
            TestClient(app)
            .post(f"/api/r/{first}/events", json={"stage": stage, "visitor_id": visitor})
            .status_code
            == 201
        )
    checks = app.state.check_registry
    check_ext.record_paid_conversion(checks, first, visitor_id="v1", unlocked_check_id="chk-mine")
    # 예전 화면이 '유료 공유본을 봤다'고 보낸 paid(출처 없음)는 결제가 아니라서 세지 않는다
    checks.put_kv(
        "funnel_event",
        "fun-old",
        {"event_id": "fun-old", "token": first, "check_id": cid, "stage": "paid", "at": "x"},
    )
    assert owner.delete(f"/api/r/{second}").status_code == 200

    funnel = owner.get("/api/admin/analytics/share-funnel", headers=ADMIN).json()
    assert funnel["share_count"] == 2 and funnel["active_share_count"] == 1
    assert funnel["counts"] == {"click": 2, "free": 1, "paid": 1}
    assert funnel["conversion"] == {
        "click_to_free": 0.5,
        "free_to_paid": 1.0,
        "click_to_paid": 0.5,
    }
    by_token = {row["token"]: row for row in funnel["shares"]}
    assert by_token[first]["active"] is True and by_token[first]["counts"]["click"] == 2
    assert by_token[second]["revoked"] is True and by_token[second]["active"] is False
    assert by_token[second]["counts"] == {"click": 0, "free": 0, "paid": 0}


def test_experiments_overview_groups_a_b_for_multiple_subjects(analytics_env):
    c = _guest()
    variants = []
    for i in range(4):
        a = c.get(f"/api/experiments/hero_copy/assignment?subject_id=user-{i}").json()
        variants.append(a["variant"])
    c.post("/api/experiments/hero_copy/exposures", json={"subject_id": "user-0"})
    c.post("/api/experiments/hero_copy/conversions", json={"subject_id": "user-0"})
    out = c.get("/api/admin/analytics/experiments", headers=ADMIN).json()
    assert out["experiment_count"] == 1
    exp = out["experiments"][0]
    assert exp["experiment"] == "hero_copy" and exp["total_assigned"] == 4
    assert sum(g["assigned"] for g in exp["groups"]) == 4
    assert exp["total_converted"] == 1
    for group in exp["groups"]:
        expected = round(group["converted"] / group["assigned"], 4) if group["assigned"] else None
        assert group["conversion_rate"] == expected
    assert {g["variant"] for g in exp["groups"]} == {"A", "B"}
