"""포트원 V2 결제 어댑터 — REST API + V2 브라우저 SDK 파라미터 빌더.

공식 문서 기준(2026-12-23 확인)
- 호스트: ``https://api.portone.io``
- 인증: ``Authorization: PortOne <V2 API Secret>``
- 멱등키: POST 등 변경 요청에 ``Idempotency-Key: "<16~256자 ASCII>"`` (RFC 8941 쌍따옴표, 3시간)
- 결제 단건 조회: ``GET /payments/{paymentId}`` — ``id``(우리 paymentId) · ``status`` ·
  ``amount.total`` · ``currency`` · ``transactionId``
- 결제 취소: ``POST /payments/{paymentId}/cancel`` body ``{reason, amount?}``
  → ``{cancellation: {status: SUCCEEDED|REQUESTED|FAILED, id, totalAmount, ...}}``
- 브라우저 결제창: ``PortOne.requestPayment({storeId, channelKey, paymentId, orderName,
  totalAmount, currency, payMethod})`` — 서버는 파라미터만 만들고 시크릿 키는 넘기지 않는다.

안전 규칙
- 포트원 V2에는 별도 승인(confirm) API가 없으므로, 승인 확인은 결제 단건 조회로 한다:
  ``status == "PAID"``, ``amount.total == 주문 금액``, ``id == 주문 payment_id``.
- API Secret이 비어 있으면 어댑터 생성 시 503 payment_provider_not_configured.
"""

from __future__ import annotations

import hashlib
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

PORTONE_API_BASE = "https://api.portone.io"
PORTONE_IDEMPOTENCY_MIN = 16
PORTONE_IDEMPOTENCY_MAX = 256

PORTONE_STATUS_MAP: dict[str, str] = {
    "PAID": STATUS_PAID,
    "READY": STATUS_PENDING,
    "PENDING": STATUS_PENDING,
    "VIRTUAL_ACCOUNT_ISSUED": STATUS_PENDING,
    "CANCELLED": STATUS_CANCELLED,
    "PARTIAL_CANCELLED": STATUS_PARTIAL_CANCELLED,
    "FAILED": STATUS_FAILED,
}


def portone_idempotency_header(value: str) -> str:
    """RFC 8941 문자열(쌍따옴표)로 감싼다. 16~256자 밖이면 SHA-256 hex(64자)로 바꾼다."""
    text = (value or "").strip()
    if not (PORTONE_IDEMPOTENCY_MIN <= len(text) <= PORTONE_IDEMPOTENCY_MAX):
        text = hashlib.sha256(text.encode()).hexdigest()
    return f'"{text}"'


class PortOneV2Provider(PaymentProvider):
    name = "portone"

    def __init__(
        self,
        *,
        api_secret: str,
        store_id: str = "",
        channel_key: str = "",
        http_client: httpx.Client | None = None,
        base_url: str = PORTONE_API_BASE,
        timeout_s: float = 10.0,
    ) -> None:
        secret = (api_secret or "").strip()
        if not secret:
            raise not_configured(
                "portone",
                ["PORTONE_API_SECRET"],
                "포트원 API Secret(PORTONE_API_SECRET)이 없어 결제를 처리할 수 없어요.",
            )
        self._api_secret = secret
        self.store_id = (store_id or "").strip()
        self.channel_key = (channel_key or "").strip()
        self._client = http_client
        self._base_url = base_url.rstrip("/")
        self._timeout_s = float(timeout_s)

    # ------------------------------------------------------------ 내부 도우미

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"PortOne {self._api_secret}",
            "Content-Type": "application/json",
        }
        key = (idempotency_key or "").strip()
        if key:
            headers["Idempotency-Key"] = portone_idempotency_header(key)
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
                provider="portone",
                headers=headers,
                json_body=json_body,
                timeout_s=self._timeout_s,
            )
        with httpx.Client(timeout=self._timeout_s) as client:
            return request_provider_json(
                client,
                method,
                url,
                provider="portone",
                headers=headers,
                json_body=json_body,
                timeout_s=self._timeout_s,
            )

    def _parse_payment(self, payload: dict[str, Any]) -> PaymentStatus:
        raw_status = str(payload.get("status") or "").strip().upper()
        normalized = PORTONE_STATUS_MAP.get(raw_status)
        if normalized is None:
            raise PaymentProviderError(
                502,
                "invalid_provider_response",
                f"포트원 결제 상태를 해석할 수 없어요: {raw_status or '(없음)'}",
                {"provider": "portone", "provider_status": payload.get("status")},
            )
        amount_obj = payload.get("amount")
        total = (
            coerce_int(amount_obj.get("total"))
            if isinstance(amount_obj, dict)
            else coerce_int(payload.get("totalAmount"))
        )
        return PaymentStatus(
            provider="portone",
            order_id=str(payload.get("id") or "").strip(),
            status=normalized,
            provider_status=raw_status,
            amount_krw=total,
            currency=str(payload.get("currency") or "").strip().upper() or None,
            tx_id=str(payload.get("transactionId") or "").strip() or None,
            raw=payload,
        )

    # ------------------------------------------------------------ 인터페이스

    def create_checkout(self, request: CheckoutRequest) -> CheckoutSession:
        missing = [
            env
            for env, value in (
                ("PORTONE_STORE_ID", self.store_id),
                ("PORTONE_CHANNEL_KEY", self.channel_key),
            )
            if not value
        ]
        if missing:
            raise not_configured(
                "portone",
                missing,
                "포트원 storeId·channelKey가 없어 결제창을 열 수 없어요.",
            )
        order = request.order
        if order.amount_krw <= 0:
            raise PaymentProviderError(
                422,
                "invalid_order_amount",
                "결제 금액은 1원 이상이어야 해요",
                {"provider": "portone", "payment_id": order.payment_id},
            )
        fields: dict[str, Any] = {
            "storeId": self.store_id,
            "channelKey": self.channel_key,
            "paymentId": order.payment_id,
            "orderName": order.plan_name,
            "totalAmount": order.amount_krw,
            "currency": order.currency,
            "payMethod": "CARD",
        }
        # 브라우저 결제창이 끝나고 돌아갈 주소(성공·실패 공통). 비어 있으면 SDK 응답 방식을 쓴다.
        if request.success_url:
            fields["redirectUrl"] = request.success_url
        return CheckoutSession(
            provider="portone",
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
        # payment_key·idempotency_key는 인터페이스 호환용(포트원은 paymentId로 조회한다).
        if amount_krw is not None and int(amount_krw) != order.amount_krw:
            raise PaymentProviderError(
                400,
                "amount_mismatch",
                "결제 금액이 주문 금액과 달라 승인하지 않아요",
                {
                    "provider": "portone",
                    "payment_id": order.payment_id,
                    "expected_amount_krw": order.amount_krw,
                    "received_amount_krw": int(amount_krw),
                },
            )
        status = self.get_payment_status(order)
        return verify_provider_payment(status, order, require_status=STATUS_PAID)

    def get_payment_status(self, order: StoredOrder, *, tx_id: str | None = None) -> PaymentStatus:
        payload = self._request(
            "GET",
            f"/payments/{quote(order.payment_id, safe='')}",
            headers=self._headers(),
        )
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
        reason_text = (reason or "").strip()
        if not reason_text:
            raise PaymentProviderError(
                422, "cancel_reason_required", "취소 사유가 필요해요", {"provider": "portone"}
            )
        if cancel_amount_krw is not None:
            amount = int(cancel_amount_krw)
            if amount <= 0 or amount > order.amount_krw:
                raise PaymentProviderError(
                    400,
                    "invalid_cancel_amount",
                    f"취소 금액은 1원 이상, 결제 금액 {order.amount_krw:,}원 이하여야 해요",
                    {
                        "provider": "portone",
                        "payment_id": order.payment_id,
                        "expected_amount_krw": order.amount_krw,
                        "received_amount_krw": amount,
                    },
                )
        body: dict[str, Any] = {"reason": reason_text}
        if cancel_amount_krw is not None:
            body["amount"] = int(cancel_amount_krw)
        idem = idempotency_key or (
            f"cancel-{order.payment_id}-"
            f"{int(cancel_amount_krw) if cancel_amount_krw is not None else 'full'}"
        )
        payload = self._request(
            "POST",
            f"/payments/{quote(order.payment_id, safe='')}/cancel",
            headers=self._headers(idem),
            json_body=body,
        )
        cancellation = payload.get("cancellation")
        if not isinstance(cancellation, dict):
            raise PaymentProviderError(
                502,
                "invalid_provider_response",
                "포트원 취소 응답에 cancellation 객체가 없어요",
                {"provider": "portone", "payment_id": order.payment_id},
            )
        raw_status = str(cancellation.get("status") or "").strip().upper()
        if raw_status == "FAILED":
            raise PaymentProviderError(
                409,
                "payment_cancel_failed",
                "포트원 결제 취소가 실패했어요",
                {
                    "provider": "portone",
                    "payment_id": order.payment_id,
                    "provider_status": "FAILED",
                },
            )
        if raw_status == "REQUESTED":
            raise PaymentProviderError(
                409,
                "payment_cancel_pending",
                "포트원 결제 취소가 아직 처리 중이에요. 처리 완료 뒤에 다시 확인해 주세요",
                {
                    "provider": "portone",
                    "payment_id": order.payment_id,
                    "provider_status": "REQUESTED",
                    "cancellation_id": cancellation.get("id"),
                },
            )
        if raw_status != "SUCCEEDED":
            raise PaymentProviderError(
                502,
                "invalid_provider_response",
                f"포트원 취소 상태를 해석할 수 없어요: {raw_status or '(없음)'}",
                {"provider": "portone", "provider_status": cancellation.get("status")},
            )
        cancelled = coerce_int(cancellation.get("totalAmount"))
        if cancelled is None:
            raise PaymentProviderError(
                502,
                "invalid_provider_response",
                "포트원 취소 응답에서 취소 금액을 읽을 수 없어요",
                {"provider": "portone", "payment_id": order.payment_id},
            )
        if cancel_amount_krw is not None and cancelled != int(cancel_amount_krw):
            raise PaymentProviderError(
                400,
                "amount_mismatch",
                "포트원 취소 금액이 요청 금액과 달라요",
                {
                    "provider": "portone",
                    "payment_id": order.payment_id,
                    "expected_amount_krw": int(cancel_amount_krw),
                    "received_amount_krw": cancelled,
                },
            )
        if cancelled <= 0 or cancelled > order.amount_krw:
            raise PaymentProviderError(
                400,
                "amount_mismatch",
                "포트원 취소 금액이 결제 금액 범위를 벗어났어요",
                {
                    "provider": "portone",
                    "payment_id": order.payment_id,
                    "expected_amount_krw": order.amount_krw,
                    "received_amount_krw": cancelled,
                },
            )
        normalized = STATUS_CANCELLED if cancelled == order.amount_krw else STATUS_PARTIAL_CANCELLED
        cancellation_id = str(cancellation.get("id") or "").strip() or None
        return CancelResult(
            provider="portone",
            order_id=order.payment_id,
            status=normalized,
            provider_status=raw_status,
            cancelled_amount_krw=cancelled,
            tx_id=str(payload.get("transactionId") or "").strip() or None,
            cancellation_id=cancellation_id,
            raw=payload,
        )


__all__ = [
    "PORTONE_API_BASE",
    "PORTONE_STATUS_MAP",
    "PortOneV2Provider",
    "portone_idempotency_header",
]
