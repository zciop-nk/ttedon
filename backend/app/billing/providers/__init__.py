"""실제 PG 결제 어댑터 — ``BILLING_PROVIDER`` 설정으로 선택한다.

- ``BILLING_PROVIDER=none``(기본): 실제 PG 미연결. 결제창·승인·취소 요청은
  ``503 payment_provider_not_configured``로 거절한다(기존 ``PAYMENT_TEST_MODE`` 모의 결제는 별도).
- ``toss``: :class:`TossPaymentsProvider` — ``TOSS_PAYMENTS_SECRET_KEY`` 필수.
- ``portone``: :class:`PortOneV2Provider` — ``PORTONE_API_SECRET`` 필수.
"""

from __future__ import annotations

from typing import Any

from app.billing.providers.base import (
    NORMALIZED_STATUSES,
    PAYMENT_EVENT_STATUSES,
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_PAID,
    STATUS_PARTIAL_CANCELLED,
    STATUS_PENDING,
    CancelResult,
    CheckoutRequest,
    CheckoutSession,
    PaymentProvider,
    PaymentProviderError,
    PaymentStatus,
    StoredOrder,
    cross_check_webhook_event,
    cross_check_webhook_with_provider,
    not_configured,
    verify_provider_payment,
)
from app.billing.providers.portone import PortOneV2Provider, portone_idempotency_header
from app.billing.providers.toss import TossPaymentsProvider, toss_authorization_header

PROVIDER_CHOICES = ("none", "toss", "portone")

# 어댑터별 필수 환경변수: (환경변수 이름, Settings 필드 이름, 용도)
# rest = 서버 API(승인 확인·조회·취소)에 필요, checkout = 브라우저 결제창 파라미터에 필요
PROVIDER_ENV: dict[str, tuple[tuple[str, str, str], ...]] = {
    "toss": (
        ("TOSS_PAYMENTS_SECRET_KEY", "toss_payments_secret_key", "rest"),
        ("TOSS_PAYMENTS_CLIENT_KEY", "toss_payments_client_key", "checkout"),
    ),
    "portone": (
        ("PORTONE_API_SECRET", "portone_api_secret", "rest"),
        ("PORTONE_STORE_ID", "portone_store_id", "checkout"),
        ("PORTONE_CHANNEL_KEY", "portone_channel_key", "checkout"),
    ),
}


def provider_name(settings: Any) -> str:
    return (getattr(settings, "billing_provider", "none") or "none").strip().lower()


def provider_readiness(settings: Any) -> dict[str, Any]:
    """``BILLING_PROVIDER`` 설정과 키 채움 상태를 읽기 전용으로 요약한다(키 값은 내보내지 않음)."""
    name = provider_name(settings)
    missing: list[str] = []
    rest_missing: list[str] = []
    checkout_missing: list[str] = []
    for env, attr, usage in PROVIDER_ENV.get(name, ()):
        if not str(getattr(settings, attr, "") or "").strip():
            missing.append(env)
            (rest_missing if usage == "rest" else checkout_missing).append(env)
    rest_ready = name in PROVIDER_ENV and not rest_missing
    configured = name in PROVIDER_ENV and not missing
    return {
        "billing_provider": name,
        "provider_configured": configured,
        "rest_configured": rest_ready,
        "real_pg_connected": configured,
        "missing_env": missing,
        "checkout_missing_env": checkout_missing,
    }


def build_provider(settings: Any = None, *, http_client: Any = None) -> PaymentProvider:
    """설정에서 PG 어댑터를 만든다. 미설정·키 누락은 ``503 payment_provider_not_configured``."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    name = provider_name(settings)
    timeout_s = float(getattr(settings, "billing_provider_timeout_s", 10.0) or 10.0)
    if name == "toss":
        return TossPaymentsProvider(
            secret_key=getattr(settings, "toss_payments_secret_key", ""),
            client_key=getattr(settings, "toss_payments_client_key", ""),
            http_client=http_client,
            timeout_s=timeout_s,
        )
    if name == "portone":
        return PortOneV2Provider(
            api_secret=getattr(settings, "portone_api_secret", ""),
            store_id=getattr(settings, "portone_store_id", ""),
            channel_key=getattr(settings, "portone_channel_key", ""),
            http_client=http_client,
            timeout_s=timeout_s,
        )
    if name == "none":
        raise not_configured(
            "none",
            ["BILLING_PROVIDER"],
            (
                "실제 PG 결제가 설정되지 않았어요(BILLING_PROVIDER=none). "
                "실제 결제를 쓰려면 BILLING_PROVIDER와 PG 키를 서버 환경변수에 넣어 주세요."
            ),
        )
    raise not_configured(
        name,
        ["BILLING_PROVIDER"],
        f"알 수 없는 BILLING_PROVIDER예요: {name} (none | toss | portone)",
    )


__all__ = [
    "NORMALIZED_STATUSES",
    "PAYMENT_EVENT_STATUSES",
    "PROVIDER_CHOICES",
    "PROVIDER_ENV",
    "STATUS_CANCELLED",
    "STATUS_FAILED",
    "STATUS_PAID",
    "STATUS_PARTIAL_CANCELLED",
    "STATUS_PENDING",
    "CancelResult",
    "CheckoutRequest",
    "CheckoutSession",
    "PaymentProvider",
    "PaymentProviderError",
    "PaymentStatus",
    "PortOneV2Provider",
    "StoredOrder",
    "TossPaymentsProvider",
    "build_provider",
    "cross_check_webhook_event",
    "cross_check_webhook_with_provider",
    "not_configured",
    "portone_idempotency_header",
    "provider_name",
    "provider_readiness",
    "toss_authorization_header",
    "verify_provider_payment",
]
