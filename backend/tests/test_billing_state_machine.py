"""구독·단건 결제 상태 머신 — 가설 카탈로그·PAYMENT_TEST_MODE 게이트·멱등·전액/부분 환불·구독."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.billing.service import ALLOWED_TRANSITIONS, PLANS_BY_ID
from app.billing.store import BillingRegistry
from app.config import get_settings
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry
from app.v15.common import KST, now_kst

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def bill_env(monkeypatch):
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=50, seed_fixtures=False)
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "billing_registry", None),
        getattr(app.state, "oauth_provider", None),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    app.state.billing_registry = BillingRegistry()
    app.state.oauth_provider = StubOAuthProvider()
    monkeypatch.setattr(get_settings(), "payment_test_mode", False)
    try:
        yield reg
    finally:
        (
            app.state.sessions,
            app.state.session_limiter,
            app.state.billing_registry,
            app.state.oauth_provider,
        ) = old


def _user(subject: str) -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return c


def _test_mode(on: bool) -> None:
    get_settings().payment_test_mode = on


def _create_payment(c: TestClient, plan_id: str = "report_single", key: str = "idem-1", **kw):
    return c.post("/api/billing/payments", json={"plan_id": plan_id, "idempotency_key": key, **kw})


def _paid_payment(c: TestClient, plan_id: str = "report_single", key: str = "idem-paid") -> dict:
    created = _create_payment(c, plan_id, key)
    assert created.status_code == 201, created.text
    pid = created.json()["payment_id"]
    approved = c.post(f"/api/billing/payments/{pid}/approve")
    assert approved.status_code == 200, approved.text
    return approved.json()


def test_plan_catalog_marks_every_tier_as_hypothesis(bill_env):
    anon = TestClient(app)
    r = anon.get("/api/billing/plans")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hypothesis"] is True and body["tier_status"] == "hypothesis"
    assert body["prices_are_hypothesis"] is True
    assert body["currency"] == "KRW" and body["catalog_version"].endswith(".hypothesis")
    assert body["real_pg_connected"] is False and body["payment_test_mode"] is False
    gate = body["payment_gate"]
    assert gate["payment_configured"] is False and gate["real_pg_connected"] is False
    assert gate["default_without_test_mode"] == {
        "status": 501,
        "error": "payment_not_configured",
    }
    plans = body["plans"]
    assert body["plan_count"] == len(plans) == 6
    # 모든 플랜에 hypothesis: true 가 명시된다
    assert all(p["hypothesis"] is True for p in plans)
    by_id = {p["plan_id"]: p for p in plans}
    assert {k: p["price_krw"] for k, p in by_id.items()} == {
        "report_single": 2900,
        "seller_verified_link": 3900,
        "transfer_package": 4900,
        "work_package": 9900,
        "subscription_personal": 4900,
        "subscription_family": 8900,
    }
    assert by_id["subscription_family"]["max_members"] == 5
    assert by_id["subscription_family"]["max_members_hypothesis"] is True
    assert by_id["report_single"]["kind"] == "one_time"
    assert by_id["subscription_personal"]["kind"] == "subscription"
    assert body["refund_policy_hypothesis"]["hypothesis"] is True

    # 테스트 모드를 켜도 실제 PG 연결은 아니다
    _test_mode(True)
    body2 = anon.get("/api/billing/plans").json()
    assert body2["payment_test_mode"] is True
    assert body2["payment_gate"]["payment_configured"] is True
    assert body2["real_pg_connected"] is False


def test_default_off_returns_501_payment_not_configured_and_creates_nothing(bill_env):
    c = _user("buyer-default")
    _test_mode(False)
    r = _create_payment(c)
    assert r.status_code == 501
    body = r.json()
    assert body["error"] == "payment_not_configured"
    assert body["real_pg_connected"] is False and body["payment_test_mode"] is False
    assert "PAYMENT_TEST_MODE" in body["detail"]
    # 상태를 바꾸는 모든 결제·구독 요청이 501 (레코드·기록 0)
    for path in (
        "/api/billing/payments/pay-anything/approve",
        "/api/billing/payments/pay-anything/fail",
        "/api/billing/payments/pay-anything/cancel",
        "/api/billing/payments/pay-anything/refund",
    ):
        assert c.post(path, json={}).status_code == 501, path
        assert c.post(path, json={}).json()["error"] == "payment_not_configured"
    sub = c.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_personal", "idempotency_key": "s-1"},
    )
    assert sub.status_code == 501 and sub.json()["error"] == "payment_not_configured"
    listing = c.get("/api/billing/payments").json()
    assert listing["count"] == 0 and listing["payments"] == []
    assert listing["payment_test_mode"] is False and listing["real_pg_connected"] is False
    assert c.get("/api/billing/subscriptions").json()["count"] == 0

    # 세션 없이 결제 시도 → 401 (501보다 먼저 세션 확인)
    anon = TestClient(app)
    assert _create_payment(anon).status_code == 401

    # 테스트 모드를 켜면 같은 요청이 pending 결제를 만든다 (모의 결제 표시)
    _test_mode(True)
    ok = _create_payment(c)
    assert ok.status_code == 201, ok.text
    out = ok.json()
    assert out["status"] == "pending" and out["test_mode"] is True
    assert out["real_payment"] is False and out["pg_provider"] == "test"
    assert out["pg_tx_id"] is None and out["amount_krw"] == 2900
    assert out["hypothesis"] is True
    assert "owner_principal" not in out and "owner_session_id" not in out
    assert c.get("/api/billing/payments").json()["count"] == 1


def test_idempotency_key_blocks_duplicate_payment_attempts(bill_env):
    _test_mode(True)
    buyer = _user("buyer-idem")
    other = _user("buyer-idem-other")

    first = _create_payment(buyer, "report_single", "idem-dup", amount_krw=2900)
    assert first.status_code == 201, first.text
    pid = first.json()["payment_id"]
    assert first.json()["idempotent_replay"] is False

    # 같은 멱등키·같은 요청 → 새 결제 없이 처음 결제를 그대로 돌려준다
    again = _create_payment(buyer, "report_single", "idem-dup", amount_krw=2900)
    assert again.status_code == 200, again.text
    assert again.json()["payment_id"] == pid and again.json()["idempotent_replay"] is True
    listing = buyer.get("/api/billing/payments").json()
    assert listing["count"] == 1 and [p["payment_id"] for p in listing["payments"]] == [pid]

    # 같은 멱등키로 다른 플랜 → 409 conflict, 새 결제 0
    conflict = _create_payment(buyer, "transfer_package", "idem-dup")
    assert conflict.status_code == 409 and conflict.json()["error"] == "idempotency_conflict"
    assert buyer.get("/api/billing/payments").json()["count"] == 1

    # 금액이 플랜 가격과 다르면 422 (결제 시도 자체가 없다)
    wrong_amount = _create_payment(buyer, "report_single", "idem-amount", amount_krw=1900)
    assert wrong_amount.status_code == 422 and wrong_amount.json()["error"] == "amount_mismatch"
    assert wrong_amount.json()["expected_amount_krw"] == 2900
    assert buyer.get("/api/billing/payments").json()["count"] == 1

    # 알 수 없는 플랜 → 422, 멱등키 없음 → 422
    unknown = _create_payment(buyer, "no_such_plan", "idem-x")
    assert unknown.status_code == 422 and unknown.json()["error"] == "unknown_plan"
    assert "report_single" in unknown.json()["available_plans"]
    missing_key = buyer.post("/api/billing/payments", json={"plan_id": "report_single"})
    assert missing_key.status_code == 422

    # 멱등키는 소유자별로 분리된다: 다른 사용자는 같은 키로 자기 결제를 만든다
    other_first = _create_payment(other, "report_single", "idem-dup")
    assert other_first.status_code == 201
    assert other_first.json()["payment_id"] != pid
    assert other.get("/api/billing/payments").json()["count"] == 1
    assert buyer.get("/api/billing/payments").json()["count"] == 1


def test_approve_is_idempotent_and_invalid_transitions_are_409(bill_env):
    _test_mode(True)
    buyer = _user("buyer-approve")
    stranger = _user("buyer-stranger")

    created = _create_payment(buyer, "report_single", "idem-ap").json()
    pid = created["payment_id"]
    assert created["status"] == "pending"
    assert created["status_history"] == [
        {
            "from": None,
            "to": "pending",
            "at": created["created_at"],
            "reason": "created",
        }
    ]

    # 승인 금액이 다르면 422, 상태 불변
    mismatch = buyer.post(f"/api/billing/payments/{pid}/approve", json={"amount_krw": 100})
    assert mismatch.status_code == 422 and mismatch.json()["error"] == "amount_mismatch"
    assert buyer.get(f"/api/billing/payments/{pid}").json()["status"] == "pending"

    approved = buyer.post(f"/api/billing/payments/{pid}/approve", json={"amount_krw": 2900})
    assert approved.status_code == 200, approved.text
    paid = approved.json()
    assert paid["status"] == "paid" and paid["changed"] is True
    assert paid["idempotent_replay"] is False
    assert paid["paid_at"] is not None and paid["pg_tx_id"] == f"test-tx-{pid}"
    assert paid["real_payment"] is False and paid["test_mode"] is True
    assert paid["refundable_krw"] == 2900 and paid["refunded_krw"] == 0
    assert [(h["from"], h["to"]) for h in paid["status_history"]] == [
        (None, "pending"),
        ("pending", "paid"),
    ]

    # 승인을 다시 눌러도 다시 청구하지 않는다 (같은 결과, 이력 증가 0)
    again = buyer.post(f"/api/billing/payments/{pid}/approve")
    assert again.status_code == 200
    assert again.json()["idempotent_replay"] is True and again.json()["changed"] is False
    assert again.json()["paid_at"] == paid["paid_at"]
    assert len(again.json()["status_history"]) == 2
    assert len(again.json()["refunds"]) == 0
    # 이미 승인된 결제를 실패 처리·재승인해도 상태가 흔들리지 않는다
    assert buyer.post(f"/api/billing/payments/{pid}/fail", json={}).status_code == 409

    listing = buyer.get("/api/billing/payments").json()
    assert listing["total_paid_krw"] == 2900 and listing["net_paid_krw"] == 2900

    # 타인 결제는 403, 없는 결제는 404
    assert stranger.get(f"/api/billing/payments/{pid}").status_code == 403
    assert stranger.post(f"/api/billing/payments/{pid}/approve").status_code == 403
    assert stranger.get(f"/api/billing/payments/{pid}/receipt").status_code == 403
    assert buyer.get("/api/billing/payments/pay-nope").status_code == 404
    assert buyer.post("/api/billing/payments/pay-nope/approve").status_code == 404

    # 결제 영수증(JSON)
    receipt = buyer.get(f"/api/billing/payments/{pid}/receipt")
    assert receipt.status_code == 200, receipt.text
    rec = receipt.json()
    assert rec["document_no"] == f"PAY-{pid}" and rec["kind"] == "payment_receipt"
    assert rec["amount_krw"] == 2900 and rec["status"] == "paid"
    assert rec["test_mode"] is True and rec["real_payment"] is False
    assert rec["hypothesis"] is True and rec["refunds"] == []

    # 잘못된 전이: 실패한 결제는 승인·취소·환불 불가 (409 + 사유 코드)
    failed_pid = _create_payment(buyer, "transfer_package", "idem-fail").json()["payment_id"]
    failed = buyer.post(
        f"/api/billing/payments/{failed_pid}/fail", json={"reason": "card_declined"}
    )
    assert failed.status_code == 200 and failed.json()["status"] == "failed"
    assert failed.json()["failure_reason"] == "card_declined"
    assert (
        buyer.post(f"/api/billing/payments/{failed_pid}/fail", json={}).json()["idempotent_replay"]
        is True
    )
    for action in ("approve", "cancel", "refund"):
        bad = buyer.post(f"/api/billing/payments/{failed_pid}/{action}", json={})
        assert bad.status_code == 409, action
        assert bad.json()["error"] == "invalid_transition"
        assert bad.json()["from"] == "failed"
    # 전이 규칙 표와 일치하는지 불변식 확인
    assert ALLOWED_TRANSITIONS["failed"] == frozenset()
    assert ALLOWED_TRANSITIONS["refunded"] == frozenset()
    assert PLANS_BY_ID["transfer_package"]["price_krw"] == 4900


def test_full_and_partial_refund_transitions_and_no_double_refund(bill_env):
    _test_mode(True)
    buyer = _user("buyer-refund")
    paid = _paid_payment(buyer, "transfer_package", "idem-rf")
    pid = paid["payment_id"]
    assert paid["amount_krw"] == 4900

    # 부분 환불 1,000원 (멱등키)
    p1 = buyer.post(
        f"/api/billing/payments/{pid}/refund",
        json={"amount_krw": 1000, "reason": "partial_goodwill", "idempotency_key": "rf-1"},
    )
    assert p1.status_code == 200, p1.text
    b1 = p1.json()
    assert b1["status"] == "partially_refunded"
    assert b1["refunded_krw"] == 1000 and b1["refundable_krw"] == 3900
    assert b1["last_refund"]["type"] == "partial" and b1["last_refund"]["amount_krw"] == 1000
    assert b1["last_refund"]["test_mode"] is True and b1["last_refund"]["real_refund"] is False

    # 같은 환불 멱등키+같은 금액 재전송 → 중복 환불 0
    replay = buyer.post(
        f"/api/billing/payments/{pid}/refund",
        json={"amount_krw": 1000, "idempotency_key": "rf-1"},
    )
    assert replay.status_code == 200 and replay.json()["idempotent_replay"] is True
    assert replay.json()["refunded_krw"] == 1000 and len(replay.json()["refunds"]) == 1

    # 같은 멱등키+다른 금액 → 409 conflict
    conflict = buyer.post(
        f"/api/billing/payments/{pid}/refund",
        json={"amount_krw": 500, "idempotency_key": "rf-1"},
    )
    assert conflict.status_code == 409 and conflict.json()["error"] == "idempotency_conflict"
    assert buyer.get(f"/api/billing/payments/{pid}").json()["refunded_krw"] == 1000

    # 두 번째 부분 환불 500원 (키 없음)
    p2 = buyer.post(f"/api/billing/payments/{pid}/refund", json={"amount_krw": 500})
    assert p2.status_code == 200
    assert p2.json()["status"] == "partially_refunded"
    assert p2.json()["refunded_krw"] == 1500 and p2.json()["refundable_krw"] == 3400
    assert [r["type"] for r in p2.json()["refunds"]] == ["partial", "partial"]

    # 남은 환불 가능액 초과·0원 → 422 invalidation_refund_amount, 음수 → 422 검증 오류, 상태 불변
    for amount in (3401, 0):
        bad = buyer.post(f"/api/billing/payments/{pid}/refund", json={"amount_krw": amount})
        assert bad.status_code == 422, amount
        assert bad.json()["error"] == "invalid_refund_amount"
        if amount == 3401:
            assert bad.json()["refundable_krw"] == 3400
    assert (
        buyer.post(f"/api/billing/payments/{pid}/refund", json={"amount_krw": -100}).status_code
        == 422
    )
    still = buyer.get(f"/api/billing/payments/{pid}").json()
    assert still["refunded_krw"] == 1500 and still["status"] == "partially_refunded"

    # 남은 금액 전액 환불 (금액 생략 = 남은 전액)
    last = buyer.post(f"/api/billing/payments/{pid}/refund", json={"reason": "done"})
    assert last.status_code == 200, last.text
    b3 = last.json()
    assert b3["status"] == "refunded" and b3["refunded_krw"] == 4900
    assert b3["refundable_krw"] == 0 and b3["refunded_at"] is not None
    assert b3["last_refund"]["type"] == "full" and b3["last_refund"]["amount_krw"] == 3400
    assert [(h["from"], h["to"]) for h in b3["status_history"]] == [
        (None, "pending"),
        ("pending", "paid"),
        ("paid", "partially_refunded"),
        ("partially_refunded", "partially_refunded"),
        ("partially_refunded", "refunded"),
    ]

    # 환불 완료 뒤 다시 환불·취소 시도 → 중복 환불 0 (409 / 멱등)
    again = buyer.post(f"/api/billing/payments/{pid}/refund", json={"amount_krw": 1})
    assert again.status_code == 409 and again.json()["error"] == "invalid_transition"
    assert len(buyer.get(f"/api/billing/payments/{pid}").json()["refunds"]) == 3
    cancel_after = buyer.post(f"/api/billing/payments/{pid}/cancel")
    assert cancel_after.status_code == 200 and cancel_after.json()["idempotent_replay"] is True
    assert cancel_after.json()["status"] == "refunded"
    assert len(cancel_after.json()["refunds"]) == 3

    listing = buyer.get("/api/billing/payments").json()
    assert listing["total_paid_krw"] == 4900
    assert listing["total_refunded_krw"] == 4900 and listing["net_paid_krw"] == 0

    receipt = buyer.get(f"/api/billing/payments/{pid}/receipt").json()
    assert receipt["status"] == "refunded" and receipt["refunded_krw"] == 4900
    assert receipt["refundable_krw"] == 0
    assert [r["amount_krw"] for r in receipt["refunds"]] == [1000, 500, 3400]
    assert [r["type"] for r in receipt["refunds"]] == ["partial", "partial", "full"]


def test_cancel_pending_and_paid_full_refund_and_fail(bill_env):
    _test_mode(True)
    buyer = _user("buyer-cancel")

    # 1) pending → cancelled (청구 전, 환불 없음)
    p_pending = _create_payment(buyer, "report_single", "idem-c1").json()
    c1 = buyer.post(f"/api/billing/payments/{p_pending['payment_id']}/cancel")
    assert c1.status_code == 200, c1.text
    assert c1.json()["status"] == "cancelled" and c1.json()["cancelled_at"] is not None
    assert c1.json()["refunded_krw"] == 0 and c1.json()["full_refund"] is False
    assert c1.json()["refunds"] == []
    c1_again = buyer.post(f"/api/billing/payments/{p_pending['payment_id']}/cancel")
    assert c1_again.status_code == 200 and c1_again.json()["idempotent_replay"] is True
    assert buyer.post(f"/api/billing/payments/{p_pending['payment_id']}/approve").status_code == 409

    # 2) pending → failed
    p_fail = _create_payment(buyer, "work_package", "idem-c2").json()
    f1 = buyer.post(f"/api/billing/payments/{p_fail['payment_id']}/fail", json={})
    assert f1.status_code == 200 and f1.json()["status"] == "failed"
    assert f1.json()["failure_reason"] == "card_declined"
    assert buyer.post(f"/api/billing/payments/{p_fail['payment_id']}/cancel").status_code == 409

    # 3) paid → cancel = 전액 환불 (결제 취소 → 전액 환불)
    paid = _paid_payment(buyer, "transfer_package", "idem-c3")
    pid = paid["payment_id"]
    c3 = buyer.post(f"/api/billing/payments/{pid}/cancel", json={"reason": "changed_mind"})
    assert c3.status_code == 200, c3.text
    b3 = c3.json()
    assert b3["status"] == "refunded" and b3["full_refund"] is True
    assert b3["refunded_krw"] == 4900 and b3["refundable_krw"] == 0
    assert b3["last_refund"]["type"] == "full"
    assert b3["last_refund"]["reason"] == "changed_mind"
    assert len(b3["refunds"]) == 1
    c3_again = buyer.post(f"/api/billing/payments/{pid}/cancel")
    assert c3_again.status_code == 200 and c3_again.json()["idempotent_replay"] is True
    assert len(c3_again.json()["refunds"]) == 1

    # 4) 부분 환불된 결제는 취소 불가(남은 금액은 환불로)
    paid2 = _paid_payment(buyer, "report_single", "idem-c4")
    buyer.post(f"/api/billing/payments/{paid2['payment_id']}/refund", json={"amount_krw": 900})
    c4 = buyer.post(f"/api/billing/payments/{paid2['payment_id']}/cancel")
    assert c4.status_code == 409 and c4.json()["error"] == "invalid_transition"
    assert c4.json()["from"] == "partially_refunded"

    # 테스트 모드를 다시 끄면 결제 상태 변경은 501, 조회는 그대로 가능
    _test_mode(False)
    assert buyer.post(f"/api/billing/payments/{pid}/cancel").status_code == 501
    assert buyer.get(f"/api/billing/payments/{pid}").json()["status"] == "refunded"


def test_subscription_start_idempotent_duplicate_guard_and_cancel_keeps_period(bill_env):
    _test_mode(True)
    buyer = _user("buyer-sub")
    other = _user("buyer-sub-other")

    # 일회성 플랜으로 구독 시작은 422
    bad_plan = buyer.post(
        "/api/billing/subscriptions",
        json={"plan_id": "report_single", "idempotency_key": "sub-bad"},
    )
    assert bad_plan.status_code == 422 and bad_plan.json()["error"] == "not_a_subscription_plan"
    assert "subscription_family" in bad_plan.json()["subscription_plans"]

    # 가족 구독 8,900원(가설) 시작
    started = buyer.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_family", "idempotency_key": "sub-1"},
    )
    assert started.status_code == 201, started.text
    sub = started.json()
    sid = sub["subscription_id"]
    today = now_kst().astimezone(KST).date()
    next_month = today + timedelta(days=32)
    assert sub["status"] == "active" and sub["plan_id"] == "subscription_family"
    assert sub["monthly_price_krw"] == 8900 and sub["hypothesis"] is True
    assert sub["started_on"] == today.isoformat()
    assert sub["next_billing_on"] == sub["current_period_end"]
    assert date.fromisoformat(sub["next_billing_on"]).month in {
        (today.month % 12) + 1,
        next_month.month,
    }
    assert date.fromisoformat(sub["next_billing_on"]) > today
    assert sub["idempotent_replay"] is False
    assert sub["payment"]["status"] == "paid" and sub["payment"]["amount_krw"] == 8900
    assert sub["payment"]["real_payment"] is False and sub["payment"]["test_mode"] is True
    assert sub["payment"]["payment_id"] in sub["payment_ids"]

    # 같은 멱등키 재전송 → 같은 구독, 새 결제 0
    replay = buyer.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_family", "idempotency_key": "sub-1"},
    )
    assert replay.status_code == 200
    assert replay.json()["subscription_id"] == sid
    assert replay.json()["idempotent_replay"] is True
    assert len(replay.json()["payment_ids"]) == 1

    # 같은 플랜을 다른 키로 또 결제 → 중복 구독 결제 차단 409
    dup = buyer.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_family", "idempotency_key": "sub-2"},
    )
    assert dup.status_code == 409 and dup.json()["error"] == "subscription_already_active"
    assert dup.json()["subscription_id"] == sid
    # 다른 플랜(개인 4,900)은 별도로 시작 가능
    personal = buyer.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_personal", "idempotency_key": "sub-3"},
    )
    assert personal.status_code == 201 and personal.json()["monthly_price_krw"] == 4900
    assert buyer.get("/api/billing/payments").json()["count"] == 2
    assert buyer.get("/api/billing/subscriptions").json()["count"] == 2
    assert other.get("/api/billing/subscriptions").json()["count"] == 0

    # 해지: 다음 결제일까지 이용, 이후 갱신 없음
    period_end = sub["next_billing_on"]
    cancelled = buyer.delete(f"/api/billing/subscriptions/{sid}")
    assert cancelled.status_code == 200, cancelled.text
    cb = cancelled.json()
    assert cb["status"] == "cancelled" and cb["cancel_at_period_end"] is True
    assert cb["next_billing_on"] is None
    assert cb["access_until"] == period_end
    assert cb["renewals_after_cancel"] == 0
    assert cb["cancelled_at"] is not None
    # 해지 멱등
    again = buyer.post(f"/api/billing/subscriptions/{sid}/cancel")
    assert again.status_code == 200 and again.json()["idempotent_replay"] is True
    assert again.json()["access_until"] == period_end

    # 타인 구독 해지 403, 없는 구독 404
    assert other.delete(f"/api/billing/subscriptions/{sid}").status_code == 403
    assert buyer.delete("/api/billing/subscriptions/sub-nope").status_code == 404

    # 해지 뒤 같은 플랜을 다시 구독하면 새 구독(이전 혜택은 access_until까지 유지)
    resub = buyer.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_family", "idempotency_key": "sub-4"},
    )
    assert resub.status_code == 201 and resub.json()["subscription_id"] != sid

    # 구독 생성은 테스트 모드에서만: 테스트 모드를 끄면 501
    _test_mode(False)
    off = buyer.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_personal", "idempotency_key": "sub-5"},
    )
    assert off.status_code == 501 and off.json()["error"] == "payment_not_configured"
    # 이미 있는 구독 해지는 테스트 모드와 무관하게 가능
    assert (
        buyer.delete(f"/api/billing/subscriptions/{resub.json()['subscription_id']}").status_code
        == 200
    )
