"""실제 PG 결제 어댑터 공통 계약 — 주문 대조·금액 검증·실패 닫힘 오류.

원칙
- 서버에 저장한 주문(``StoredOrder``)이 주문번호·금액의 기준이다. 브라우저가 보낸 금액이나
  PG 응답의 금액·주문번호가 다르면 승인하지 않는다
  (``400 amount_mismatch`` · ``409 order_mismatch``).
- PG 시크릿 키는 서버 환경변수에만 둔다. 키가 비어 있으면 어댑터를 만들지 않고
  ``503 payment_provider_not_configured``로 거절한다(모의 성공·가짜 paid 없음).
- 이 모듈은 네트워크 호출을 하지 않는다. 실제 HTTP는 각 어댑터가 주입받은
  ``httpx.Client``로 보낸다(단위 테스트는 ``httpx.MockTransport``).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx

# 정규화 결제 상태 (PG 원문 상태는 ``provider_status``에 그대로 둔다)
STATUS_PAID = "paid"
STATUS_PENDING = "pending"
STATUS_CANCELLED = "cancelled"
STATUS_PARTIAL_CANCELLED = "partial_cancelled"
STATUS_FAILED = "failed"
NORMALIZED_STATUSES = (
    STATUS_PAID,
    STATUS_PENDING,
    STATUS_CANCELLED,
    STATUS_PARTIAL_CANCELLED,
    STATUS_FAILED,
)

# 내부 웹훅 이벤트 종류 → PG 조회 API에서 기대하는 정규화 상태
PAYMENT_EVENT_STATUSES: dict[str, frozenset[str]] = {
    "payment.approved": frozenset({STATUS_PAID}),
    "payment.failed": frozenset({STATUS_FAILED}),
    "payment.cancelled": frozenset({STATUS_CANCELLED}),
    "payment.refunded": frozenset({STATUS_PARTIAL_CANCELLED, STATUS_CANCELLED}),
}


class PaymentProviderError(Exception):
    """어댑터가 거절한 이유(HTTP 상태 + 코드 + detail + extra)."""

    def __init__(
        self, status: int, code: str, detail: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


def not_configured(
    provider: str, missing: list[str], detail: str | None = None
) -> PaymentProviderError:
    """PG 자격증명 누락 → 503 payment_provider_not_configured (실패 닫힘)."""
    envs = ", ".join(missing)
    return PaymentProviderError(
        503,
        "payment_provider_not_configured",
        detail or f"실제 PG 자격증명이 없어 결제를 처리할 수 없어요({envs}).",
        {"provider": provider, "missing_env": list(missing), "real_pg_connected": False},
    )


def coerce_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 데이터 계약


@dataclass(frozen=True)
class StoredOrder:
    """우리 저장소의 결제 레코드에서 뽑은 주문(주문번호·금액의 유일한 기준)."""

    payment_id: str
    plan_id: str
    plan_name: str
    amount_krw: int
    currency: str = "KRW"

    @classmethod
    def from_payment(cls, payment: dict[str, Any]) -> StoredOrder:
        return cls(
            payment_id=str(payment["payment_id"]),
            plan_id=str(payment.get("plan_id") or ""),
            plan_name=str(payment.get("plan_name") or ""),
            amount_krw=int(payment.get("amount_krw") or 0),
            currency=str(payment.get("currency") or "KRW").upper(),
        )


@dataclass(frozen=True)
class CheckoutRequest:
    order: StoredOrder
    success_url: str = ""
    fail_url: str = ""
    customer_key: str | None = None
    customer_email: str | None = None


@dataclass(frozen=True)
class CheckoutSession:
    """브라우저 결제창(SDK)에 넘길 값만 담는다. 시크릿 키는 절대 포함하지 않는다."""

    provider: str
    order_id: str
    order_name: str
    amount_krw: int
    currency: str
    client_fields: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "order_id": self.order_id,
            "order_name": self.order_name,
            "amount_krw": self.amount_krw,
            "currency": self.currency,
            "client_fields": dict(self.client_fields),
            "real_pg_connected": True,
        }


@dataclass(frozen=True)
class PaymentStatus:
    provider: str
    order_id: str
    status: str
    provider_status: str
    amount_krw: int | None
    currency: str | None
    tx_id: str | None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "payment_id": self.order_id,
            "status": self.status,
            "provider_status": self.provider_status,
            "amount_krw": self.amount_krw,
            "currency": self.currency,
            "tx_id": self.tx_id,
        }


@dataclass(frozen=True)
class CancelResult:
    provider: str
    order_id: str
    status: str
    provider_status: str
    cancelled_amount_krw: int
    tx_id: str | None
    cancellation_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "payment_id": self.order_id,
            "status": self.status,
            "provider_status": self.provider_status,
            "cancelled_amount_krw": self.cancelled_amount_krw,
            "tx_id": self.tx_id,
            "cancellation_id": self.cancellation_id,
        }


# ---------------------------------------------------------------- 주문 대조


def verify_provider_payment(
    result: PaymentStatus, order: StoredOrder, *, require_status: str | None = None
) -> PaymentStatus:
    """PG 조회·승인 응답을 우리 주문과 엄격하게 대조한다.

    - 주문번호 불일치 → ``409 order_mismatch``
    - 금액·통화 불일치/누락 → ``400 amount_mismatch``
    - ``require_status``가 주어졌는데 PG 상태가 다르면 → ``409 payment_not_approved``
    """
    provider = result.provider
    if not result.order_id or result.order_id != order.payment_id:
        raise PaymentProviderError(
            409,
            "order_mismatch",
            "PG 응답의 주문번호가 우리 주문과 달라요",
            {
                "provider": provider,
                "expected_order_id": order.payment_id,
                "received_order_id": result.order_id or None,
            },
        )
    amount = coerce_int(result.amount_krw)
    if amount is None or amount != order.amount_krw:
        raise PaymentProviderError(
            400,
            "amount_mismatch",
            "PG 결제 금액이 우리 주문 금액과 달라요",
            {
                "provider": provider,
                "payment_id": order.payment_id,
                "expected_amount_krw": order.amount_krw,
                "received_amount_krw": amount,
            },
        )
    currency = (result.currency or "").strip().upper()
    if currency and currency != order.currency.upper():
        raise PaymentProviderError(
            400,
            "amount_mismatch",
            "PG 결제 통화가 우리 주문 통화와 달라요",
            {
                "provider": provider,
                "payment_id": order.payment_id,
                "expected_currency": order.currency,
                "received_currency": currency,
            },
        )
    if require_status is not None and result.status != require_status:
        raise PaymentProviderError(
            409,
            "payment_not_approved",
            (
                f"PG 결제 상태가 '{require_status}'가 아니어서 승인하지 않아요: "
                f"{result.provider_status or result.status}"
            ),
            {
                "provider": provider,
                "payment_id": order.payment_id,
                "expected_status": require_status,
                "provider_status": result.provider_status,
                "normalized_status": result.status,
            },
        )
    return result


def cross_check_webhook_event(
    event: dict[str, Any], verified: PaymentStatus, order: StoredOrder
) -> dict[str, Any]:
    """서명이 맞은 PG 웹훅 이벤트를 PG 조회 결과(``verified``)와 우리 주문에 대조한다.

    - 이벤트 ``payment_id`` == 주문 == PG 조회 결과의 주문번호 (아니면 ``409 order_mismatch``)
    - 이벤트에 ``amount_krw``가 있으면 주문 금액과 같아야 한다 (아니면 ``400 amount_mismatch``)
    - 이벤트 종류가 기대하는 상태와 PG 조회 상태가 같아야 한다
      (아니면 ``409 webhook_status_mismatch``)
    """
    provider = verified.provider
    payment_id = str(event.get("payment_id") or "").strip()
    if payment_id != order.payment_id or verified.order_id != order.payment_id:
        raise PaymentProviderError(
            409,
            "order_mismatch",
            "웹훅 결제번호가 주문·PG 조회 결과와 달라요",
            {
                "provider": provider,
                "event_payment_id": payment_id or None,
                "order_id": order.payment_id,
                "verified_order_id": verified.order_id,
            },
        )
    event_amount = coerce_int(event.get("amount_krw"))
    if event_amount is not None and event_amount != order.amount_krw:
        raise PaymentProviderError(
            400,
            "amount_mismatch",
            "웹훅 금액이 우리 주문 금액과 달라요",
            {
                "provider": provider,
                "payment_id": order.payment_id,
                "expected_amount_krw": order.amount_krw,
                "webhook_amount_krw": event_amount,
            },
        )
    etype = str(event.get("type") or "").strip()
    allowed = PAYMENT_EVENT_STATUSES.get(etype)
    if allowed is not None and verified.status not in allowed:
        raise PaymentProviderError(
            409,
            "webhook_status_mismatch",
            (
                f"웹훅 이벤트({etype})와 PG 조회 상태"
                f"({verified.provider_status or verified.status})가 달라요"
            ),
            {
                "provider": provider,
                "event_type": etype,
                "allowed_statuses": sorted(allowed),
                "provider_status": verified.provider_status,
                "normalized_status": verified.status,
            },
        )
    return {
        "verified": True,
        "provider": provider,
        "event_id": event.get("event_id"),
        "event_type": etype,
        "payment_id": order.payment_id,
        "status": verified.status,
        "provider_status": verified.provider_status,
        "amount_krw": verified.amount_krw,
        "tx_id": verified.tx_id,
    }


def cross_check_webhook_with_provider(
    event: dict[str, Any], *, provider: PaymentProvider, order: StoredOrder
) -> PaymentStatus:
    """웹훅 → PG 결제 조회 API(``get_payment_status``) → 주문 순으로 삼중 대조한다."""
    status = provider.get_payment_status(order)
    verify_provider_payment(status, order)
    cross_check_webhook_event(event, status, order)
    return status


# ---------------------------------------------------------------- HTTP 공통


def provider_error_from_response(
    provider: str, http_status: int, payload: Any
) -> PaymentProviderError:
    data = payload if isinstance(payload, dict) else {}
    code = str(data.get("code") or data.get("type") or "").strip()
    message = str(data.get("message") or "").strip()
    extra = {
        "provider": provider,
        "provider_status": http_status,
        "provider_error_code": code or None,
        "provider_message": message or None,
    }
    if http_status == 409:
        return PaymentProviderError(
            409, "payment_provider_conflict", f"{provider} API가 요청 충돌을 반환했어요", extra
        )
    if http_status in (400, 404, 422):
        return PaymentProviderError(
            400,
            "payment_provider_rejected",
            f"{provider} API가 요청을 거절했어요: {code or message or http_status}",
            extra,
        )
    if http_status in (401, 403):
        return PaymentProviderError(
            502,
            "payment_provider_auth_failed",
            f"{provider} API 인증에 실패했어요(키·권한 확인 필요)",
            extra,
        )
    if http_status == 429:
        return PaymentProviderError(
            503, "payment_provider_rate_limited", f"{provider} API 호출 한도를 넘었어요", extra
        )
    return PaymentProviderError(
        502, "payment_provider_error", f"{provider} API 호출이 실패했어요({http_status})", extra
    )


def request_provider_json(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    provider: str,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """PG REST 호출 1건. 네트워크 오류·비정상 응답은 모두 ``PaymentProviderError``로 옮긴다."""
    try:
        response = client.request(method, url, headers=headers, json=json_body, timeout=timeout_s)
    except httpx.TimeoutException as e:
        raise PaymentProviderError(
            504,
            "payment_provider_timeout",
            f"{provider} API 응답이 시간 안에 오지 않았어요",
            {"provider": provider},
        ) from e
    except httpx.HTTPError as e:
        raise PaymentProviderError(
            502,
            "payment_provider_unreachable",
            f"{provider} API에 연결하지 못했어요",
            {"provider": provider},
        ) from e
    payload: Any = {}
    if response.content:
        try:
            payload = response.json()
        except ValueError:
            payload = {}
    if response.status_code >= 400:
        raise provider_error_from_response(provider, response.status_code, payload)
    if not isinstance(payload, dict):
        raise PaymentProviderError(
            502,
            "invalid_provider_response",
            f"{provider} API 응답이 JSON 객체가 아니에요",
            {"provider": provider, "provider_status": response.status_code},
        )
    return payload


# ---------------------------------------------------------------- 인터페이스


class PaymentProvider(ABC):
    """실제 PG 결제 어댑터 인터페이스. 모든 메서드는 동기이며 실패 시 PaymentProviderError."""

    name: str

    @abstractmethod
    def create_checkout(self, request: CheckoutRequest) -> CheckoutSession:
        """브라우저 결제창(SDK)에 넘길 checkout 값. 금액은 항상 저장된 주문 금액에서 온다."""

    @abstractmethod
    def confirm_payment(
        self,
        order: StoredOrder,
        *,
        payment_key: str | None = None,
        amount_krw: int | None = None,
        idempotency_key: str | None = None,
    ) -> PaymentStatus:
        """결제 승인을 PG에 확인하고 주문 금액·주문번호를 대조한 결과를 돌려준다."""

    @abstractmethod
    def cancel_payment(
        self,
        order: StoredOrder,
        *,
        tx_id: str | None = None,
        cancel_amount_krw: int | None = None,
        reason: str = "",
        idempotency_key: str | None = None,
    ) -> CancelResult:
        """전액(``cancel_amount_krw=None``)·부분 취소. PG 취소 결과를 주문과 대조한다."""

    @abstractmethod
    def get_payment_status(self, order: StoredOrder, *, tx_id: str | None = None) -> PaymentStatus:
        """PG 조회 API로 결제 상태를 읽어 주문과 대조한다(상태 변경 없음)."""


__all__ = [
    "CancelResult",
    "CheckoutRequest",
    "CheckoutSession",
    "NORMALIZED_STATUSES",
    "PAYMENT_EVENT_STATUSES",
    "PaymentProvider",
    "PaymentProviderError",
    "PaymentStatus",
    "STATUS_CANCELLED",
    "STATUS_FAILED",
    "STATUS_PAID",
    "STATUS_PARTIAL_CANCELLED",
    "STATUS_PENDING",
    "StoredOrder",
    "coerce_int",
    "cross_check_webhook_event",
    "cross_check_webhook_with_provider",
    "not_configured",
    "provider_error_from_response",
    "request_provider_json",
    "verify_provider_payment",
]
