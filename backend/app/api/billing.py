"""구독·단건 결제 상태 머신 API (`/api/billing/...`).

- GET    /api/billing/plans                              플랜 카탈로그(모든 티어 hypothesis: true)
- POST   /api/billing/payments                           결제 시도(pending) · 멱등키로 중복 차단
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
- POST   /api/billing/webhook              PG Webhook(레거시·내부 서명 sha256=<hex> + event_id 멱등)
- POST   /api/billing/webhook/toss         토스페이먼츠 공식 웹훅(서명 v1:<base64>, 5분 창)
- POST   /api/billing/webhook/portone      포트원 V2 웹훅(Standard Webhooks, 5분 창)

실제 PG는 연결되지 않았다. 상태를 바꾸는 결제·구독 요청은 ``PAYMENT_TEST_MODE=true``에서만
동작하고 기본(false)에서는 ``501 payment_not_configured``다. 카탈로그·조회는 언제나 읽을 수 있다.
Webhook은 ``BILLING_WEBHOOK_SECRET``으로 서명(X-Webhook-Signature: sha256=<hex>)을 검증하고,
비밀값이 비어 있으면 503 webhook_not_configured(fail-closed)다. 토스·포트원 어댑터는
각각 ``TOSS_PAYMENTS_WEBHOOK_SECRET``·``PORTONE_WEBHOOK_SECRET``을 쓰고 같은 원칙(미설정 503,
서명 불일치·타임스탬프 만료 401)을 따른다.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.billing import service as billing_service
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


def _fail(e: BillingError) -> JSONResponse:
    return _err(e.status, e.code, e.detail, **e.extra)


NO_SESSION = "세션이 필요해요. POST /api/session으로 시작해 주세요"


# ---------------------------------------------------------------- 카탈로그·조회


@router.get("/billing/plans")
def get_billing_plans():
    """플랜 카탈로그. 실제 PG 미연결·모든 가격 가설(hypothesis: true)."""
    return billing_service.plan_catalog(payment_test_mode=_test_mode())


@router.get("/billing/payments")
def list_billing_payments(request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    out = billing_service.list_payments(_registry(request), principal=principal)
    out["payment_test_mode"] = _test_mode()
    out["real_pg_connected"] = False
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
    if not _test_mode():
        return _not_configured()
    try:
        payment, created = billing_service.create_payment(
            _registry(request),
            principal=principal,
            session_id=sid,
            plan_id=body.plan_id,
            idempotency_key=body.idempotency_key,
            amount_krw=body.amount_krw,
            experiment_arm=body.experiment_arm,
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
    if not _test_mode():
        return _not_configured()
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
    if not _test_mode():
        return _not_configured()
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
    if not _test_mode():
        return _not_configured()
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
    if not _test_mode():
        return _not_configured()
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
    out["payment_test_mode"] = _test_mode()
    out["real_pg_connected"] = False
    return out


@router.post("/billing/subscriptions")
def create_billing_subscription(body: SubscriptionCreateIn, request: Request):
    principal, sid = _who(request)
    if principal is None or sid is None:
        return _err(401, "session_required", NO_SESSION)
    if not _test_mode():
        return _not_configured()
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


# ---------------------------------------------------------------- PG Webhook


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
