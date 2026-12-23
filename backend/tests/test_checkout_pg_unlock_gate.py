"""체크아웃 ↔ PG 연결 · 실결제 잠금 해제 게이트 · 청약철회 동의 기록.

실제 PG 서버 호출은 0건이다. 모든 HTTP는 ``httpx.MockTransport``로 가로채고,
기본은 ``PAYMENT_TEST_MODE=false``(운영)다.

- 청약철회 제한 고지 동의: 문구 버전·시각만 최소 메타로 저장, 미동의·모르는 버전은 422
- 실결제 게이트: ``/api/check/{id}/unlock``은 PG 승인·조회로 확인된 실결제
  (real_payment=True · 금액 일치 · 환불 없음)만 잠금을 해제한다
- 미승인(pending)·모의 결제·금액 불일치·부분/전액 환불은 402로 차단하고 열람은 미리보기 유지
- ``unlock.payment_connected``는 실제 PG 설정(키 채움) 상태를 그대로 반영한다
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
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

FIX = Path(__file__).parent / "fixtures"

TOSS_SECRET = "test_sk_checkout_unit_secret"
TOSS_CLIENT = "test_ck_checkout_unit_client"
CONSENT_VERSION = "2026-12-23.v1"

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

CONSENT = {
    "agreed": True,
    "wording_version": CONSENT_VERSION,
    "agreed_at": "2026-12-23T12:00:00+09:00",
}

_MISSING = object()


@pytest.fixture
def checkout_env(monkeypatch):
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=50, seed_fixtures=False)
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "billing_registry", None),
        getattr(app.state, "check_registry", None),
        getattr(app.state, "guest_check_cache", None),
        getattr(app.state, "oauth_provider", None),
        getattr(app.state, "billing_http_client", _MISSING),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    billing_reg = BillingRegistry()
    app.state.billing_registry = billing_reg
    app.state.check_registry = CheckRegistry()
    app.state.guest_check_cache = None
    app.state.oauth_provider = StubOAuthProvider()
    if hasattr(app.state, "billing_http_client"):
        delattr(app.state, "billing_http_client")
    settings = get_settings()
    for name, value in (
        ("payment_test_mode", False),
        ("billing_provider", "none"),
        ("toss_payments_secret_key", ""),
        ("toss_payments_client_key", ""),
        ("portone_api_secret", ""),
        ("portone_store_id", ""),
        ("portone_channel_key", ""),
        ("billing_success_url", ""),
        ("billing_fail_url", ""),
        ("billing_webhook_secret", ""),
    ):
        monkeypatch.setattr(settings, name, value)
    try:
        yield billing_reg
    finally:
        (
            app.state.sessions,
            app.state.session_limiter,
            app.state.billing_registry,
            app.state.check_registry,
            app.state.guest_check_cache,
            app.state.oauth_provider,
            old_client,
        ) = old
        if old_client is _MISSING:
            if hasattr(app.state, "billing_http_client"):
                delattr(app.state, "billing_http_client")
        else:
            app.state.billing_http_client = old_client


def _use_toss(monkeypatch, handler=None):
    settings = get_settings()
    monkeypatch.setattr(settings, "billing_provider", "toss")
    monkeypatch.setattr(settings, "toss_payments_secret_key", TOSS_SECRET)
    monkeypatch.setattr(settings, "toss_payments_client_key", TOSS_CLIENT)
    if handler is not None:
        app.state.billing_http_client = httpx.Client(transport=httpx.MockTransport(handler))


def _guest() -> TestClient:
    """비회원 /check 흐름처럼 게스트 세션(kch_session)을 가진 클라이언트."""
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _user(subject: str = "checkout-user") -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return c


def _analyze(c: TestClient) -> dict:
    r = c.post("/api/check/analyze", json={"text": PII_CONTRACT})
    assert r.status_code == 201, r.text
    return r.json()


def _create_payment(c: TestClient, key: str, *, consent: dict | None = CONSENT):
    body: dict = {"plan_id": "report_single", "idempotency_key": key}
    if consent is not None:
        body["withdrawal_consent"] = consent
    return c.post("/api/billing/payments", json=body)


def _toss_handler(*, amount: int = 2900):
    """토스 confirm/cancel Mock. 실제 PG 호출은 없다."""
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else {}
        if request.method == "POST" and request.url.path == "/v1/payments/confirm":
            seen["orderId"] = body["orderId"]
            return httpx.Response(
                200,
                json={
                    "paymentKey": body["paymentKey"],
                    "orderId": body["orderId"],
                    "status": "DONE",
                    "totalAmount": amount,
                    "currency": "KRW",
                },
            )
        if request.method == "POST" and request.url.path.endswith("/cancel"):
            cancel_amount = body.get("cancelAmount")
            partial = cancel_amount is not None and cancel_amount < amount
            return httpx.Response(
                200,
                json={
                    "paymentKey": "pk_checkout_1",
                    "orderId": seen["orderId"],
                    "status": "PARTIAL_CANCELED" if partial else "CANCELED",
                    "totalAmount": amount,
                    "currency": "KRW",
                    "cancels": [
                        {
                            "cancelAmount": cancel_amount if cancel_amount is not None else amount,
                            "transactionKey": "tx-cancel-1",
                            "cancelReason": body.get("cancelReason"),
                        }
                    ],
                },
            )
        if request.method == "GET" and request.url.path.startswith("/v1/payments/"):
            return httpx.Response(
                200,
                json={
                    "paymentKey": "pk_checkout_1",
                    "orderId": request.url.path.rsplit("/", 1)[-1],
                    "status": "DONE",
                    "totalAmount": amount,
                    "currency": "KRW",
                },
            )
        raise AssertionError(f"unexpected call: {request.method} {request.url}")

    return handler


def _pay_real(c: TestClient, key: str = "real-1") -> tuple[str, dict]:
    """대기 결제 생성 → checkout → confirm(모의 토스)까지 마친 실결제 레코드."""
    created = _create_payment(c, key)
    assert created.status_code == 201, created.text
    pid = created.json()["payment_id"]
    checkout = c.post(
        f"/api/billing/payments/{pid}/checkout",
        json={
            "success_url": "https://ttedon.example/check/payment/success",
            "fail_url": "https://ttedon.example/check/payment/fail",
        },
    )
    assert checkout.status_code == 200, checkout.text
    confirmed = c.post(
        f"/api/billing/payments/{pid}/confirm",
        json={"payment_key": "pk_checkout_1", "amount_krw": 2900},
    )
    assert confirmed.status_code == 200, confirmed.text
    return pid, confirmed.json()


# ---------------------------------------------------------------- 청약철회 동의


def test_withdrawal_consent_requires_agreement_and_known_version():
    wording_hash = hashlib.sha256(billing_service.WITHDRAWAL_CONSENT_WORDING.encode("utf-8"))
    ok = billing_service.build_withdrawal_consent(
        agreed=True, wording_version=CONSENT_VERSION, client_agreed_at=CONSENT["agreed_at"]
    )
    assert ok["agreed"] is True
    assert ok["wording_version"] == CONSENT_VERSION
    assert ok["withdrawn_consent_at"].endswith("+09:00")  # 서버 시계(KST)
    assert ok["wording_sha256"] == wording_hash.hexdigest()
    assert ok["law_ref"] == "전자상거래 등에서의 소비자보호에 관한 법률 제17조 제2항 제5호"
    assert ok["client_agreed_at"] == CONSENT["agreed_at"]

    with pytest.raises(BillingError) as e:
        billing_service.build_withdrawal_consent(agreed=False)
    assert e.value.status == 422 and e.value.code == "withdrawal_consent_required"

    with pytest.raises(BillingError) as e:
        billing_service.build_withdrawal_consent(agreed=True, wording_version="1999-01-01.old")
    assert e.value.status == 422 and e.value.code == "invalid_consent_version"
    assert e.value.extra["allowed_versions"] == [CONSENT_VERSION]

    with pytest.raises(BillingError) as e:
        billing_service.build_withdrawal_consent(agreed=True, client_agreed_at="x" * 41)
    assert e.value.code == "invalid_consent_time"


def test_payment_create_stores_withdrawal_consent_meta_and_rejects_unagreed(
    checkout_env, monkeypatch
):
    """테스트 모드에서도 동의 메타 저장·미동의 차단은 똑같이 동작한다."""
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    c = _user("consent-user")

    # 동의 없이(필드 생략) 만든 결제는 기존 호환용으로 허용되지만 동의 기록은 비어 있다
    plain = _create_payment(c, "consent-none", consent=None)
    assert plain.status_code == 201, plain.text
    assert plain.json()["withdrawn_consent_at"] is None
    assert plain.json()["withdrawal_consent"] is None

    # 동의 체크박스가 꺼진 요청은 422이고 결제 레코드를 만들지 않는다
    before = c.get("/api/billing/payments").json()["count"]
    unagreed = _create_payment(c, "consent-no", consent={**CONSENT, "agreed": False})
    assert unagreed.status_code == 422
    assert unagreed.json()["error"] == "withdrawal_consent_required"
    bad_version = _create_payment(c, "consent-old", consent={**CONSENT, "wording_version": "old"})
    assert bad_version.status_code == 422
    assert bad_version.json()["error"] == "invalid_consent_version"
    assert c.get("/api/billing/payments").json()["count"] == before

    # 동의한 요청 → 서버 시각·문구 버전·해시가 결제 레코드에 남는다
    agreed = _create_payment(c, "consent-yes")
    assert agreed.status_code == 201, agreed.text
    body = agreed.json()
    pid = body["payment_id"]
    assert body["withdrawal_consent_version"] == CONSENT_VERSION
    assert body["withdrawn_consent_at"].endswith("+09:00")
    assert body["withdrawn_consent_at"] != CONSENT["agreed_at"]  # 서버 시각이 기준
    meta = body["withdrawal_consent"]
    assert meta["agreed"] is True
    assert meta["wording_version"] == CONSENT_VERSION
    assert meta["client_agreed_at"] == CONSENT["agreed_at"]
    assert (
        meta["wording_sha256"]
        == hashlib.sha256(billing_service.WITHDRAWAL_CONSENT_WORDING.encode("utf-8")).hexdigest()
    )

    stored = checkout_env.get("payment", pid)
    assert stored["withdrawal_consent"]["withdrawn_consent_at"] == body["withdrawn_consent_at"]
    fetched = c.get(f"/api/billing/payments/{pid}").json()
    assert fetched["withdrawn_consent_at"] == body["withdrawn_consent_at"]
    assert fetched["withdrawal_consent"]["agreed"] is True


# ---------------------------------------------------------------- 실결제 게이트


def test_real_payment_unlock_allowed_only_after_provider_confirm(checkout_env, monkeypatch):
    _use_toss(monkeypatch, _toss_handler())
    c = _guest()
    cid = _analyze(c)["check_id"]

    created = _create_payment(c, "real-gate-1")
    assert created.status_code == 201, created.text
    payment = created.json()
    pid = payment["payment_id"]
    assert payment["status"] == "pending" and payment["test_mode"] is False
    assert payment["pg_provider"] == "toss" and payment["real_payment"] is False
    assert payment["withdrawn_consent_at"].endswith("+09:00")

    # 승인 전(pending) → 잠금 유지
    pending_unlock = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert pending_unlock.status_code == 402
    assert pending_unlock.json()["error"] == "payment_required"
    assert pending_unlock.json()["reason"] == "payment_pending"
    assert pending_unlock.json()["real_payment"] is False
    view = c.get(f"/api/check/{cid}").json()
    assert view["paid"] is False and view["locked_count"] == 4

    # 결제창 파라미터: 저장된 주문 금액만, 시크릿 키는 내보내지 않는다
    checkout = c.post(
        f"/api/billing/payments/{pid}/checkout",
        json={
            "success_url": "https://ttedon.example/check/payment/success",
            "fail_url": "https://ttedon.example/check/payment/fail",
        },
    )
    assert checkout.status_code == 200, checkout.text
    co = checkout.json()
    assert co["provider"] == "toss" and co["order_id"] == pid and co["amount_krw"] == 2900
    assert co["client_fields"]["clientKey"] == TOSS_CLIENT
    assert co["client_fields"]["amount"] == {"currency": "KRW", "value": 2900}
    assert TOSS_SECRET not in json.dumps(co)
    assert co["client_fields"]["successUrl"] == "https://ttedon.example/check/payment/success"

    # 금액을 바꾼 confirm은 PG 호출 전에 거절 → 여전히 잠김
    bad = c.post(
        f"/api/billing/payments/{pid}/confirm", json={"payment_key": "pk", "amount_krw": 100}
    )
    assert bad.status_code == 400 and bad.json()["error"] == "amount_mismatch"
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid}).status_code == 402
    assert c.get(f"/api/check/{cid}").json()["paid"] is False

    # PG confirm 성공(모의 토스) → 실결제 레코드
    confirmed = c.post(
        f"/api/billing/payments/{pid}/confirm",
        json={"payment_key": "pk_checkout_1", "amount_krw": 2900},
    )
    assert confirmed.status_code == 200, confirmed.text
    paid = confirmed.json()
    assert paid["status"] == "paid" and paid["real_payment"] is True
    assert paid["pg_provider"] == "toss" and paid["pg_tx_id"] == "pk_checkout_1"

    unlocked = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert unlocked.status_code == 200, unlocked.text
    ub = unlocked.json()
    # 잠금은 풀렸지만 내용은 싣지 않는다 — 리포트를 여는 순간부터 열람(환불 불가)이다
    assert ub["paid"] is True and ub["preview"] is True and ub["locked_count"] == 4
    assert ub["payment_id"] == pid and ub["payment"]["payment_id"] == pid
    assert ub["payment"]["mode"] == "real" and ub["payment"]["provider"] == "toss"
    assert ub["payment"]["real_payment"] is True
    assert ub["payment"]["withdrawn_consent_at"] == payment["withdrawn_consent_at"]
    opened = c.get(f"/api/check/{cid}").json()
    assert opened["preview"] is False and opened["locked_count"] == 0
    assert all(i["locked"] is False for i in opened["items"])
    # 해제된 뒤 조회·PDF도 열린다
    assert c.get(f"/api/check/{cid}").json()["paid"] is True
    pdf = c.get(f"/api/check/{cid}/report.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_unlock_without_payment_id_still_501_and_mock_payment_not_accepted_offline(
    checkout_env, monkeypatch
):
    app.state.oauth_provider = StubOAuthProvider(
        subject="mock-vs-real", email="mock-vs-real@example.local"
    )
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    principal = f"user:{login.json()['user_id']}"
    cid = _analyze(c)["check_id"]

    # payment_id 없이 부르면 기존처럼 501 (테스트 모드 꺼짐)
    plain = c.post(f"/api/check/{cid}/unlock")
    assert plain.status_code == 501 and plain.json()["error"] == "payment_not_configured"

    # 테스트 모드 모의 결제를 paid로 만든 뒤 테스트 모드를 끈다
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    created = _create_payment(c, "mock-1", consent=None)
    assert created.status_code == 201, created.text
    pid = created.json()["payment_id"]
    assert created.json()["test_mode"] is True
    assert c.post(f"/api/billing/payments/{pid}/approve").status_code == 200
    monkeypatch.setattr(get_settings(), "payment_test_mode", False)

    # 운영(테스트 모드 꺼짐)에서는 모의 결제로 잠금을 열지 않는다
    blocked = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert blocked.status_code == 402
    assert blocked.json()["error"] == "payment_required"
    assert blocked.json()["reason"] == "not_real_payment"
    assert blocked.json()["real_payment"] is False
    assert c.get(f"/api/check/{cid}").json()["paid"] is False

    ent = billing_service.entitlement_status(
        checkout_env, principal=principal, payment_id=pid, require_real=True
    )
    assert ent["has_access"] is False and ent["reason"] == "not_real_payment"


def test_real_payment_amount_mismatch_or_missing_tx_is_revoked(checkout_env, monkeypatch):
    _use_toss(monkeypatch, _toss_handler())
    reg = checkout_env
    c = _guest()
    cid = _analyze(c)["check_id"]
    pid, _paid = _pay_real(c, "tamper-1")
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid}).status_code == 200

    # 해제 뒤 결제 금액이 플랜 가격과 다르게 바뀌면 다시 볼 때 권한을 회수한다
    record = reg.get("payment", pid)
    original_amount = record["amount_krw"]
    record["amount_krw"] = 100
    reg.put("payment", pid, record)
    view = c.get(f"/api/check/{cid}").json()
    assert view["paid"] is False and view["preview"] is True and view["locked_count"] == 4
    assert view["access"]["revoked"] is True and view["access"]["reason"] == "amount_mismatch"
    again = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert again.status_code == 402 and again.json()["reason"] == "amount_mismatch"
    assert c.get(f"/api/check/{cid}/report.pdf").status_code == 402

    # 금액을 되돌리고 PG 거래번호가 비면 실결제로 인정하지 않는다
    record["amount_krw"] = original_amount
    record["pg_tx_id"] = None
    reg.put("payment", pid, record)
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid}).json()["reason"] == (
        "not_real_payment"
    )


def test_refunded_real_payment_revokes_access_and_blocks_unlock(checkout_env, monkeypatch):
    _use_toss(monkeypatch, _toss_handler())
    reg = checkout_env
    c = _guest()
    cid = _analyze(c)["check_id"]
    pid, _paid = _pay_real(c, "refund-1")
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid}).status_code == 200

    # 유료 링크를 열면 열람이 되어 환불할 수 없으므로, 열기 전에 환불한다
    token = c.post(f"/api/check/{cid}/share").json()["token"]

    # 부분 환불 → 실결제 게이트는 환불이 한 푼이라도 있으면 열람을 차단한다
    partial = c.post(
        f"/api/billing/payments/{pid}/pg-cancel",
        json={"amount_krw": 1000, "reason": "부분 환불", "idempotency_key": "refund-part"},
    )
    assert partial.status_code == 200, partial.text
    assert partial.json()["status"] == "partially_refunded"
    assert partial.json()["refunded_krw"] == 1000
    view = c.get(f"/api/check/{cid}").json()
    assert view["paid"] is False and view["access"]["revoked"] is True
    assert view["access"]["reason"] == "payment_refunded"
    assert view["locked_count"] == 4 and view["summary"]["overall"] == "red"
    assert c.get(f"/api/r/{token}").json()["locked_count"] == 4  # 공유 링크도 같이 잠긴다
    blocked = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert blocked.status_code == 402 and blocked.json()["reason"] == "payment_refunded"

    # 남은 금액까지 전액 환불 → status refunded, 여전히 차단
    rest = c.post(
        f"/api/billing/payments/{pid}/pg-cancel",
        json={"reason": "나머지 환불", "idempotency_key": "refund-rest"},
    )
    assert rest.status_code == 200, rest.text
    assert rest.json()["status"] == "refunded"
    refunded = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert refunded.status_code == 402 and refunded.json()["reason"] == "payment_refunded"
    assert c.get(f"/api/check/{cid}").json()["paid"] is False
    # 기록은 남아 있고 상태가 refunded로 확인된다
    assert reg.get("payment", pid)["status"] == "refunded"


# ---------------------------------------------------------------- 결제 연결 상태 안내


def test_check_view_payment_connected_reflects_provider_readiness(checkout_env, monkeypatch):
    c = _guest()
    cid = _analyze(c)["check_id"]
    settings = get_settings()

    # PG 미설정(none) → 미연결로 안내하고 결제를 열지 않는다
    view = c.get(f"/api/check/{cid}").json()
    assert view["unlock"]["payment_connected"] is False
    assert view["unlock"]["billing_provider"] == "none"
    assert view["unlock"]["payment_test_mode"] is False
    assert "아직 연결되지 않았어요" in view["unlock"]["note"]
    catalog = c.get("/api/billing/plans").json()
    assert catalog["payment_gate"]["provider_configured"] is False

    # 테스트 모드만 켜져 있어도 실제 PG 체크아웃은 아직 연결 전이다
    monkeypatch.setattr(settings, "payment_test_mode", True)
    view = c.get(f"/api/check/{cid}").json()
    assert view["unlock"]["payment_connected"] is False
    assert view["unlock"]["payment_test_mode"] is True
    monkeypatch.setattr(settings, "payment_test_mode", False)

    # 토스 서버 키만 있고 브라우저 클라이언트 키가 비면 결제창을 열 수 없어 미연결
    monkeypatch.setattr(settings, "billing_provider", "toss")
    monkeypatch.setattr(settings, "toss_payments_secret_key", TOSS_SECRET)
    monkeypatch.setattr(settings, "toss_payments_client_key", "")
    view = c.get(f"/api/check/{cid}").json()
    assert view["unlock"]["payment_connected"] is False
    assert view["unlock"]["billing_provider"] == "toss"
    assert c.get("/api/billing/plans").json()["payment_gate"]["missing_env"] == [
        "TOSS_PAYMENTS_CLIENT_KEY"
    ]

    # 토스 키가 다 채워지면 연결됨으로 바뀐다
    monkeypatch.setattr(settings, "toss_payments_client_key", TOSS_CLIENT)
    view = c.get(f"/api/check/{cid}").json()
    assert view["unlock"]["payment_connected"] is True
    assert view["unlock"]["billing_provider"] == "toss"
    assert "연결되어 있어요" in view["unlock"]["note"]
    assert c.get("/api/billing/plans").json()["payment_gate"]["provider_configured"] is True


# ---------------------------------------------------------------- 포트원 V2 어댑터 경로


def _use_portone(monkeypatch, handler=None):
    settings = get_settings()
    monkeypatch.setattr(settings, "billing_provider", "portone")
    monkeypatch.setattr(settings, "portone_api_secret", "portone-v2-api-secret-unit")
    monkeypatch.setattr(settings, "portone_store_id", "store-unit-0001")
    monkeypatch.setattr(settings, "portone_channel_key", "channel-key-unit-0001")
    if handler is not None:
        app.state.billing_http_client = httpx.Client(transport=httpx.MockTransport(handler))


def test_portone_checkout_carries_redirect_url_and_unlocks_after_confirm(checkout_env, monkeypatch):
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.startswith("/payments/"):
            return httpx.Response(
                200,
                json={
                    "status": "PAID",
                    "id": seen["pid"],
                    "transactionId": "tx-portone-1",
                    "amount": {"total": 2900},
                    "currency": "KRW",
                },
            )
        raise AssertionError(f"unexpected call: {request.method} {request.url}")

    _use_portone(monkeypatch, handler)
    c = _guest()
    cid = _analyze(c)["check_id"]
    created = _create_payment(c, "portone-gate-1")
    assert created.status_code == 201, created.text
    pid = created.json()["payment_id"]
    seen["pid"] = pid
    assert created.json()["pg_provider"] == "portone"

    success_url = "https://ttedon.example/check/payment/success/" + cid
    checkout = c.post(
        f"/api/billing/payments/{pid}/checkout",
        json={
            "success_url": success_url,
            "fail_url": "https://ttedon.example/check/payment/fail/x",
        },
    )
    assert checkout.status_code == 200, checkout.text
    fields = checkout.json()["client_fields"]
    assert fields["storeId"] == "store-unit-0001" and fields["paymentId"] == pid
    assert fields["redirectUrl"] == success_url
    assert "portone-v2-api-secret-unit" not in json.dumps(checkout.json())

    # 승인 전에는 잠금 유지
    assert c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid}).json()["reason"] == (
        "payment_pending"
    )
    confirmed = c.post(f"/api/billing/payments/{pid}/confirm", json={"amount_krw": 2900})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "paid" and confirmed.json()["real_payment"] is True

    unlocked = c.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert unlocked.status_code == 200, unlocked.text
    body = unlocked.json()
    assert body["paid"] is True and body["preview"] is True
    assert body["payment"]["mode"] == "real" and body["payment"]["provider"] == "portone"
    assert body["payment"]["real_payment"] is True
    assert c.get(f"/api/check/{cid}").json()["paid"] is True
