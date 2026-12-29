"""Track C: 결제·구독 상태머신 Webhook(서명·멱등) + 유료 권한(취소·환불 후 회수, 무료 정보 유지)."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.billing import service as billing_service
from app.billing.service import BillingError
from app.billing.store import BillingRegistry
from app.check.store import CheckRegistry
from app.config import get_settings
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry
from app.v15.common import KST

FIX = Path(__file__).parent / "fixtures"
SECRET = "test-webhook-secret-value"

PII_CONTRACT = """계약서
성명: 홍길동
연락처: 010-1234-5678
결제번호: PAY-20261222-0001
제1조 (위약금) 중도 해지 시 위약금은 계약금액의 30%로 한다.
제2조 (양도) 회원은 양도를 할 수 없다.
제3조 (자동결제) 자동결제는 다음 청구일 7일 전까지 해지할 수 있다.
제4조 (휴회) 휴회는 불가하다.
제5조 (만료) 만료되면 남은 횟수는 소멸한다.
"""


@pytest.fixture
def bill_env(monkeypatch):
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=50, seed_fixtures=False)
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "billing_registry", None),
        getattr(app.state, "check_registry", None),
        getattr(app.state, "guest_check_cache", None),
        getattr(app.state, "oauth_provider", None),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    app.state.billing_registry = BillingRegistry()
    app.state.check_registry = CheckRegistry()
    app.state.guest_check_cache = None
    app.state.oauth_provider = StubOAuthProvider()
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    monkeypatch.setattr(get_settings(), "billing_webhook_secret", SECRET)
    try:
        yield reg
    finally:
        (
            app.state.sessions,
            app.state.session_limiter,
            app.state.billing_registry,
            app.state.check_registry,
            app.state.guest_check_cache,
            app.state.oauth_provider,
        ) = old


def _user(subject: str = "buyer") -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return c


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _post_webhook(
    payload: dict | bytes,
    *,
    secret: str = SECRET,
    signature: str | None = None,
    headers: dict | None = None,
) -> object:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    hdrs = {"content-type": "application/json", **(headers or {})}
    if signature is not None:
        hdrs["x-webhook-signature"] = signature
    elif secret is not None:
        hdrs["x-webhook-signature"] = _sign(secret, raw)
    return TestClient(app).post("/api/billing/webhook", content=raw, headers=hdrs)


def _payment(c: TestClient, plan_id: str = "report_single", key: str = "k-1") -> dict:
    r = c.post("/api/billing/payments", json={"plan_id": plan_id, "idempotency_key": key})
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------- Webhook


def test_webhook_fails_closed_without_secret_and_rejects_bad_signature(bill_env, monkeypatch):
    c = _user("wh-sig")
    pid = _payment(c)["payment_id"]
    event = {"event_id": "evt-1", "type": "payment.approved", "payment_id": pid}

    # 비밀값이 비어 있으면 어떤 이벤트도 처리하지 않는다 (503 fail-closed)
    monkeypatch.setattr(get_settings(), "billing_webhook_secret", "")
    off = _post_webhook(event, secret=SECRET)
    assert off.status_code == 503 and off.json()["error"] == "webhook_not_configured"
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "pending"
    monkeypatch.setattr(get_settings(), "billing_webhook_secret", SECRET)

    # 서명 없음 / 틀린 서명 / 다른 본문으로 위조 → 401, 상태 불변
    no_sig = _post_webhook(event, secret=None)
    assert no_sig.status_code == 401 and no_sig.json()["error"] == "invalid_signature"
    bad_sig = _post_webhook(event, signature="sha256=" + "0" * 64)
    assert bad_sig.status_code == 401
    raw = json.dumps(event).encode()
    good_sig = _sign(SECRET, raw)
    tampered = _post_webhook(json.dumps({**event, "amount_krw": 1}).encode(), signature=good_sig)
    assert tampered.status_code == 401
    # 다른 비밀값으로 서명
    wrong_secret = _post_webhook(event, secret="other-secret")
    assert wrong_secret.status_code == 401
    # 서명 형식(접두사 없음)도 허용 — 같은 HMAC이면 통과
    bare = _sign(SECRET, raw).split("=", 1)[1]
    ok = _post_webhook(event, signature=bare)
    assert ok.status_code == 200, ok.text
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "paid"

    # 본문 오류는 422
    assert _post_webhook(b"not-json").status_code == 422
    assert _post_webhook([1, 2, 3]).status_code == 422
    assert (
        _post_webhook({"type": "payment.approved", "payment_id": pid}).json()["error"]
        == "event_id_required"
    )
    unknown = _post_webhook({"event_id": "evt-u", "type": "nope.kind"})
    assert unknown.status_code == 422 and unknown.json()["error"] == "unknown_event_type"


def test_webhook_approved_is_idempotent_by_event_id_and_never_double_charges(bill_env):
    c = _user("wh-idem")
    pid = _payment(c)["payment_id"]
    event = {"event_id": "evt-approve-1", "type": "payment.approved", "payment_id": pid}

    first = _post_webhook(event)
    assert first.status_code == 200, first.text
    b1 = first.json()
    assert b1["processed"] is True and b1["duplicate"] is False and b1["status"] == "paid"

    paid = c.get(f"/api/billing/payments/{pid}").json()
    assert paid["status"] == "paid"
    history_len = len(paid["status_history"])

    # 같은 event_id 재전송 → duplicate=True, 상태·이력 변화 없음
    again = _post_webhook(event)
    assert again.status_code == 200
    b2 = again.json()
    assert b2["duplicate"] is True and b2["processed"] is False
    assert b2["status"] == "paid" and b2["amount_krw"] == 2900
    after = c.get(f"/api/billing/payments/{pid}").json()
    assert after["status"] == "paid" and len(after["status_history"]) == history_len
    assert after["refunded_krw"] == 0

    # 다른 event_id로 이미 처리된 승인을 또 받아도 중복 청구 없음(idempotent_replay)
    replay = _post_webhook({**event, "event_id": "evt-approve-2"}).json()
    assert replay["processed"] is True and replay["changed"] is False
    assert c.get(f"/api/billing/payments/{pid}").json()["status_history"] == after["status_history"]

    # 금액이 다르면 422 amount_mismatch, 이벤트는 기록되지 않는다 (아직 pending인 결제로 확인)
    pid2 = _payment(c, "report_single", "k-amount")["payment_id"]
    mismatch = _post_webhook(
        {
            "event_id": "evt-bad-amount",
            "type": "payment.approved",
            "payment_id": pid2,
            "amount_krw": 1,
        }
    )
    assert mismatch.status_code == 422 and mismatch.json()["error"] == "amount_mismatch"
    assert app.state.billing_registry.get("webhook", "evt-bad-amount") is None
    assert c.get(f"/api/billing/payments/{pid2}").json()["status"] == "pending"


def test_webhook_refund_cancel_fail_and_out_of_order_events(bill_env):
    c = _user("wh-flow")
    pid = _payment(c, "transfer_package", "k-flow")["payment_id"]

    # failed 이벤트: pending → failed
    failed = _post_webhook(
        {
            "event_id": "evt-f",
            "type": "payment.failed",
            "payment_id": pid,
            "reason": "card_declined",
        }
    ).json()
    assert failed["processed"] is True and failed["status"] == "failed"
    # 실패한 결제에 대한 늦은 승인은 409 → 200 ignored (상태 불변, 이벤트는 기록)
    late = _post_webhook({"event_id": "evt-late", "type": "payment.approved", "payment_id": pid})
    assert late.status_code == 200
    assert late.json()["ignored"] is True and late.json()["processed"] is False
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "failed"
    assert app.state.billing_registry.get("webhook", "evt-late")["ignored"] is True

    # 새 결제: 부분 환불 → 전액 환불 이벤트, 같은 refund 이벤트 재전송은 멱등
    pid2 = _payment(c, "transfer_package", "k-flow-2")["payment_id"]
    _post_webhook({"event_id": "evt-a2", "type": "payment.approved", "payment_id": pid2})
    part = _post_webhook(
        {
            "event_id": "evt-r1",
            "type": "payment.refunded",
            "payment_id": pid2,
            "amount_krw": 1000,
            "reason": "partial_goodwill",
            "idempotency_key": "rf-web-1",
        }
    ).json()
    assert part["processed"] is True and part["status"] == "partially_refunded"
    rest = _post_webhook(
        {"event_id": "evt-r2", "type": "payment.refunded", "payment_id": pid2, "reason": "done"}
    ).json()
    assert rest["status"] == "refunded" and rest["refunded_krw"] == 4900
    refunds = c.get(f"/api/billing/payments/{pid2}").json()["refunds"]
    assert [r["amount_krw"] for r in refunds] == [1000, 3900]
    # 환불 이벤트 재전송(다른 이벤트로 같은 idempotency_key) → 중복 환불 없음(멱등 재생)
    dup = _post_webhook(
        {
            "event_id": "evt-r1-replay",
            "type": "payment.refunded",
            "payment_id": pid2,
            "amount_krw": 1000,
            "idempotency_key": "rf-web-1",
        }
    ).json()
    assert dup["processed"] is True and dup["changed"] is False
    assert len(c.get(f"/api/billing/payments/{pid2}").json()["refunds"]) == 2
    # 이미 refunded에서 다른 키로 추가 환불 시도 → 409 → 200 ignored, 환불 0 추가
    extra = _post_webhook(
        {"event_id": "evt-r3", "type": "payment.refunded", "payment_id": pid2, "amount_krw": 100}
    ).json()
    assert extra["ignored"] is True and extra["processed"] is False
    assert len(c.get(f"/api/billing/payments/{pid2}").json()["refunds"]) == 2

    # cancelled 이벤트: pending → cancelled
    pid3 = _payment(c, "report_single", "k-flow-3")["payment_id"]
    cancelled = _post_webhook(
        {"event_id": "evt-c1", "type": "payment.cancelled", "payment_id": pid3}
    ).json()
    assert cancelled["processed"] is True and cancelled["status"] == "cancelled"
    # 없는 결제 → 404
    missing = _post_webhook(
        {"event_id": "evt-none", "type": "payment.approved", "payment_id": "pay-nope"}
    )
    assert missing.status_code == 404
    # payment_id 없는 이벤트 → 422
    assert _post_webhook({"event_id": "evt-nopid", "type": "payment.approved"}).status_code == 422


def test_webhook_subscription_cancelled_keeps_access_until_period_end(bill_env):
    c = _user("wh-sub")
    started = c.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_family", "idempotency_key": "sub-wh-1"},
    ).json()
    sid = started["subscription_id"]
    access_until = started["access_until"]

    ev = {"event_id": "evt-sub-cancel", "type": "subscription.cancelled", "subscription_id": sid}
    first = _post_webhook(ev).json()
    assert first["processed"] is True and first["status"] == "cancelled"
    assert first["access_until"] == access_until
    sub = c.get("/api/billing/subscriptions").json()["subscriptions"][0]
    assert sub["status"] == "cancelled" and sub["access_until"] == access_until
    assert sub["next_billing_on"] is None

    # 같은 이벤트 재전송 → duplicate, 변화 없음
    dup = _post_webhook(ev).json()
    assert dup["duplicate"] is True and dup["processed"] is False
    # 구독 취소 뒤에는 실제 시간이 지나야 권한이 끝난다(서비스 판정)
    ent_today = billing_service.subscription_entitlement(sub)
    assert ent_today["has_access"] is True
    ended = billing_service.subscription_entitlement(
        sub, at=datetime.fromisoformat(access_until + "T00:00:00+09:00")
    )
    assert ended["has_access"] is True  # access_until 당일까지 이용
    after = billing_service.subscription_entitlement(
        sub, at=datetime.fromisoformat(access_until + "T00:00:00+09:00") + timedelta(days=1)
    )
    assert after["has_access"] is False and after["reason"] == "subscription_period_ended"
    # 없는 구독 → 404, subscription_id 없음 → 422
    assert (
        _post_webhook(
            {"event_id": "evt-sub-none", "type": "subscription.cancelled", "subscription_id": "s-x"}
        ).status_code
        == 404
    )
    assert (
        _post_webhook({"event_id": "evt-sub-noid", "type": "subscription.cancelled"}).status_code
        == 422
    )


# ---------------------------------------------------------------- 유료 권한(entitlement)


def test_entitlement_status_reflects_payment_lifecycle_and_ownership(bill_env):
    reg = app.state.billing_registry
    created, _ = billing_service.create_payment(
        reg, principal="user:a", session_id="s1", plan_id="report_single", idempotency_key="e-1"
    )
    pid = created["payment_id"]
    pending = billing_service.entitlement_status(reg, principal="user:a", payment_id=pid)
    assert pending["has_access"] is False and pending["reason"] == "payment_pending"
    assert pending["entitlements"] == [] and pending["free_safety_info"] is True

    # 타인 결제 → 403
    with pytest.raises(BillingError) as e:
        billing_service.entitlement_status(reg, principal="user:b", payment_id=pid)
    assert e.value.status == 403

    billing_service.approve_payment(reg, pid, principal="user:a")
    paid = billing_service.entitlement_status(reg, principal="user:a", payment_id=pid)
    assert paid["has_access"] is True and paid["reason"] is None
    assert paid["entitlements"] == ["check_report"] and paid["amount_krw"] == 2900

    # 부분 환불은 권한 유지, 전액 환불은 권한 회수(사유 포함)
    billing_service.refund_payment(reg, pid, principal="user:a", amount_krw=900)
    partial = billing_service.entitlement_status(reg, principal="user:a", payment_id=pid)
    assert partial["status"] == "partially_refunded" and partial["has_access"] is True
    billing_service.refund_payment(reg, pid, principal="user:a")
    refunded = billing_service.entitlement_status(reg, principal="user:a", payment_id=pid)
    assert refunded["has_access"] is False and refunded["reason"] == "payment_refunded"
    assert refunded["free_safety_info"] is True

    # 취소(결제 전 pending 취소)는 권한 없음
    p2, _ = billing_service.create_payment(
        reg, principal="user:a", session_id="s1", plan_id="report_single", idempotency_key="e-2"
    )
    billing_service.cancel_payment(reg, p2["payment_id"], principal="user:a")
    cancelled = billing_service.entitlement_status(
        reg, principal="user:a", payment_id=p2["payment_id"]
    )
    assert cancelled["has_access"] is False and cancelled["reason"] == "payment_cancelled"

    # 구독: active는 권한 있음
    sub, _ = billing_service.create_subscription(
        reg,
        principal="user:a",
        session_id="s1",
        plan_id="subscription_personal",
        idempotency_key="e-sub",
    )
    ent = billing_service.subscription_entitlement(
        reg.get("subscription", sub["subscription_id"]),
        at=datetime.now(KST),
    )
    assert ent["has_access"] is True and ent["entitlements"] == ["subscription_personal"]


def test_paid_check_report_linked_to_payment_and_revoked_after_refund_keeps_free_info(bill_env):
    c = _user("report-buyer")
    other = _user("report-other")

    # 로그인한 사용자가 점검 → 계정 저장본
    analyzed = c.post("/api/check/analyze", json={"text": PII_CONTRACT})
    assert analyzed.status_code == 201
    cid = analyzed.json()["check_id"]
    assert analyzed.json()["paid"] is False and analyzed.json()["locked_count"] == 4

    # 2,900원 점검서 결제 시도(pending) → 아직 권한 없음 → unlock 402
    pid = _payment(c, "report_single", "report-1")["payment_id"]
    pending_unlock = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert (
        pending_unlock.status_code == 402 and pending_unlock.json()["error"] == "payment_required"
    )
    assert pending_unlock.json()["reason"] == "payment_pending"

    # 승인(성공) → 유료 해금
    assert c.post(f"/api/billing/payments/{pid}/approve").status_code == 200
    unlocked = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert unlocked.status_code == 200, unlocked.text
    ub = unlocked.json()
    # 잠금은 풀렸지만 내용은 싣지 않는다 — 리포트를 여는 순간부터 열람(환불 불가)이다
    assert ub["paid"] is True and ub["preview"] is True and ub["locked_count"] == 4
    assert ub["payment_id"] == pid and ub["payment"]["payment_id"] == pid
    assert ub["access"]["paid"] is True and ub["access"]["payment_status"] == "paid"
    opened = c.get(f"/api/check/{cid}").json()
    assert opened["preview"] is False and opened["locked_count"] == 0
    assert all(i["locked"] is False for i in opened["items"])
    # 유료 PDF 발급 가능
    pdf = c.get(f"/api/check/{cid}/report.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    # 타인의 결제 id로는 해제할 수 없다(403), 점검서 플랜이 아닌 결제는 422
    other_pid = _payment(c, "report_single", "report-other")["payment_id"]
    stranger = other.post(f"/api/check/{cid}/unlock", json={"payment_id": other_pid})
    assert stranger.status_code == 404  # 다른 계정은 점검 자체에 접근 불가
    wrong_plan = _payment(c, "work_package", "report-plan")["payment_id"]
    c.post(f"/api/billing/payments/{wrong_plan}/approve")
    bad_plan = c.post(f"/api/check/{cid}/unlock", json={"payment_id": wrong_plan})
    assert bad_plan.status_code == 422 and bad_plan.json()["error"] == "plan_not_eligible"
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": "pay-nope"}).status_code == 404

    # 환불 → 권한 회수: 미리보기로 돌아가되 무료 안전 정보는 그대로 유지
    refunded = c.post(f"/api/billing/payments/{pid}/refund", json={"reason": "consumer_withdrawal"})
    assert refunded.status_code == 200 and refunded.json()["status"] == "refunded"
    after = c.get(f"/api/check/{cid}").json()
    assert after["paid"] is False and after["preview"] is True and after["locked_count"] == 4
    assert after["access"]["revoked"] is True
    assert after["access"]["reason"] == "payment_refunded"
    assert after["access"]["payment_status"] == "refunded"
    assert after["access"]["free_safety_info"] is True
    # 무료 안전 정보 유지: 요약·면책·공개 1항목·잠긴 4항목 블러
    assert after["summary"]["overall"] == "red" and after["summary"]["red_count"] >= 1
    assert after["disclaimer"]
    opened = [i for i in after["items"] if not i["locked"]]
    locked = [i for i in after["items"] if i["locked"]]
    assert len(opened) == 1 and len(locked) == 4
    assert all(
        i["summary"] is None and i["details"] is None and i["evidence"] == [] for i in locked
    )
    # 권한 회수 뒤 PDF 재발급은 402
    assert c.get(f"/api/check/{cid}/report.pdf").status_code == 402
    assert c.get(f"/api/check/{cid}/pdf").status_code == 402
    # lock 해제 응답도 이제 preview다
    again_view = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert again_view.status_code == 402


def test_paid_check_report_revoked_after_cancel_full_refund(bill_env):
    c = _user("report-cancel")
    cid = c.post("/api/check/analyze", json={"text": PII_CONTRACT}).json()["check_id"]
    pid = _payment(c, "report_single", "cancel-1")["payment_id"]
    c.post(f"/api/billing/payments/{pid}/approve")
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid}).status_code == 200
    # 결제 후 취소 → 전액 환불 → 권한 회수
    cancelled = c.post(f"/api/billing/payments/{pid}/cancel", json={"reason": "changed_mind"})
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "refunded"
    view = c.get(f"/api/check/{cid}").json()
    assert view["paid"] is False and view["access"]["revoked"] is True
    assert view["access"]["reason"] == "payment_refunded"
    assert view["locked_count"] == 4 and view["summary"]["overall"] == "red"
