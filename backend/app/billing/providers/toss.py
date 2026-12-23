"""토스페이먼츠 결제 어댑터 — REST v1 + V2 결제창 파라미터 빌더.

공식 문서 기준(2026-12-23 확인)
- 인증: ``Authorization: Basic base64(SECRET_KEY:)`` — 시크릿 키 뒤에 콜론을 붙여 base64
- 멱등키: 모든 POST에 ``Idempotency-Key`` 헤더(최대 300자, 15일 유효)
- 승인: ``POST /v1/payments/confirm`` body ``{paymentKey, orderId, amount}``
- 조회: ``GET /v1/payments/{paymentKey}`` 또는 ``GET /v1/payments/orders/{orderId}``
- 취소: ``POST /v1/payments/{paymentKey}/cancel`` body ``{cancelReason, cancelAmount?}``
  (``cancelAmount`` 생략 = 전액 취소)

안전 규칙
- 승인 전에 브라우저가 보낸 금액을 우리 주문 금액과 먼저 대조하고(다르면 400 amount_mismatch,
  PG 호출 없음), 승인 응답의 ``orderId``·``totalAmount``·``status``를 다시 대조한다.
- 재시도로 ``ALREADY_PROCESSED_PAYMENT``가 오면 결제 조회 API로 상태를 확인해 paid일 때만 통과한다.
- 시크릿 키가 비어 있으면 어댑터 생성 시 503 payment_provider_not_configured.
"""

from __future__ import annotations

import base64
from typing import Any
from urllib.parse import quote

import httpx

from app.billing.providers.base import (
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
    coerce_int,
    not_configured,
    request_provider_json,
    verify_provider_payment,
)

TOSS_API_BASE = "https://api.tosspayments.com"
TOSS_MAX_IDEMPOTENCY_KEY = 300

TOSS_STATUS_MAP: dict[str, str] = {
    "DONE": STATUS_PAID,
    "READY": STATUS_PENDING,
    "IN_PROGRESS": STATUS_PENDING,
    "WAITING_FOR_DEPOSIT": STATUS_PENDING,
    "CANCELED": STATUS_CANCELLED,
    "PARTIAL_CANCELED": STATUS_PARTIAL_CANCELLED,
    "ABORTED": STATUS_FAILED,
    "EXPIRED": STATUS_FAILED,
}

# 이미 승인된 결제를 다시 승인 요청했을 때 토스가 돌려주는 에러 코드
TOSS_ALREADY_PROCESSED = "ALREADY_PROCESSED_PAYMENT"


def toss_authorization_header(secret_key: str) -> str:
    """``Basic base64(SECRET_KEY:)`` — 콜론을 빠뜨리지 않는다."""
    token = base64.b64encode(f"{secret_key}:".encode()).decode("ascii")
    return f"Basic {token}"


class TossPaymentsProvider(PaymentProvider):
    name = "toss"

    def __init__(
        self,
        *,
        secret_key: str,
        client_key: str = "",
        http_client: httpx.Client | None = None,
        base_url: str = TOSS_API_BASE,
        timeout_s: float = 10.0,
    ) -> None:
        secret = (secret_key or "").strip()
        if not secret:
            raise not_configured(
                "toss",
                ["TOSS_PAYMENTS_SECRET_KEY"],
                "토스페이먼츠 시크릿 키(TOSS_PAYMENTS_SECRET_KEY)가 없어 결제를 처리할 수 없어요.",
            )
        self._secret_key = secret
        self.client_key = (client_key or "").strip()
        self._client = http_client
        self._base_url = base_url.rstrip("/")
        self._timeout_s = float(timeout_s)

    # ------------------------------------------------------------ 내부 도우미

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": toss_authorization_header(self._secret_key),
            "Content-Type": "application/json",
        }
        key = (idempotency_key or "").strip()
        if key:
            if len(key) > TOSS_MAX_IDEMPOTENCY_KEY:
                raise PaymentProviderError(
                    400,
                    "invalid_idempotency_key",
                    f"토스페이먼츠 멱등키는 {TOSS_MAX_IDEMPOTENCY_KEY}자 이하여야 해요",
                    {"provider": "toss"},
                )
            headers["Idempotency-Key"] = key
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        if self._client is not None:
            return request_provider_json(
                self._client,
                method,
                url,
                provider="toss",
                headers=headers,
                json_body=json_body,
                timeout_s=self._timeout_s,
            )
        with httpx.Client(timeout=self._timeout_s) as client:
            return request_provider_json(
                client,
                method,
                url,
                provider="toss",
                headers=headers,
                json_body=json_body,
                timeout_s=self._timeout_s,
            )

    def _parse_payment(self, payload: dict[str, Any]) -> PaymentStatus:
        raw_status = str(payload.get("status") or "").strip().upper()
        normalized = TOSS_STATUS_MAP.get(raw_status)
        if normalized is None:
            raise PaymentProviderError(
                502,
                "invalid_provider_response",
                f"토스페이먼츠 결제 상태를 해석할 수 없어요: {raw_status or '(없음)'}",
                {"provider": "toss", "provider_status": payload.get("status")},
            )
        return PaymentStatus(
            provider="toss",
            order_id=str(payload.get("orderId") or "").strip(),
            status=normalized,
            provider_status=raw_status,
            amount_krw=coerce_int(payload.get("totalAmount")),
            currency=str(payload.get("currency") or "").strip().upper() or None,
            tx_id=str(payload.get("paymentKey") or "").strip() or None,
            raw=payload,
        )

    # ------------------------------------------------------------ 인터페이스

    def create_checkout(self, request: CheckoutRequest) -> CheckoutSession:
        if not self.client_key:
            raise not_configured(
                "toss",
                ["TOSS_PAYMENTS_CLIENT_KEY"],
                "토스페이먼츠 클라이언트 키(TOSS_PAYMENTS_CLIENT_KEY)가 없어 "
                "결제창을 열 수 없어요.",
            )
        order = request.order
        if order.amount_krw <= 0:
            raise PaymentProviderError(
                422,
                "invalid_order_amount",
                "결제 금액은 1원 이상이어야 해요",
                {"provider": "toss", "payment_id": order.payment_id},
            )
        fields: dict[str, Any] = {
            "clientKey": self.client_key,
            "orderId": order.payment_id,
            "orderName": order.plan_name,
            "amount": {"currency": order.currency, "value": order.amount_krw},
            "successUrl": request.success_url,
            "failUrl": request.fail_url,
            "customerKey": (request.customer_key or "ANONYMOUS").strip() or "ANONYMOUS",
        }
        return CheckoutSession(
            provider="toss",
            order_id=order.payment_id,
            order_name=order.plan_name,
            amount_krw=order.amount_krw,
            currency=order.currency,
            client_fields=fields,
        )

    def confirm_payment(
        self,
        order: StoredOrder,
        *,
        payment_key: str | None = None,
        amount_krw: int | None = None,
        idempotency_key: str | None = None,
    ) -> PaymentStatus:
        key = (payment_key or "").strip()
        if not key:
            raise PaymentProviderError(
                422,
                "payment_key_required",
                "토스페이먼츠 승인에는 paymentKey가 필요해요",
                {"provider": "toss", "payment_id": order.payment_id},
            )
        if len(key) > 200:
            raise PaymentProviderError(
                400,
                "invalid_payment_key",
                "paymentKey는 200자 이하여야 해요",
                {"provider": "toss", "payment_id": order.payment_id},
            )
        # 브라우저가 보낸 금액을 먼저 우리 주문 금액과 대조한다(다르면 PG 호출 없이 거절).
        if amount_krw is not None and int(amount_krw) != order.amount_krw:
            raise PaymentProviderError(
                400,
                "amount_mismatch",
                "결제 금액이 주문 금액과 달라 승인하지 않아요",
                {
                    "provider": "toss",
                    "payment_id": order.payment_id,
                    "expected_amount_krw": order.amount_krw,
                    "received_amount_krw": int(amount_krw),
                },
            )
        body = {"paymentKey": key, "orderId": order.payment_id, "amount": order.amount_krw}
        try:
            payload = self._request(
                "POST",
                "/v1/payments/confirm",
                headers=self._headers(idempotency_key or f"confirm-{order.payment_id}"),
                json_body=body,
            )
        except PaymentProviderError as e:
            if e.extra.get("provider_error_code") == TOSS_ALREADY_PROCESSED:
                status = self.get_payment_status(order, tx_id=key)
                return verify_provider_payment(status, order, require_status=STATUS_PAID)
            raise
        result = self._parse_payment(payload)
        return verify_provider_payment(result, order, require_status=STATUS_PAID)

    def get_payment_status(self, order: StoredOrder, *, tx_id: str | None = None) -> PaymentStatus:
        key = (tx_id or "").strip()
        if key:
            path = f"/v1/payments/{quote(key, safe='')}"
        else:
            path = f"/v1/payments/orders/{quote(order.payment_id, safe='')}"
        payload = self._request("GET", path, headers=self._headers())
        result = self._parse_payment(payload)
        return verify_provider_payment(result, order)

    def cancel_payment(
        self,
        order: StoredOrder,
        *,
        tx_id: str | None = None,
        cancel_amount_krw: int | None = None,
        reason: str = "",
        idempotency_key: str | None = None,
    ) -> CancelResult:
        key = (tx_id or "").strip()
        if not key:
            raise PaymentProviderError(
                422,
                "payment_key_required",
                "토스페이먼츠 취소에는 결제의 paymentKey(pg_tx_id)가 필요해요",
                {"provider": "toss", "payment_id": order.payment_id},
            )
        reason_text = (reason or "").strip()
        if not reason_text:
            raise PaymentProviderError(
                422, "cancel_reason_required", "취소 사유가 필요해요", {"provider": "toss"}
            )
        if len(reason_text) > 200:
            raise PaymentProviderError(
                400,
                "invalid_cancel_reason",
                "취소 사유는 200자 이하여야 해요",
                {"provider": "toss"},
            )
        if cancel_amount_krw is not None:
            amount = int(cancel_amount_krw)
            if amount <= 0 or amount > order.amount_krw:
                raise PaymentProviderError(
                    400,
                    "invalid_cancel_amount",
                    f"취소 금액은 1원 이상, 결제 금액 {order.amount_krw:,}원 이하여야 해요",
                    {
                        "provider": "toss",
                        "payment_id": order.payment_id,
                        "expected_amount_krw": order.amount_krw,
                        "received_amount_krw": amount,
                    },
                )
        body: dict[str, Any] = {"cancelReason": reason_text}
        if cancel_amount_krw is not None:
            body["cancelAmount"] = int(cancel_amount_krw)
        idem = idempotency_key or (
            f"cancel-{order.payment_id}-"
            f"{int(cancel_amount_krw) if cancel_amount_krw is not None else 'full'}"
        )
        payload = self._request(
            "POST",
            f"/v1/payments/{quote(key, safe='')}/cancel",
            headers=self._headers(idem),
            json_body=body,
        )
        status = self._parse_payment(payload)
        verify_provider_payment(status, order)
        if status.status not in (STATUS_CANCELLED, STATUS_PARTIAL_CANCELLED):
            raise PaymentProviderError(
                409,
                "payment_cancel_not_confirmed",
                f"토스페이먼츠 취소가 확인되지 않았어요: {status.provider_status}",
                {
                    "provider": "toss",
                    "payment_id": order.payment_id,
                    "provider_status": status.provider_status,
                },
            )
        cancels = payload.get("cancels")
        cancel_amount: int | None = None
        cancellation_id: str | None = None
        if isinstance(cancels, list) and cancels and isinstance(cancels[-1], dict):
            latest = cancels[-1]
            cancel_amount = coerce_int(latest.get("cancelAmount"))
            cancellation_id = str(latest.get("transactionKey") or "").strip() or None
        if (
            cancel_amount_krw is not None
            and cancel_amount is not None
            and cancel_amount != int(cancel_amount_krw)
        ):
            raise PaymentProviderError(
                400,
                "amount_mismatch",
                "토스페이먼츠 취소 금액이 요청 금액과 달라요",
                {
                    "provider": "toss",
                    "payment_id": order.payment_id,
                    "expected_amount_krw": int(cancel_amount_krw),
                    "received_amount_krw": cancel_amount,
                },
            )
        if cancel_amount is None:
            cancel_amount = (
                int(cancel_amount_krw)
                if cancel_amount_krw is not None
                else (order.amount_krw if status.status == STATUS_CANCELLED else None)
            )
        if cancel_amount is None:
            raise PaymentProviderError(
                502,
                "invalid_provider_response",
                "토스페이먼츠 취소 응답에서 취소 금액을 읽을 수 없어요",
                {"provider": "toss", "payment_id": order.payment_id},
            )
        return CancelResult(
            provider="toss",
            order_id=order.payment_id,
            status=status.status,
            provider_status=status.provider_status,
            cancelled_amount_krw=int(cancel_amount),
            tx_id=status.tx_id or key,
            cancellation_id=cancellation_id,
            raw=payload,
        )


__all__ = [
    "TOSS_ALREADY_PROCESSED",
    "TOSS_API_BASE",
    "TOSS_STATUS_MAP",
    "TossPaymentsProvider",
    "toss_authorization_header",
]
