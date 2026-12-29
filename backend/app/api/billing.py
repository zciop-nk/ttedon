"""구독·단건 결제 상태 머신 API (`/api/billing/...`).

- GET    /api/billing/plans                              플랜 카탈로그(모든 티어 hypothesis: true)
- POST   /api/billing/payments                           결제 시도(pending) · 멱등키로 중복 차단
                                   ㄴ withdrawal_consent(청약철회 고지 동의) 최소 메타 저장
- GET    /api/billing/payments                           내 결제 목록
- GET    /api/billing/payments/{payment_id}              결제 1건
- GET    /api/billing/payments/{payment_id}/receipt      결제 영수증(JSON)
- POST   /api/billing/payments/{payment_id}/approve     승인(pending → paid, 멱등)
- POST   /api/billing/payments/{payment_id}/fail        실패(pending → failed)
- POST   /api/billing/payments/{payment_id}/cancel      취소(pending → cancelled / paid → 전액 환불)
- POST   /api/billing/payments/{payment_id}/refund      환불(전액·부분, 남은 환불 가능액 이내, 멱등)
- GET    /api/billing/subscriptions                      내 구독 목록
- POST   /api/billing/subscriptions                      구독 시작(구독 플랜만)
- DELETE /api/billing/subscriptions/{subscription_id}   해지(다음 결제일까지 이용·이후 청구 없음)
- POST   /api/billing/subscriptions/{subscription_id}/cancel
- GET    /api/billing/billing-key/readiness              빌링키·자동 갱신 준비 상태(B13 · 항상 잠금)
- POST   /api/billing/subscriptions/{subscription_id}/billing-key   빌링키 발급 골격(503)
- DELETE /api/billing/subscriptions/{subscription_id}/billing-key   빌링키 해지 골격(503)
- POST   /api/billing/subscriptions/{subscription_id}/renew         자동 갱신 골격(503)
- POST   /api/billing/payments/{payment_id}/checkout   실제 PG 결제창(SDK) 파라미터 생성
- POST   /api/billing/payments/{payment_id}/confirm    PG 승인·조회 확인 뒤 pending → paid
- GET    /api/billing/payments/{payment_id}/provider-status  PG 조회 결과 교차 확인
- POST   /api/billing/payments/{payment_id}/pg-cancel  PG 취소 확인 뒤 환불 상태로 전이
- POST   /api/billing/webhook              PG Webhook(레거시·내부 서명 sha256=<hex> + event_id 멱등)
- POST   /api/billing/webhook/toss         토스페이먼츠 공식 웹훅(서명 v1:<base64>, 5분 창)
- POST   /api/billing/webhook/portone      포트원 V2 웹훅(Standard Webhooks, 5분 창)

실제 PG는 ``BILLING_PROVIDER``(none|toss|portone)로 고른다. none이면 실제 PG 결제 요청은
``503 payment_provider_not_configured``로 거절하고, PG를 골랐는데 키가 비어 있어도 같은 503이다.
``PAYMENT_TEST_MODE=true``일 때만 모의 결제·구독 상태 전이가 동작하고 기본(false)·PG=none에서는
``501 payment_not_configured``다. 카탈로그·조회는 언제나 읽을 수 있다.
Webhook은 ``BILLING_WEBHOOK_SECRET``으로 서명(X-Webhook-Signature: sha256=<hex>)을 검증하고,
비밀값이 비어 있으면 503 webhook_not_configured(fail-closed)다. 토스·포트원 어댑터는
각각 ``TOSS_PAYMENTS_WEBHOOK_SECRET``·``PORTONE_WEBHOOK_SECRET``을 쓰고 같은 원칙(미설정 503,
서명 불일치·타임스탬프 만료 401)을 따른다. BILLING_PROVIDER와 같은 PG가 켜져 있으면 웹훅 처리 전에
PG 결제 조회 API로 금액·상태를 한 번 더 교차 확인한다(``cross_check_webhook_with_provider``).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.billing import billing_key as billing_key_service
from app.billing import refund_rules
from app.billing import service as billing_service
from app.billing.pilot import KST, work_window
from app.billing.providers import (
    CheckoutRequest,
    PaymentProvider,
    PaymentProviderError,
    StoredOrder,
    build_provider,
    cross_check_webhook_with_provider,
    provider_readiness,
    verify_provider_payment,
)
from app.billing.service import BillingError
from app.billing.store import BillingRegistry
from app.billing.webhook_adapters import (
    PORTONE_ID_HEADER,
    PORTONE_SIGNATURE_HEADER,
    PORTONE_TIMESTAMP_HEADER,
    TOSS_SIGNATURE_HEADER,
    TOSS_TIME_HEADER,
    WebhookAdapterError,
    normalize_portone_event,
    normalize_toss_event,
    verify_portone_signature,
    verify_toss_signature,
)
from app.config import get_settings
from app.session import COOKIE

router = APIRouter(prefix="/api", tags=["billing"])

NOT_CONFIGURED_DETAIL = (
    "실제 결제(PG)가 아직 연결되지 않았어요. "
    "PAYMENT_TEST_MODE=false(기본)에서는 결제를 처리하지 않아요."
)


# ---------------------------------------------------------------- 요청 본문


class WithdrawalConsentIn(BaseModel):
    """결제 전 청약철회 제한 고지 동의. 문구 원문은 받지 않고 버전·시각만 받는다."""

    model_config = ConfigDict(extra="forbid")
    agreed: bool = False
    wording_version: str | None = Field(
        default=None,
        max_length=40,
        validation_alias=AliasChoices("wording_version", "version", "terms_version"),
    )
    agreed_at: str | None = Field(
        default=None,
        max_length=40,
        validation_alias=AliasChoices("agreed_at", "consent_at"),
    )


class PaymentCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: str = Field(
        min_length=1,
        max_length=80,
        validation_alias=AliasChoices("plan_id", "product_id", "product"),
    )
    idempotency_key: str = Field(
        min_length=1,
        max_length=120,
        validation_alias=AliasChoices("idempotency_key", "idempotencyKey", "request_id"),
    )
    amount_krw: int | None = Field(
        default=None, ge=0, validation_alias=AliasChoices("amount_krw", "amount")
    )
    experiment_arm: str | None = Field(default=None, max_length=40)
    withdrawal_consent: WithdrawalConsentIn | None = None


class PaymentApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_krw: int | None = Field(
        default=None, ge=0, validation_alias=AliasChoices("amount_krw", "amount")
    )


class PaymentFailIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(default=None, max_length=120)


class PaymentCancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(default=None, max_length=120)
    idempotency_key: str | None = Field(default=None, max_length=120)


class PaymentRefundIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_krw: int | None = Field(
        default=None, ge=0, validation_alias=AliasChoices("amount_krw", "amount")
    )
    reason: str | None = Field(default=None, max_length=120)
    idempotency_key: str | None = Field(default=None, max_length=120)


class PaymentCheckoutIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    success_url: str | None = Field(default=None, max_length=2000)
    fail_url: str | None = Field(default=None, max_length=2000)
    customer_key: str | None = Field(default=None, max_length=120)
    customer_email: str | None = Field(default=None, max_length=200)


class PaymentConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_key: str | None = Field(
        default=None,
        max_length=200,
        validation_alias=AliasChoices("payment_key", "paymentKey"),
    )
    amount_krw: int | None = Field(
        default=None, ge=0, validation_alias=AliasChoices("amount_krw", "amount")
    )
    idempotency_key: str | None = Field(
        default=None,
        max_length=120,
        validation_alias=AliasChoices("idempotency_key", "idempotencyKey"),
    )


class PaymentProviderCancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(default=None, max_length=200)
    amount_krw: int | None = Field(
        default=None, ge=0, validation_alias=AliasChoices("amount_krw", "amount")
    )
    idempotency_key: str | None = Field(default=None, max_length=120)


class RefundRequestIn(BaseModel):
    """환불 신청 본문. amount_krw는 받지 않는다 — 규칙이 정한 남은 금액 전액만 환불한다."""

    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(default=None, max_length=120)
    idempotency_key: str | None = Field(default=None, max_length=120)


class SubscriptionCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: str = Field(
        min_length=1,
        max_length=80,
        validation_alias=AliasChoices("plan_id", "product_id", "plan"),
    )
    idempotency_key: str = Field(
        min_length=1,
        max_length=120,
        validation_alias=AliasChoices("idempotency_key", "idempotencyKey", "request_id"),
    )


# ---------------------------------------------------------------- 도우미


def _err(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


def _registry(request: Request) -> BillingRegistry:
    reg = getattr(request.app.state, "billing_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = BillingRegistry(pool)
        request.app.state.billing_registry = reg
    return reg


def _who(request: Request) -> tuple[str | None, str | None]:
    reg = getattr(request.app.state, "sessions", None)
    cookie = request.cookies.get(COOKIE)
    if reg is None or not cookie:
        return None, None
    sid = reg.session_id_for_cookie(cookie) if hasattr(reg, "session_id_for_cookie") else None
    user = reg.user_for_session(cookie) if hasattr(reg, "user_for_session") else None
    if sid is None and user is None:
        return None, None
    if user is not None:
        return f"user:{user.user_id}", sid
    return f"guest:{sid}", sid


def _test_mode() -> bool:
    return bool(getattr(get_settings(), "payment_test_mode", False))


def _not_configured() -> JSONResponse:
    return _err(
        501,
        "payment_not_configured",
        NOT_CONFIGURED_DETAIL,
        real_pg_connected=False,
        payment_test_mode=False,
    )


def _readiness() -> dict[str, Any]:
    return provider_readiness(get_settings())


def _provider_not_configured_response(readiness: dict[str, Any]) -> JSONResponse:
    name = readiness["billing_provider"]
    missing = list(readiness.get("missing_env") or [])
    if missing:
        detail = f"실제 PG 키가 비어 있어 결제를 처리할 수 없어요({', '.join(missing)})."
    else:
        detail = (
            "실제 PG가 설정되지 않았어요(BILLING_PROVIDER=none). 우선 테스트 모드만 쓸 수 있어요."
        )
    return _err(
        503,
        "payment_provider_not_configured",
        detail,
        provider=name,
        missing_env=missing,
        real_pg_connected=False,
        payment_test_mode=_test_mode(),
    )


def _provider_fail(e: PaymentProviderError) -> JSONResponse:
    return _err(e.status, e.code, e.detail, **e.extra)


def _provider(request: Request) -> PaymentProvider:
    """BILLING_PROVIDER 어댑터. 미설정·키 누락이면 PaymentProviderError(503).

    테스트는 ``request.app.state.billing_http_client``에 ``httpx.MockTransport`` 클라이언트를
    꽂아 실제 PG 호출 없이 검증한다.
    """
    return build_provider(
        get_settings(), http_client=getattr(request.app.state, "billing_http_client", None)
    )


def _create_payment_gate() -> tuple[bool, str] | JSONResponse:
    """결제 시도(대기 레코드) 생성 게이트: (test_mode, pg_provider) 또는 오류 응답.

    - 테스트 모드면 언제나 모의 결제(test)로 만든다.
    - 아니면 실제 PG가 켜져 있고 서버 키가 있을 때만 대기 레코드를 만든다(아직 paid 아니다).
      PG를 골랐는데 키가 없으면 503 payment_provider_not_configured, PG=none이면 기존 501.
    """
    if _test_mode():
        return True, "test"
    readiness = _readiness()
    name = readiness["billing_provider"]
    if name in ("toss", "portone"):
        if not readiness["rest_configured"]:
            return _provider_not_configured_response(readiness)
        return False, name
    return _not_configured()


def _mock_transition_guard() -> JSONResponse | None:
    """모의 상태 전이(approve·fail·cancel·refund·구독 생성) 게이트.

    - 테스트 모드면 통과(기존 동작)
    - 실제 PG가 켜져 있으면 모의 전이를 막는다(409 mock_transition_disabled) — 가짜 paid·환불 방지
    - PG=none이면 기존처럼 501 payment_not_configured
    """
    readiness = _readiness()
    name = readiness["billing_provider"]
    if name in ("toss", "portone") and not readiness["rest_configured"]:
        return _provider_not_configured_response(readiness)
    if _test_mode():
        return None
    if name in ("toss", "portone"):
        return _err(
            409,
            "mock_transition_disabled",
            "실제 PG 연동 중에는 모의 승인·실패·취소·환불을 쓸 수 없어요. "
            "/confirm 또는 /pg-cancel로 PG 확인을 거쳐 주세요.",
            provider=name,
            real_pg_connected=bool(readiness["provider_configured"]),
        )
    return _not_configured()


def _fail(e: BillingError) -> JSONResponse:
    return _err(e.status, e.code, e.detail, **e.extra)


NO_SESSION = "세션이 필요해요. POST /api/session으로 시작해 주세요"


# ---------------------------------------------------------------- 카탈로그·조회


@router.get("/billing/plans")
def get_billing_plans():
    """플랜 카탈로그. 가격은 전부 가설(hypothesis: true)이며 PG 상태는 BILLING_PROVIDER로 읽는다."""
    readiness = _readiness()
    return billing_service.plan_catalog(
        payment_test_mode=_test_mode(),
        billing_provider=readiness["billing_provider"],
        provider_configured=readiness["provider_configured"],
        missing_env=readiness["missing_env"],
    )


@router.get("/billing/payments")
def list_billing_payments(request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    out = billing_service.list_payments(_registry(request), principal=principal)
    readiness = _readiness()
    out["payment_test_mode"] = _test_mode()
    out["real_pg_connected"] = bool(readiness["provider_configured"])
    out["billing_provider"] = readiness["billing_provider"]
    return out


@router.get("/billing/payments/{payment_id}")
def get_billing_payment(payment_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return billing_service.get_payment(_registry(request), payment_id, principal=principal)
    except BillingError as e:
        return _fail(e)


@router.get("/billing/payments/{payment_id}/receipt")
def get_billing_payment_receipt(payment_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return billing_service.payment_receipt(_registry(request), payment_id, principal=principal)
    except BillingError as e:
        return _fail(e)


# ---------------------------------------------------------------- 결제 상태 전이


@router.post("/billing/payments")
def create_billing_payment(body: PaymentCreateIn, request: Request):
    principal, sid = _who(request)
    if principal is None or sid is None:
        return _err(401, "session_required", NO_SESSION)
    withdrawal_consent = None
    if body.withdrawal_consent is not None:
        try:
            withdrawal_consent = billing_service.build_withdrawal_consent(
                agreed=body.withdrawal_consent.agreed,
                wording_version=body.withdrawal_consent.wording_version,
                client_agreed_at=body.withdrawal_consent.agreed_at,
            )
        except BillingError as e:
            return _fail(e)
    gate = _create_payment_gate()
    if isinstance(gate, JSONResponse):
        return gate
    test_mode, pg_provider = gate
    try:
        payment, created = billing_service.create_payment(
            _registry(request),
            principal=principal,
            session_id=sid,
            plan_id=body.plan_id,
            idempotency_key=body.idempotency_key,
            amount_krw=body.amount_krw,
            experiment_arm=body.experiment_arm,
            test_mode=test_mode,
            pg_provider=pg_provider,
            withdrawal_consent=withdrawal_consent,
        )
    except BillingError as e:
        return _fail(e)
    return JSONResponse(payment, status_code=201 if created else 200)


@router.post("/billing/payments/{payment_id}/approve")
def approve_billing_payment(
    payment_id: str, request: Request, body: PaymentApproveIn | None = None
):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    guard = _mock_transition_guard()
    if guard is not None:
        return guard
    req = body or PaymentApproveIn()
    try:
        return billing_service.approve_payment(
            _registry(request), payment_id, principal=principal, amount_krw=req.amount_krw
        )
    except BillingError as e:
        return _fail(e)


@router.post("/billing/payments/{payment_id}/fail")
def fail_billing_payment(payment_id: str, request: Request, body: PaymentFailIn | None = None):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    guard = _mock_transition_guard()
    if guard is not None:
        return guard
    req = body or PaymentFailIn()
    try:
        return billing_service.fail_payment(
            _registry(request), payment_id, principal=principal, reason=req.reason
        )
    except BillingError as e:
        return _fail(e)


@router.post("/billing/payments/{payment_id}/cancel")
def cancel_billing_payment(payment_id: str, request: Request, body: PaymentCancelIn | None = None):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    guard = _mock_transition_guard()
    if guard is not None:
        return guard
    req = body or PaymentCancelIn()
    try:
        return billing_service.cancel_payment(
            _registry(request),
            payment_id,
            principal=principal,
            reason=req.reason,
            idempotency_key=req.idempotency_key,
        )
    except BillingError as e:
        return _fail(e)


@router.post("/billing/payments/{payment_id}/refund")
def refund_billing_payment(payment_id: str, request: Request, body: PaymentRefundIn | None = None):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    guard = _mock_transition_guard()
    if guard is not None:
        return guard
    req = body or PaymentRefundIn()
    try:
        return billing_service.refund_payment(
            _registry(request),
            payment_id,
            principal=principal,
            amount_krw=req.amount_krw,
            reason=req.reason,
            idempotency_key=req.idempotency_key,
        )
    except BillingError as e:
        return _fail(e)


# ---------------------------------------------------------------- 구독


@router.get("/billing/subscriptions")
def list_billing_subscriptions(request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    out = billing_service.list_subscriptions(_registry(request), principal=principal)
    readiness = _readiness()
    out["payment_test_mode"] = _test_mode()
    out["real_pg_connected"] = bool(readiness["provider_configured"])
    return out


@router.post("/billing/subscriptions")
def create_billing_subscription(body: SubscriptionCreateIn, request: Request):
    principal, sid = _who(request)
    if principal is None or sid is None:
        return _err(401, "session_required", NO_SESSION)
    guard = _mock_transition_guard()
    if guard is not None:
        return guard
    try:
        subscription, created = billing_service.create_subscription(
            _registry(request),
            principal=principal,
            session_id=sid,
            plan_id=body.plan_id,
            idempotency_key=body.idempotency_key,
        )
    except BillingError as e:
        return _fail(e)
    return JSONResponse(subscription, status_code=201 if created else 200)


@router.delete("/billing/subscriptions/{subscription_id}")
@router.post("/billing/subscriptions/{subscription_id}/cancel")
def cancel_billing_subscription(subscription_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return billing_service.cancel_subscription(
            _registry(request), subscription_id, principal=principal
        )
    except BillingError as e:
        return _fail(e)


# ---------------------------------------------------------------- 빌링키·자동 갱신 골격 (B13)


def _billing_key_fail(e: billing_key_service.BillingKeyError) -> JSONResponse:
    return _err(e.status, e.code, e.detail, **e.extra)


@router.get("/billing/billing-key/readiness")
def get_billing_key_readiness():
    """빌링키·자동 갱신 준비 상태. 지금은 PG가 켜져 있어도 계약 전이라 잠금으로 내려 준다."""
    readiness = billing_key_service.billing_key_readiness(get_settings())
    return JSONResponse(
        {**readiness, "payment_test_mode": _test_mode()},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/billing/subscriptions/{subscription_id}/billing-key")
def post_subscription_billing_key(subscription_id: str, request: Request):
    """정기 결제 빌링키 발급 골격 — PG 미연결·계약 전에는 503 으로 잠근다(호출 0)."""
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return billing_key_service.issue_subscription_billing_key(
            _registry(request), subscription_id, settings=get_settings()
        )
    except billing_key_service.BillingKeyError as e:
        return _billing_key_fail(e)


@router.delete("/billing/subscriptions/{subscription_id}/billing-key")
@router.post("/billing/subscriptions/{subscription_id}/billing-key/revoke")
def delete_subscription_billing_key(subscription_id: str, request: Request):
    """정기 결제 빌링키 해지 골격 — 지금은 503 으로 잠근다."""
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return billing_key_service.revoke_subscription_billing_key(
            _registry(request), subscription_id, settings=get_settings()
        )
    except billing_key_service.BillingKeyError as e:
        return _billing_key_fail(e)


@router.post("/billing/subscriptions/{subscription_id}/renew")
def post_subscription_renew(subscription_id: str, request: Request):
    """자동 갱신(빌링키 청구) 골격 — 지금은 503 으로 잠그고 어떤 청구도 하지 않는다."""
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return billing_key_service.renew_subscription_now(
            _registry(request), subscription_id, settings=get_settings()
        )
    except billing_key_service.BillingKeyError as e:
        return _billing_key_fail(e)


# ---------------------------------------------------------------- 실제 PG 결제 (BILLING_PROVIDER)


def _checkout_urls(body: PaymentCheckoutIn) -> tuple[str, str]:
    settings = get_settings()
    success_url = (body.success_url or getattr(settings, "billing_success_url", "") or "").strip()
    fail_url = (body.fail_url or getattr(settings, "billing_fail_url", "") or "").strip()
    return success_url, fail_url


@router.post("/billing/payments/{payment_id}/checkout")
def create_billing_payment_checkout(
    payment_id: str, request: Request, body: PaymentCheckoutIn | None = None
):
    """대기(pending) 결제의 PG 결제창(SDK) 파라미터를 만든다. 금액은 저장된 주문 금액만 쓴다.

    BILLING_PROVIDER=none이거나 키가 비어 있으면 503 payment_provider_not_configured.
    응답의 ``client_fields``에는 브라우저용 키·주문 정보만 담기고 시크릿 키는 절대 포함되지 않는다.
    """
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        provider = _provider(request)
    except PaymentProviderError as e:
        return _provider_fail(e)
    try:
        record = billing_service.get_payment_record(
            _registry(request), payment_id, principal=principal
        )
    except BillingError as e:
        return _fail(e)
    if record.get("status") != "pending":
        return _err(
            409,
            "invalid_transition",
            "결제 대기(pending) 상태일 때만 결제창을 만들 수 있어요",
            payment_id=payment_id,
            from_status=record.get("status"),
            provider=provider.name,
        )
    req = body or PaymentCheckoutIn()
    success_url, fail_url = _checkout_urls(req)
    order = StoredOrder.from_payment(record)
    try:
        session = provider.create_checkout(
            CheckoutRequest(
                order=order,
                success_url=success_url,
                fail_url=fail_url,
                customer_key=req.customer_key,
                customer_email=req.customer_email,
            )
        )
    except PaymentProviderError as e:
        return _provider_fail(e)
    return {
        "payment_id": payment_id,
        "payment_status": record.get("status"),
        "amount_krw": order.amount_krw,
        "hypothesis": True,
        **session.to_dict(),
    }


@router.post("/billing/payments/{payment_id}/confirm")
def confirm_billing_payment(
    payment_id: str, request: Request, body: PaymentConfirmIn | None = None
):
    """PG 승인·조회 확인 뒤 pending → paid. 금액·주문번호가 다르면 400/409로 거절한다.

    이미 paid인 결제를 다시 확인하면 PG를 다시 호출하지 않고 처음 결과를 돌려준다(멱등).
    """
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        provider = _provider(request)
    except PaymentProviderError as e:
        return _provider_fail(e)
    req = body or PaymentConfirmIn()
    reg = _registry(request)
    try:
        record = billing_service.get_payment_record(reg, payment_id, principal=principal)
    except BillingError as e:
        return _fail(e)
    status = record.get("status")
    if status == "paid":
        pub = billing_service.get_payment(reg, payment_id, principal=principal)
        return {
            **pub,
            "idempotent_replay": True,
            "changed": False,
            "provider": provider.name,
        }
    if status != "pending":
        return _err(
            409,
            "invalid_transition",
            f"'{status}' 상태 결제는 승인할 수 없어요",
            payment_id=payment_id,
            from_status=status,
            to_status="paid",
        )
    order = StoredOrder.from_payment(record)
    try:
        verified = provider.confirm_payment(
            order,
            payment_key=req.payment_key,
            amount_krw=req.amount_krw,
            idempotency_key=req.idempotency_key,
        )
        verified = verify_provider_payment(verified, order, require_status="paid")
    except PaymentProviderError as e:
        return _provider_fail(e)
    try:
        out = billing_service.approve_provider_payment(
            reg,
            payment_id,
            principal=principal,
            provider=provider.name,
            tx_id=verified.tx_id,
            amount_krw=verified.amount_krw,
        )
    except BillingError as e:
        return _fail(e)
    return {
        **out,
        "provider": provider.name,
        "provider_status": verified.provider_status,
        "verified_amount_krw": verified.amount_krw,
    }


@router.get("/billing/payments/{payment_id}/provider-status")
def get_billing_payment_provider_status(payment_id: str, request: Request):
    """PG 결제 조회 API 결과를 우리 주문과 교차 확인한다(상태 변경 없음)."""
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        provider = _provider(request)
    except PaymentProviderError as e:
        return _provider_fail(e)
    try:
        record = billing_service.get_payment_record(
            _registry(request), payment_id, principal=principal
        )
    except BillingError as e:
        return _fail(e)
    order = StoredOrder.from_payment(record)
    try:
        verified = provider.get_payment_status(order, tx_id=record.get("pg_tx_id"))
    except PaymentProviderError as e:
        return _provider_fail(e)
    return {
        "payment_id": payment_id,
        "provider": provider.name,
        "local_status": record.get("status"),
        "verified": True,
        "cross_checked": {"order_id_matches": True, "amount_matches": True},
        **verified.to_public_dict(),
    }


@router.get("/billing/payments/{payment_id}/refund-eligibility")
def get_billing_refund_eligibility(payment_id: str, request: Request):
    """환불 신청 화면이 보여 줄 판정(읽기 전용). 열람 여부·결제 후 5분 창·차단 사유를 내려 준다."""
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    reg = _registry(request)
    try:
        record = billing_service.get_payment_record(reg, payment_id, principal=principal)
    except BillingError as e:
        return _fail(e)
    verdict = refund_rules.evaluate_refund(record)
    return {
        **verdict,
        "eligibility_endpoint": f"/api/billing/payments/{payment_id}/refund-eligibility",
        "request_endpoint": f"/api/billing/payments/{payment_id}/refund-request",
    }


@router.post("/billing/payments/{payment_id}/refund-request")
def request_billing_refund(payment_id: str, request: Request, body: RefundRequestIn | None = None):
    """환불 신청 — 규칙(열람 전 + 결제 후 5분 이내)을 서버가 먼저 확인한다.

    - 열람 뒤: 409 ``refund_blocked_after_view`` (사유·열람 시각 포함) — 결제한 본인이어도 막는다.
    - 5분 창이 닫힘: 409 ``refund_window_expired``
    - 허용: 남은 금액 전액을 환불한다. 실제 PG 결제는 PG 취소 API로 확인한 뒤에만 기록한다.
    """
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    req = body or RefundRequestIn()
    reg = _registry(request)
    try:
        record = billing_service.get_payment_record(reg, payment_id, principal=principal)
    except BillingError as e:
        return _fail(e)
    # 같은 멱등키로 다시 신청하면 이미 처리한 환불 결과를 그대로 돌려준다(이중 환불 없음)
    replay_key = (req.idempotency_key or "").strip() or None
    if replay_key:
        hit = next(
            (r for r in record.get("refunds") or [] if r.get("idempotency_key") == replay_key),
            None,
        )
        if hit is not None:
            replayed = billing_service.refund_payment(
                reg,
                payment_id,
                principal=principal,
                amount_krw=int(hit.get("amount_krw") or 0),
                reason=hit.get("reason"),
                idempotency_key=replay_key,
                real_refund=bool(hit.get("real_refund")),
                provider_cancel_id=hit.get("provider_cancel_id"),
            )
            return {
                **replayed,
                "refund_request": {
                    "allowed": True,
                    "decision": "full_refund_allowed",
                    "amount_krw": int(hit.get("amount_krw") or 0),
                    "policy_version": refund_rules.POLICY_VERSION,
                    "real_refund": bool(hit.get("real_refund")),
                    "provider": record.get("pg_provider") if hit.get("real_refund") else None,
                    "idempotent_replay": True,
                },
            }
    verdict = refund_rules.evaluate_refund(record)
    if not verdict["allowed"]:
        return _err(
            int(verdict["http_status"]),
            str(verdict["reason_code"]),
            str(verdict["reason"]),
            decision=verdict["decision"],
            viewed=verdict["content"]["viewed"],
            viewed_at=verdict["content"]["viewed_at"],
            window_minutes=verdict["window_minutes"],
            window_closes_at=verdict["window_closes_at"],
            paid_at=verdict["paid_at"],
            refundable_krw=verdict["refundable_krw"],
            policy_version=verdict["policy_version"],
        )
    amount = int(verdict["refund_amount_krw"])
    real = bool(record.get("real_payment")) and not bool(record.get("test_mode"))
    provider_cancel_id = None
    provider_name = None
    if real:
        try:
            provider = _provider(request)
        except PaymentProviderError as e:
            return _provider_fail(e)
        order = StoredOrder.from_payment(record)
        try:
            result = provider.cancel_payment(
                order,
                tx_id=record.get("pg_tx_id"),
                cancel_amount_krw=amount,
                reason=req.reason or "user_requested_refund",
                idempotency_key=req.idempotency_key,
            )
        except PaymentProviderError as e:
            return _provider_fail(e)
        provider_cancel_id = result.cancellation_id
        provider_name = provider.name
    try:
        out = billing_service.refund_payment(
            reg,
            payment_id,
            principal=principal,
            amount_krw=amount,
            reason=req.reason or "user_requested_refund",
            idempotency_key=req.idempotency_key,
            real_refund=real,
            provider_cancel_id=provider_cancel_id,
        )
    except BillingError as e:
        return _fail(e)
    return {
        **out,
        "refund_request": {
            "allowed": True,
            "decision": "full_refund_allowed",
            "amount_krw": amount,
            "policy_version": verdict["policy_version"],
            "real_refund": real,
            "provider": provider_name,
        },
    }


@router.post("/billing/payments/{payment_id}/pg-cancel")
def pg_cancel_billing_payment(
    payment_id: str, request: Request, body: PaymentProviderCancelIn | None = None
):
    """PG 취소 API로 전액·부분 취소를 확인한 뒤 환불 상태로 전이한다.

    PG 취소가 먼저 성공해야 로컬 상태를 바꾼다(로컬 먼저 환불 기록 → 가짜 환불 없음).
    P-11: PG 취소 API를 부르기 전에 환불 규칙(열람 여부·5분 창)을 확인한다. 유료 결과를
    이미 열람한 결제는 결제한 본인이어도 409 ``refund_blocked_after_view``로 막고 PG를 부르지
    않는다.
    """
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        provider = _provider(request)
    except PaymentProviderError as e:
        return _provider_fail(e)
    req = body or PaymentProviderCancelIn()
    reg = _registry(request)
    try:
        record = billing_service.get_payment_record(reg, payment_id, principal=principal)
    except BillingError as e:
        return _fail(e)
    status = record.get("status")
    if status not in ("paid", "partially_refunded"):
        return _err(
            409,
            "invalid_transition",
            f"'{status}' 상태 결제는 PG 취소(환불)를 할 수 없어요",
            payment_id=payment_id,
            from_status=status,
        )
    # P-11: 열람 뒤에는 PG 취소 API를 부르지 않는다(409 + 사유·열람 시각)
    try:
        refund_rules.assert_refund_allowed(record)
    except BillingError as e:
        return _fail(e)
    remaining = int(record.get("amount_krw") or 0) - int(record.get("refunded_krw") or 0)
    if remaining <= 0:
        return _err(409, "already_refunded", "이미 전액 환불된 결제예요", refundable_krw=0)
    cancel_amount = remaining if req.amount_krw is None else int(req.amount_krw)
    if cancel_amount <= 0 or cancel_amount > remaining:
        return _err(
            400,
            "invalid_refund_amount",
            f"취소 금액은 1원 이상, 남은 결제 금액 {remaining:,}원 이하여야 해요",
            refundable_krw=remaining,
            received_amount_krw=cancel_amount,
        )
    order = StoredOrder.from_payment(record)
    try:
        result = provider.cancel_payment(
            order,
            tx_id=record.get("pg_tx_id"),
            cancel_amount_krw=cancel_amount,
            reason=req.reason or "user_requested",
            idempotency_key=req.idempotency_key,
        )
    except PaymentProviderError as e:
        return _provider_fail(e)
    try:
        out = billing_service.refund_payment(
            reg,
            payment_id,
            principal=principal,
            amount_krw=cancel_amount,
            reason=req.reason or "user_requested",
            idempotency_key=req.idempotency_key,
            real_refund=True,
            provider_cancel_id=result.cancellation_id,
        )
    except BillingError as e:
        return _fail(e)
    return {
        **out,
        "provider": provider.name,
        "provider_cancel": result.to_public_dict(),
        "verified": True,
    }


# ---------------------------------------------------------------- PG Webhook


def _webhook_cross_check(
    request: Request, event: dict[str, Any] | None, *, provider: str
) -> JSONResponse | None:
    """BILLING_PROVIDER가 웹훅과 같은 PG로 켜져 있을 때 PG 조회 API로 금액·상태를 교차 확인한다."""
    if event is None:
        return None
    readiness = _readiness()
    if readiness["billing_provider"] != provider:
        return None
    try:
        adapter = _provider(request)
    except PaymentProviderError as e:
        return _provider_fail(e)
    payment_id = str(event.get("payment_id") or "").strip()
    if not payment_id:
        return None
    record = billing_service.get_payment_record_unscoped(_registry(request), payment_id)
    if record is None:
        return None  # apply_webhook_event가 404로 처리한다
    order = StoredOrder.from_payment(record)
    try:
        cross_check_webhook_with_provider(event, provider=adapter, order=order)
    except PaymentProviderError as e:
        return _provider_fail(e)
    return None


def _webhook_secret() -> str:
    return (getattr(get_settings(), "billing_webhook_secret", "") or "").strip()


def _toss_webhook_secret() -> str:
    return (getattr(get_settings(), "toss_payments_webhook_secret", "") or "").strip()


def _portone_webhook_secret() -> str:
    return (getattr(get_settings(), "portone_webhook_secret", "") or "").strip()


def _adapter_err(e: WebhookAdapterError, *, provider: str) -> JSONResponse:
    extra = {k: v for k, v in e.extra.items() if k != "provider"}
    return _err(e.status, e.code, e.detail, provider=provider, **extra)


def _parse_webhook_json(raw: bytes) -> dict[str, Any] | JSONResponse:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _err(422, "invalid_payload", "Webhook 본문이 JSON이 아니에요")
    if not isinstance(payload, dict):
        return _err(422, "invalid_payload", "Webhook 본문은 JSON 객체여야 해요")
    return payload


def _apply_provider_event(
    request: Request, event: dict[str, Any] | None, *, provider: str
) -> JSONResponse | dict[str, Any]:
    if event is None:
        return {
            "provider": provider,
            "received": True,
            "processed": False,
            "ignored": True,
            "ignored_reason": "status_change_not_mapped",
        }
    try:
        result = billing_service.apply_webhook_event(_registry(request), event)
    except BillingError as e:
        return _fail(e)
    return {**result, "provider": provider}


@router.post("/billing/webhook/toss")
async def toss_billing_webhook(request: Request):
    """토스페이먼츠 공식 웹훅 — ``v1:<base64>`` 서명 + 5분 전송 시각 창을 검증한다.

    비밀값(``TOSS_PAYMENTS_WEBHOOK_SECRET``)이 비어 있으면 503 fail-closed.
    서명 불일치·헤더 누락·전송 시각 만료는 모두 401 ``invalid_signature``(+``reason``)다.
    """
    secret = _toss_webhook_secret()
    if not secret:
        return _err(
            503,
            "webhook_not_configured",
            "토스페이먼츠 웹훅 비밀값(TOSS_PAYMENTS_WEBHOOK_SECRET)이 없어 처리하지 않아요",
            provider="toss",
            real_pg_connected=False,
        )
    raw = await request.body()
    try:
        verify_toss_signature(
            secret,
            raw,
            request.headers.get(TOSS_SIGNATURE_HEADER),
            request.headers.get(TOSS_TIME_HEADER),
        )
    except WebhookAdapterError as e:
        return _adapter_err(e, provider="toss")
    payload = _parse_webhook_json(raw)
    if isinstance(payload, JSONResponse):
        return payload
    try:
        event = normalize_toss_event(payload)
    except WebhookAdapterError as e:
        return _adapter_err(e, provider="toss")
    check = _webhook_cross_check(request, event, provider="toss")
    if check is not None:
        return check
    return _apply_provider_event(request, event, provider="toss")


@router.post("/billing/webhook/portone")
async def portone_billing_webhook(request: Request):
    """포트원 V2 공식 웹훅 — Standard Webhooks.

    헤더는 ``webhook-id``·``webhook-timestamp``·``webhook-signature``다.

    비밀값(``PORTONE_WEBHOOK_SECRET``)이 비어 있으면 503 fail-closed.
    서명 불일치·헤더 누락·타임스탬프 만료는 모두 401 ``invalid_signature``(+``reason``)다.
    """
    secret = _portone_webhook_secret()
    if not secret:
        return _err(
            503,
            "webhook_not_configured",
            "포트원 웹훅 비밀값(PORTONE_WEBHOOK_SECRET)이 설정되지 않아 이벤트를 처리하지 않아요",
            provider="portone",
            real_pg_connected=False,
        )
    raw = await request.body()
    try:
        verify_portone_signature(
            secret,
            raw,
            request.headers.get(PORTONE_ID_HEADER),
            request.headers.get(PORTONE_TIMESTAMP_HEADER),
            request.headers.get(PORTONE_SIGNATURE_HEADER),
        )
    except WebhookAdapterError as e:
        return _adapter_err(e, provider="portone")
    payload = _parse_webhook_json(raw)
    if isinstance(payload, JSONResponse):
        return payload
    try:
        event = normalize_portone_event(payload, webhook_id=request.headers.get(PORTONE_ID_HEADER))
    except WebhookAdapterError as e:
        return _adapter_err(e, provider="portone")
    check = _webhook_cross_check(request, event, provider="portone")
    if check is not None:
        return check
    return _apply_provider_event(request, event, provider="portone")


@router.post("/billing/webhook")
async def billing_webhook(request: Request):
    """PG Webhook — 서명(HMAC-SHA256) 검증 후 event_id로 멱등 처리한다.

    세션/로그인이 아니라 서명이 인증이다. 비밀값이 비어 있으면 어떤 이벤트도 처리하지 않는다.
    """
    secret = _webhook_secret()
    if not secret:
        return _err(
            503,
            "webhook_not_configured",
            "Webhook 서명 비밀값(BILLING_WEBHOOK_SECRET)이 설정되지 않아 이벤트를 처리하지 않아요",
            real_pg_connected=False,
        )
    raw = await request.body()
    signature = request.headers.get("x-webhook-signature") or request.headers.get(
        "x-billing-signature"
    )
    if not billing_service.verify_webhook_signature(secret, raw, signature):
        return _err(401, "invalid_signature", "Webhook 서명이 올바르지 않아요")
    try:
        event = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _err(422, "invalid_payload", "Webhook 본문이 JSON이 아니에요")
    if not isinstance(event, dict):
        return _err(422, "invalid_payload", "Webhook 본문은 JSON 객체여야 해요")
    try:
        return billing_service.apply_webhook_event(_registry(request), event)
    except BillingError as e:
        return _fail(e)


@router.get("/billing/payments/{payment_id}/work-window")
def get_work_window(payment_id: str, request: Request):
    """실결제 30일 관리 자격 조회. 사건 배정이나 업무 실행은 하지 않는다."""
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        ent = billing_service.entitlement_status(
            _registry(request), principal=principal, payment_id=payment_id, require_real=True
        )
    except BillingError as exc:
        return _fail(exc)
    return JSONResponse(
        work_window(ent, datetime.now(KST)), headers={"Cache-Control": "no-store"}
    )
