"""B13 빌링키·자동 갱신 어댑터 골격 + F08-02 가족 구독 연결 버튼 게이트.

외부 PG 호출 0: PG가 연결되지 않았거나 계약 전이면 503 으로 잠그고 상태를 바꾸지 않는다.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.billing import billing_key as bk
from app.billing.store import BillingRegistry
from app.config import get_settings
from app.family.store import FamilyRegistry
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def env(monkeypatch):
    old = {
        key: getattr(app.state, key, None)
        for key in ("sessions", "session_limiter", "family_registry", "billing_registry")
    }
    app.state.sessions = SessionRegistry(FIX, ttl_s=3600, max_sessions=100, seed_fixtures=False)
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    app.state.family_registry = FamilyRegistry()
    app.state.billing_registry = BillingRegistry()
    monkeypatch.setattr(get_settings(), "usage_admin_token", "test-admin-token")
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    monkeypatch.setattr(get_settings(), "billing_provider", "none")
    monkeypatch.setattr(get_settings(), "toss_payments_secret_key", "")
    monkeypatch.setattr(get_settings(), "toss_payments_client_key", "")
    try:
        yield app.state.billing_registry
    finally:
        for key, value in old.items():
            setattr(app.state, key, value)


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _provide_toss_keys(monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_provider", "toss")
    monkeypatch.setattr(get_settings(), "toss_payments_secret_key", "test-secret-key")
    monkeypatch.setattr(get_settings(), "toss_payments_client_key", "test-client-key")


def _family_with_member(owner: TestClient, member: TestClient) -> dict:
    g = owner.post("/api/family/groups", json={"name": "우리 가족", "alias": "엄마"}).json()
    fid = g["family_id"]
    inv = owner.post(f"/api/family/groups/{fid}/invites", json={}).json()
    acc = member.post(f"/api/family/invites/{inv['token']}/accept", json={"alias": "딸"})
    assert acc.status_code == 200, acc.text
    return {
        "family_id": fid,
        "owner_member_id": g["my_member_id"],
        "member_id": acc.json()["member_id"],
    }


# ================================================================ B13 빌링키·자동 갱신 골격


def test_billing_key_readiness_reports_locked_state_without_pg(env):
    anon = TestClient(app)
    r = anon.get("/api/billing/billing-key/readiness")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["billing_provider"] == "none"
    assert body["payment_connected"] is False
    assert body["billing_key_available"] is False
    assert body["auto_renew_available"] is False
    assert body["lock_reason"] == "payment_provider_not_configured"
    assert body["external_call_performed"] is False
    assert body["payment_test_mode"] is True


def test_billing_key_readiness_lists_missing_env_and_contract_lock(env, monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_provider", "toss")
    missing = TestClient(app).get("/api/billing/billing-key/readiness").json()
    assert missing["payment_connected"] is False
    assert "TOSS_PAYMENTS_SECRET_KEY" in missing["missing_env"]
    assert "TOSS_PAYMENTS_CLIENT_KEY" in missing["missing_env"]
    assert missing["billing_key_available"] is False

    _provide_toss_keys(monkeypatch)
    ready = TestClient(app).get("/api/billing/billing-key/readiness").json()
    assert ready["payment_connected"] is True
    assert ready["missing_env"] == []
    assert ready["billing_key_available"] is False  # PG 키만 있고 계약 전이라 잠금
    assert ready["auto_renew_available"] is False
    assert ready["lock_reason"] == "pg_contract_required"


def test_billing_key_and_renew_endpoints_are_locked_and_do_not_change_subscription(env):
    owner = _guest()
    sub = owner.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_personal", "idempotency_key": "b13-sub-1"},
    )
    assert sub.status_code == 201, sub.text
    sub_id = sub.json()["subscription_id"]
    before = owner.get("/api/billing/subscriptions").json()["subscriptions"][0]

    issue = owner.post(f"/api/billing/subscriptions/{sub_id}/billing-key")
    assert issue.status_code == 503, issue.text
    body = issue.json()
    assert body["error"] == "payment_provider_not_configured"
    assert body["payment_connected"] is False
    assert body["billing_key_available"] is False
    assert body["external_call_performed"] is False

    revoked = owner.delete(f"/api/billing/subscriptions/{sub_id}/billing-key")
    assert revoked.status_code == 503
    assert revoked.json()["payment_connected"] is False

    renewed = owner.post(f"/api/billing/subscriptions/{sub_id}/renew")
    assert renewed.status_code == 503
    assert renewed.json()["payment_connected"] is False
    assert renewed.json()["external_call_performed"] is False

    after = owner.get("/api/billing/subscriptions").json()["subscriptions"][0]
    assert after["status"] == "active"
    assert after["next_billing_on"] == before["next_billing_on"]
    assert "billing_key" not in after

    # 세션이 없으면 401
    anon = TestClient(app)
    assert anon.post(f"/api/billing/subscriptions/{sub_id}/billing-key").status_code == 401
    assert anon.post(f"/api/billing/subscriptions/{sub_id}/renew").status_code == 401


def test_billing_key_endpoints_still_lock_after_pg_connected(env, monkeypatch):
    owner = _guest()
    sub = owner.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_personal", "idempotency_key": "b13-sub-2"},
    ).json()
    sub_id = sub["subscription_id"]

    _provide_toss_keys(monkeypatch)
    monkeypatch.setattr(get_settings(), "payment_test_mode", False)
    for method, path in (
        ("post", f"/api/billing/subscriptions/{sub_id}/billing-key"),
        ("delete", f"/api/billing/subscriptions/{sub_id}/billing-key"),
        ("post", f"/api/billing/subscriptions/{sub_id}/renew"),
    ):
        r = getattr(owner, method)(path)
        assert r.status_code == 503, r.text
        body = r.json()
        assert body["error"] == "billing_key_contract_required"
        assert body["payment_connected"] is True
        assert body["billing_key_available"] is False
        assert body["external_call_performed"] is False

    after = owner.get("/api/billing/subscriptions").json()["subscriptions"][0]
    assert after["status"] == "active" and after["next_billing_on"] == sub["next_billing_on"]


def test_billing_key_adapter_methods_all_raise_locked_error(env):
    adapter = bk.build_billing_key_adapter(get_settings())
    assert adapter.readiness["billing_key_available"] is False
    for call in (
        lambda: adapter.issue(customer_key="c1", subscription_id="sub-1"),
        lambda: adapter.charge(billing_key_id="bk-1", order=None),
        lambda: adapter.revoke(billing_key_id="bk-1"),
        lambda: adapter.renew(subscription_id="sub-1", billing_key_id="bk-1"),
    ):
        with pytest.raises(bk.BillingKeyError) as exc:
            call()
        assert exc.value.status == 503
        assert exc.value.extra["payment_connected"] is False
        assert exc.value.extra["external_call_performed"] is False


def test_plan_renewals_only_counts_due_active_subscriptions_and_never_charges(env):
    reg = env
    today = date(2026, 12, 23)
    reg.put(
        "subscription",
        "sub-due",
        {
            "subscription_id": "sub-due",
            "owner_principal": "guest:x",
            "plan_id": "subscription_personal",
            "status": "active",
            "monthly_price_krw": 4900,
            "next_billing_on": (today - timedelta(days=1)).isoformat(),
        },
    )
    reg.put(
        "subscription",
        "sub-future",
        {
            "subscription_id": "sub-future",
            "owner_principal": "guest:x",
            "plan_id": "subscription_personal",
            "status": "active",
            "monthly_price_krw": 4900,
            "next_billing_on": (today + timedelta(days=10)).isoformat(),
        },
    )
    reg.put(
        "subscription",
        "sub-cancelled",
        {
            "subscription_id": "sub-cancelled",
            "owner_principal": "guest:x",
            "plan_id": "subscription_personal",
            "status": "cancelled",
            "monthly_price_krw": 4900,
            "next_billing_on": (today - timedelta(days=5)).isoformat(),
        },
    )
    plan = bk.plan_renewals(reg, as_of=today)
    assert plan["as_of"] == "2026-12-23"
    assert plan["due_count"] == 1
    assert plan["due"][0]["subscription_id"] == "sub-due"
    assert plan["due"][0]["charge_allowed"] is False
    assert plan["due"][0]["reason"] == "billing_key_not_available"
    assert plan["charge_allowed"] is False
    assert plan["external_call_performed"] is False


# ================================================================ F08-02 가족 구독 연결 버튼 게이트


def test_family_connect_gate_is_ready_in_test_mode_and_owner_only_for_members(env):
    owner, member = _guest(), _guest()
    fam = _family_with_member(owner, member)
    fid = fam["family_id"]

    owner_view = owner.get(f"/api/family/groups/{fid}/billing")
    assert owner_view.status_code == 200, owner_view.text
    gate = owner_view.json()["connect_gate"]
    assert gate["allowed"] is True
    assert gate["reason_code"] == "ready"
    assert gate["payment_connected"] is False
    assert gate["payment_test_mode"] is True
    assert gate["reason"]
    assert gate["action"] == f"POST /api/family/groups/{fid}/billing"

    member_gate = member.get(f"/api/family/groups/{fid}/billing").json()["connect_gate"]
    assert member_gate["allowed"] is False
    assert member_gate["reason_code"] == "owner_only"

    # 연결하면 게이트가 already_connected 로 바뀐다
    sub = owner.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_family", "idempotency_key": "fam-gate-1"},
    ).json()
    attached = owner.post(
        f"/api/family/groups/{fid}/billing", json={"subscription_id": sub["subscription_id"]}
    )
    assert attached.status_code == 201, attached.text
    after = owner.get(f"/api/family/groups/{fid}/billing").json()["connect_gate"]
    assert after["allowed"] is False
    assert after["reason_code"] == "already_connected"


def test_family_connect_is_locked_when_pg_not_connected_and_not_test_mode(env, monkeypatch):
    owner, member = _guest(), _guest()
    fam = _family_with_member(owner, member)
    fid = fam["family_id"]
    sub = owner.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_family", "idempotency_key": "fam-gate-2"},
    ).json()

    monkeypatch.setattr(get_settings(), "payment_test_mode", False)
    monkeypatch.setattr(get_settings(), "billing_provider", "none")

    locked = owner.post(
        f"/api/family/groups/{fid}/billing", json={"subscription_id": sub["subscription_id"]}
    )
    assert locked.status_code == 503, locked.text
    assert locked.json()["error"] == "payment_provider_not_configured"
    assert locked.json()["payment_connected"] is False

    gate = owner.get(f"/api/family/groups/{fid}/billing").json()["connect_gate"]
    assert gate["allowed"] is False
    assert gate["reason_code"] == "payment_provider_not_configured"
    assert gate["payment_connected"] is False
    assert gate["payment_test_mode"] is False
    assert "PG" in gate["reason"]

    # 연결 기록이 생기지 않았다
    assert owner.get(f"/api/family/groups/{fid}/billing").json()["family_subscription"] is None


def test_family_connect_gate_opens_when_pg_connected(env, monkeypatch):
    owner, member = _guest(), _guest()
    fam = _family_with_member(owner, member)
    fid = fam["family_id"]
    sub = owner.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_family", "idempotency_key": "fam-gate-3"},
    ).json()

    _provide_toss_keys(monkeypatch)
    monkeypatch.setattr(get_settings(), "payment_test_mode", False)

    gate = owner.get(f"/api/family/groups/{fid}/billing").json()["connect_gate"]
    assert gate["allowed"] is True
    assert gate["reason_code"] == "ready"
    assert gate["payment_connected"] is True

    attached = owner.post(
        f"/api/family/groups/{fid}/billing", json={"subscription_id": sub["subscription_id"]}
    )
    assert attached.status_code == 201, attached.text
    assert attached.json()["subscription_id"] == sub["subscription_id"]
