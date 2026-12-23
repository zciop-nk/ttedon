"""실제 PG 결제 어댑터(토스페이먼츠 REST v1 · 포트원 V2) 단위·API 테스트.

실제 PG 서버 호출은 0건이다. 모든 HTTP는 ``httpx.MockTransport``로 가로채고,
키가 없거나 설정이 꺼져 있으면 503 payment_provider_not_configured로 실패 닫힘을 확인한다.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.billing.providers import (
    CheckoutRequest,
    PaymentProviderError,
    PaymentStatus,
    PortOneV2Provider,
    StoredOrder,
    TossPaymentsProvider,
    cross_check_webhook_event,
    cross_check_webhook_with_provider,
    portone_idempotency_header,
    provider_readiness,
    toss_authorization_header,
    verify_provider_payment,
)
from app.billing.store import BillingRegistry
from app.config import get_settings
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"

TOSS_SECRET = "test_sk_unit_test_secret"
TOSS_CLIENT = "test_ck_unit_test_client"
PORTONE_SECRET = "portone-v2-api-secret-unit"
PORTONE_STORE = "store-unit-0001"
PORTONE_CHANNEL = "channel-key-unit-0001"
TOSS_WEBHOOK_SECRET = "toss-webhook-secret-unit"
PORTONE_WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"portone-webhook-unit-key").decode()


def _order(pid: str = "pay-abc123", amount: int = 2900) -> StoredOrder:
    return StoredOrder(
        payment_id=pid, plan_id="report_single", plan_name="단건 안심 리포트", amount_krw=amount
    )


def _status(**kw) -> PaymentStatus:
    base = {
        "provider": "toss",
        "order_id": "pay-abc123",
        "status": "paid",
        "provider_status": "DONE",
        "amount_krw": 2900,
        "currency": "KRW",
        "tx_id": "pk_1",
        "raw": {},
    }
    base.update(kw)
    return PaymentStatus(**base)


# ---------------------------------------------------------------- 공통 계약 단위 테스트


def test_toss_authorization_header_is_basic_with_trailing_colon():
    header = toss_authorization_header("test_sk_abc")
    assert header.startswith("Basic ")
    decoded = base64.b64decode(header[len("Basic ") :]).decode()
    assert decoded == "test_sk_abc:"


def test_portone_idempotency_header_quotes_and_hashes_short_values():
    assert portone_idempotency_header("confirm-pay-abcdef123456") == '"confirm-pay-abcdef123456"'
    short = portone_idempotency_header("short")
    assert short.startswith('"') and short.endswith('"')
    assert len(short) == 66  # SHA-256 hex 64자 + 쌍따옴표 2
    assert short == portone_idempotency_header("short")
    assert short != portone_idempotency_header("short2")
    long_key = "x" * 300
    assert len(portone_idempotency_header(long_key)) == 66


def test_verify_provider_payment_rejects_order_amount_and_status_mismatch():
    order = _order()
    assert verify_provider_payment(_status(), order).status == "paid"

    with pytest.raises(PaymentProviderError) as e:
        verify_provider_payment(_status(order_id="pay-other"), order)
    assert e.value.status == 409 and e.value.code == "order_mismatch"

    with pytest.raises(PaymentProviderError) as e:
        verify_provider_payment(_status(amount_krw=100), order)
    assert e.value.status == 400 and e.value.code == "amount_mismatch"
    assert e.value.extra["expected_amount_krw"] == 2900
    assert e.value.extra["received_amount_krw"] == 100

    with pytest.raises(PaymentProviderError) as e:
        verify_provider_payment(_status(amount_krw=None), order)
    assert e.value.status == 400 and e.value.code == "amount_mismatch"

    with pytest.raises(PaymentProviderError) as e:
        verify_provider_payment(_status(currency="USD"), order)
    assert e.value.status == 400 and e.value.code == "amount_mismatch"

    with pytest.raises(PaymentProviderError) as e:
        verify_provider_payment(
            _status(status="pending", provider_status="READY"), order, require_status="paid"
        )
    assert e.value.status == 409 and e.value.code == "payment_not_approved"


def test_cross_check_webhook_event_checks_payment_id_amount_and_status():
    order = _order()
    verified = _status()
    event = {
        "event_id": "toss:e1",
        "type": "payment.approved",
        "payment_id": "pay-abc123",
        "amount_krw": 2900,
    }
    out = cross_check_webhook_event(event, verified, order)
    assert out["verified"] is True and out["status"] == "paid" and out["amount_krw"] == 2900

    with pytest.raises(PaymentProviderError) as e:
        cross_check_webhook_event({**event, "payment_id": "pay-other"}, verified, order)
    assert e.value.status == 409 and e.value.code == "order_mismatch"

    with pytest.raises(PaymentProviderError) as e:
        cross_check_webhook_event({**event, "amount_krw": 100}, verified, order)
    assert e.value.status == 400 and e.value.code == "amount_mismatch"

    # 이벤트는 승인인데 PG 조회는 실패 → 409
    with pytest.raises(PaymentProviderError) as e:
        cross_check_webhook_event(event, _status(status="failed", provider_status="ABORTED"), order)
    assert e.value.status == 409 and e.value.code == "webhook_status_mismatch"


def test_cross_check_webhook_with_provider_uses_mock_transport():
    order = _order()
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "paymentKey": "pk_webhook",
                "orderId": order.payment_id,
                "status": "DONE",
                "totalAmount": order.amount_krw,
                "currency": "KRW",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=client)
    event = {
        "event_id": "toss:e2",
        "type": "payment.approved",
        "payment_id": order.payment_id,
        "amount_krw": order.amount_krw,
    }
    verified = cross_check_webhook_with_provider(event, provider=provider, order=order)
    assert verified.status == "paid" and verified.tx_id == "pk_webhook"
    assert len(seen) == 1 and seen[0].url.path == f"/v1/payments/orders/{order.payment_id}"
    assert seen[0].headers["authorization"] == toss_authorization_header(TOSS_SECRET)

    # PG 조회 금액이 다르면 400으로 거절
    bad_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                json={
                    "paymentKey": "pk_webhook",
                    "orderId": order.payment_id,
                    "status": "DONE",
                    "totalAmount": 100,
                    "currency": "KRW",
                },
            )
        )
    )
    bad_provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=bad_client)
    with pytest.raises(PaymentProviderError) as e:
        cross_check_webhook_with_provider(event, provider=bad_provider, order=order)
    assert e.value.status == 400 and e.value.code == "amount_mismatch"


def test_provider_readiness_reports_missing_env_without_leaking_values():
    class FakeSettings:
        billing_provider = "toss"
        toss_payments_secret_key = ""
        toss_payments_client_key = "test_ck_visible"
        portone_api_secret = ""
        portone_store_id = ""
        portone_channel_key = ""

    ready = provider_readiness(FakeSettings())
    assert ready["billing_provider"] == "toss"
    assert ready["provider_configured"] is False and ready["rest_configured"] is False
    assert ready["missing_env"] == ["TOSS_PAYMENTS_SECRET_KEY"]
    assert "test_ck_visible" not in json.dumps(ready)


# ---------------------------------------------------------------- 토스페이먼츠 어댑터


def test_toss_provider_requires_secret_key():
    with pytest.raises(PaymentProviderError) as e:
        TossPaymentsProvider(secret_key="")
    assert e.value.status == 503 and e.value.code == "payment_provider_not_configured"
    assert e.value.extra["missing_env"] == ["TOSS_PAYMENTS_SECRET_KEY"]


def test_toss_create_checkout_builder_and_missing_client_key():
    provider = TossPaymentsProvider(secret_key=TOSS_SECRET, client_key=TOSS_CLIENT)
    session = provider.create_checkout(
        CheckoutRequest(
            order=_order(),
            success_url="https://ttedon.example/check/success",
            fail_url="https://ttedon.example/check/fail",
            customer_key="cust-uuid-1",
        )
    )
    data = session.to_dict()
    fields = data["client_fields"]
    assert data["provider"] == "toss" and data["order_id"] == "pay-abc123"
    assert data["amount_krw"] == 2900 and data["currency"] == "KRW"
    assert fields == {
        "clientKey": TOSS_CLIENT,
        "orderId": "pay-abc123",
        "orderName": "단건 안심 리포트",
        "amount": {"currency": "KRW", "value": 2900},
        "successUrl": "https://ttedon.example/check/success",
        "failUrl": "https://ttedon.example/check/fail",
        "customerKey": "cust-uuid-1",
    }
    assert TOSS_SECRET not in json.dumps(data)

    with pytest.raises(PaymentProviderError) as e:
        TossPaymentsProvider(secret_key=TOSS_SECRET, client_key="").create_checkout(
            CheckoutRequest(order=_order())
        )
    assert e.value.status == 503 and e.value.code == "payment_provider_not_configured"
    assert e.value.extra["missing_env"] == ["TOSS_PAYMENTS_CLIENT_KEY"]


def test_toss_confirm_success_builds_request_with_basic_auth_and_idempotency_key():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        body = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={
                "paymentKey": body["paymentKey"],
                "orderId": body["orderId"],
                "status": "DONE",
                "totalAmount": body["amount"],
                "currency": "KRW",
                "method": "카드",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=client)
    result = provider.confirm_payment(
        _order(), payment_key="pk_confirm_1", amount_krw=2900, idempotency_key="idem-confirm-1"
    )
    assert result.status == "paid" and result.provider_status == "DONE"
    assert result.tx_id == "pk_confirm_1" and result.amount_krw == 2900
    assert len(calls) == 1
    req = calls[0]
    assert req.method == "POST"
    assert str(req.url) == "https://api.tosspayments.com/v1/payments/confirm"
    assert req.headers["authorization"] == toss_authorization_header(TOSS_SECRET)
    assert req.headers["idempotency-key"] == "idem-confirm-1"
    assert json.loads(req.content.decode()) == {
        "paymentKey": "pk_confirm_1",
        "orderId": "pay-abc123",
        "amount": 2900,
    }


def test_toss_confirm_rejects_client_amount_mismatch_without_http_call():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        calls.append(request)
        return httpx.Response(500, json={"code": "SHOULD_NOT_HAPPEN"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=client)
    with pytest.raises(PaymentProviderError) as e:
        provider.confirm_payment(_order(), payment_key="pk_1", amount_krw=100)
    assert e.value.status == 400 and e.value.code == "amount_mismatch"
    assert e.value.extra["expected_amount_krw"] == 2900
    assert calls == []

    with pytest.raises(PaymentProviderError) as e:
        provider.confirm_payment(_order(), payment_key=None, amount_krw=2900)
    assert e.value.status == 422 and e.value.code == "payment_key_required"
    assert calls == []


@pytest.mark.parametrize(
    ("response_body", "expected_status", "expected_code"),
    [
        (
            {"paymentKey": "pk_1", "orderId": "pay-abc123", "status": "DONE", "totalAmount": 100},
            400,
            "amount_mismatch",
        ),
        (
            {"paymentKey": "pk_1", "orderId": "pay-other", "status": "DONE", "totalAmount": 2900},
            409,
            "order_mismatch",
        ),
        (
            {"paymentKey": "pk_1", "orderId": "pay-abc123", "status": "READY", "totalAmount": 2900},
            409,
            "payment_not_approved",
        ),
    ],
)
def test_toss_confirm_rejects_mismatched_pg_response(response_body, expected_status, expected_code):
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=response_body))
    )
    provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=client)
    with pytest.raises(PaymentProviderError) as e:
        provider.confirm_payment(_order(), payment_key="pk_1")
    assert e.value.status == expected_status and e.value.code == expected_code


def test_toss_confirm_idempotent_when_pg_says_already_processed():
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.method == "POST":
            return httpx.Response(
                400,
                json={"code": "ALREADY_PROCESSED_PAYMENT", "message": "이미 처리된 결제 입니다."},
            )
        return httpx.Response(
            200,
            json={
                "paymentKey": "pk_1",
                "orderId": "pay-abc123",
                "status": "DONE",
                "totalAmount": 2900,
                "currency": "KRW",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=client)
    result = provider.confirm_payment(_order(), payment_key="pk_1")
    assert result.status == "paid" and result.tx_id == "pk_1"
    assert seen_paths == ["/v1/payments/confirm", "/v1/payments/pk_1"]


def test_toss_provider_error_mapping_and_idempotency_key_length():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": "INVALID_PAYMENT_KEY", "message": "bad key"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=client)
    with pytest.raises(PaymentProviderError) as e:
        provider.confirm_payment(_order(), payment_key="pk_1")
    assert e.value.status == 400 and e.value.code == "payment_provider_rejected"
    assert e.value.extra["provider_error_code"] == "INVALID_PAYMENT_KEY"

    with pytest.raises(PaymentProviderError) as e:
        provider.confirm_payment(_order(), payment_key="pk_1", idempotency_key="x" * 301)
    assert e.value.status == 400 and e.value.code == "invalid_idempotency_key"

    timeout_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=r))
        )
    )
    timeout_provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=timeout_client)
    with pytest.raises(PaymentProviderError) as e:
        timeout_provider.confirm_payment(_order(), payment_key="pk_1")
    assert e.value.status == 504 and e.value.code == "payment_provider_timeout"


def test_toss_cancel_full_and_partial_verify_amounts():
    received: list[tuple[str, dict | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else None
        received.append((request.url.path, body, request.headers.get("idempotency-key")))
        if body and "cancelAmount" in body:
            cancel_amount = body["cancelAmount"]
            status = "PARTIAL_CANCELED" if cancel_amount < 2900 else "CANCELED"
            return httpx.Response(
                200,
                json={
                    "paymentKey": "pk_1",
                    "orderId": "pay-abc123",
                    "status": status,
                    "totalAmount": 2900,
                    "currency": "KRW",
                    "cancels": [{"cancelAmount": cancel_amount, "transactionKey": "tx-c1"}],
                },
            )
        return httpx.Response(
            200,
            json={
                "paymentKey": "pk_1",
                "orderId": "pay-abc123",
                "status": "CANCELED",
                "totalAmount": 2900,
                "currency": "KRW",
                "cancels": [{"cancelAmount": 2900, "transactionKey": "tx-c0"}],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=client)

    full = provider.cancel_payment(_order(), tx_id="pk_1", reason="사용자 요청")
    assert full.status == "cancelled" and full.cancelled_amount_krw == 2900
    assert full.cancellation_id == "tx-c0"
    path, body, idem = received[0]
    assert path == "/v1/payments/pk_1/cancel" and body == {"cancelReason": "사용자 요청"}
    assert idem == "cancel-pay-abc123-full"

    partial = provider.cancel_payment(_order(), tx_id="pk_1", cancel_amount_krw=1000, reason="부분")
    assert partial.status == "partial_cancelled" and partial.cancelled_amount_krw == 1000
    assert partial.cancellation_id == "tx-c1"
    assert received[1][1] == {"cancelReason": "부분", "cancelAmount": 1000}

    # 금액 범위 밖 · 사유 없음 → PG 호출 없이 거절
    with pytest.raises(PaymentProviderError) as e:
        provider.cancel_payment(_order(), tx_id="pk_1", cancel_amount_krw=5000, reason="x")
    assert e.value.status == 400 and e.value.code == "invalid_cancel_amount"
    with pytest.raises(PaymentProviderError) as e:
        provider.cancel_payment(_order(), tx_id="pk_1", reason="")
    assert e.value.status == 422 and e.value.code == "cancel_reason_required"
    with pytest.raises(PaymentProviderError) as e:
        provider.cancel_payment(_order(), tx_id=None, reason="사유")
    assert e.value.status == 422 and e.value.code == "payment_key_required"


def test_toss_cancel_rejects_response_amount_mismatch():
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                json={
                    "paymentKey": "pk_1",
                    "orderId": "pay-abc123",
                    "status": "PARTIAL_CANCELED",
                    "totalAmount": 2900,
                    "currency": "KRW",
                    "cancels": [{"cancelAmount": 500, "transactionKey": "tx-x"}],
                },
            )
        )
    )
    provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=client)
    with pytest.raises(PaymentProviderError) as e:
        provider.cancel_payment(_order(), tx_id="pk_1", cancel_amount_krw=1000, reason="부분")
    assert e.value.status == 400 and e.value.code == "amount_mismatch"


def test_toss_get_payment_status_by_payment_key_or_order_id():
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "paymentKey": "pk_1",
                "orderId": "pay-abc123",
                "status": "DONE",
                "totalAmount": 2900,
                "currency": "KRW",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = TossPaymentsProvider(secret_key=TOSS_SECRET, http_client=client)
    by_key = provider.get_payment_status(_order(), tx_id="pk_1")
    by_order = provider.get_payment_status(_order())
    assert by_key.status == "paid" and by_order.status == "paid"
    assert paths == ["/v1/payments/pk_1", "/v1/payments/orders/pay-abc123"]


# ---------------------------------------------------------------- 포트원 V2 어댑터


def test_portone_provider_requires_api_secret():
    with pytest.raises(PaymentProviderError) as e:
        PortOneV2Provider(api_secret="")
    assert e.value.status == 503 and e.value.code == "payment_provider_not_configured"
    assert e.value.extra["missing_env"] == ["PORTONE_API_SECRET"]


def test_portone_create_checkout_builder_and_missing_store_channel():
    provider = PortOneV2Provider(
        api_secret=PORTONE_SECRET, store_id=PORTONE_STORE, channel_key=PORTONE_CHANNEL
    )
    session = provider.create_checkout(CheckoutRequest(order=_order()))
    data = session.to_dict()
    assert data["provider"] == "portone" and data["amount_krw"] == 2900
    assert data["client_fields"] == {
        "storeId": PORTONE_STORE,
        "channelKey": PORTONE_CHANNEL,
        "paymentId": "pay-abc123",
        "orderName": "단건 안심 리포트",
        "totalAmount": 2900,
        "currency": "KRW",
        "payMethod": "CARD",
    }
    assert PORTONE_SECRET not in json.dumps(data)

    with pytest.raises(PaymentProviderError) as e:
        PortOneV2Provider(api_secret=PORTONE_SECRET).create_checkout(
            CheckoutRequest(order=_order())
        )
    assert e.value.status == 503 and e.value.code == "payment_provider_not_configured"
    assert e.value.extra["missing_env"] == ["PORTONE_STORE_ID", "PORTONE_CHANNEL_KEY"]


def test_portone_confirm_reads_payment_with_api_secret_header_and_verifies_amount():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "status": "PAID",
                "id": "pay-abc123",
                "transactionId": "tx-p1",
                "amount": {"total": 2900},
                "currency": "KRW",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = PortOneV2Provider(api_secret=PORTONE_SECRET, http_client=client)
    result = provider.confirm_payment(_order(), amount_krw=2900)
    assert result.status == "paid" and result.tx_id == "tx-p1" and result.amount_krw == 2900
    assert len(calls) == 1
    req = calls[0]
    assert req.method == "GET" and req.url.path == "/payments/pay-abc123"
    assert req.headers["authorization"] == f"PortOne {PORTONE_SECRET}"

    # 브라우저 금액이 다르면 HTTP 호출 없이 400
    with pytest.raises(PaymentProviderError) as e:
        provider.confirm_payment(_order(), amount_krw=100)
    assert e.value.status == 400 and e.value.code == "amount_mismatch"
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("body", "expected_status", "expected_code"),
    [
        (
            {"status": "PAID", "id": "pay-abc123", "amount": {"total": 100}, "currency": "KRW"},
            400,
            "amount_mismatch",
        ),
        (
            {"status": "PAID", "id": "pay-other", "amount": {"total": 2900}, "currency": "KRW"},
            409,
            "order_mismatch",
        ),
        (
            {"status": "READY", "id": "pay-abc123", "amount": {"total": 2900}, "currency": "KRW"},
            409,
            "payment_not_approved",
        ),
    ],
)
def test_portone_confirm_rejects_mismatched_payment(body, expected_status, expected_code):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    provider = PortOneV2Provider(api_secret=PORTONE_SECRET, http_client=client)
    with pytest.raises(PaymentProviderError) as e:
        provider.confirm_payment(_order())
    assert e.value.status == expected_status and e.value.code == expected_code


def test_portone_cancel_full_partial_and_error_states():
    received: list[tuple[str, dict, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        received.append((request.url.path, body, request.headers.get("idempotency-key")))
        amount = body.get("amount")
        if amount == 500:
            return httpx.Response(
                409, json={"type": "CancelAmountExceedsCancellableAmountError", "message": "초과"}
            )
        if amount == 700:
            return httpx.Response(
                200,
                json={"cancellation": {"status": "REQUESTED", "id": "c-req"}},
            )
        return httpx.Response(
            200,
            json={
                "cancellation": {
                    "status": "SUCCEEDED",
                    "id": "c-1",
                    "totalAmount": amount if amount is not None else 2900,
                },
                "transactionId": "tx-p1",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = PortOneV2Provider(api_secret=PORTONE_SECRET, http_client=client)

    full = provider.cancel_payment(
        _order(), reason="사용자 요청", idempotency_key="cancel-full-key-0001"
    )
    assert full.status == "cancelled" and full.cancelled_amount_krw == 2900
    assert full.cancellation_id == "c-1"
    path, body, idem = received[0]
    assert path == "/payments/pay-abc123/cancel" and body == {"reason": "사용자 요청"}
    assert idem == '"cancel-full-key-0001"'

    partial = provider.cancel_payment(_order(), cancel_amount_krw=1000, reason="부분 취소")
    assert partial.status == "partial_cancelled" and partial.cancelled_amount_krw == 1000
    assert received[1][1] == {"reason": "부분 취소", "amount": 1000}

    with pytest.raises(PaymentProviderError) as e:
        provider.cancel_payment(_order(), cancel_amount_krw=500, reason="적은 금액")
    assert e.value.status == 409 and e.value.code == "payment_provider_conflict"

    with pytest.raises(PaymentProviderError) as e:
        provider.cancel_payment(_order(), cancel_amount_krw=700, reason="대기")
    assert e.value.status == 409 and e.value.code == "payment_cancel_pending"

    with pytest.raises(PaymentProviderError) as e:
        provider.cancel_payment(_order(), cancel_amount_krw=9999, reason="초과")
    assert e.value.status == 400 and e.value.code == "invalid_cancel_amount"

    with pytest.raises(PaymentProviderError) as e:
        provider.cancel_payment(_order(), cancel_amount_krw=1000, reason="")
    assert e.value.status == 422 and e.value.code == "cancel_reason_required"


def test_portone_cancel_rejects_amount_mismatch_in_response():
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                json={"cancellation": {"status": "SUCCEEDED", "id": "c-1", "totalAmount": 999}},
            )
        )
    )
    provider = PortOneV2Provider(api_secret=PORTONE_SECRET, http_client=client)
    with pytest.raises(PaymentProviderError) as e:
        provider.cancel_payment(_order(), cancel_amount_krw=1000, reason="부분")
    assert e.value.status == 400 and e.value.code == "amount_mismatch"


# ---------------------------------------------------------------- API 통합 (MockTransport)

_MISSING = object()


@pytest.fixture
def provider_env(monkeypatch):
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=50, seed_fixtures=False)
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "billing_registry", None),
        getattr(app.state, "oauth_provider", None),
        getattr(app.state, "billing_http_client", _MISSING),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    app.state.billing_registry = BillingRegistry()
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
        ("toss_payments_webhook_secret", ""),
        ("portone_webhook_secret", ""),
        ("billing_webhook_secret", ""),
    ):
        monkeypatch.setattr(settings, name, value)
    try:
        yield reg
    finally:
        (
            app.state.sessions,
            app.state.session_limiter,
            app.state.billing_registry,
            app.state.oauth_provider,
            old_client,
        ) = old
        if old_client is _MISSING:
            if hasattr(app.state, "billing_http_client"):
                delattr(app.state, "billing_http_client")
        else:
            app.state.billing_http_client = old_client


def _user(subject: str) -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return c


def _use_toss(monkeypatch, handler=None, *, secret=TOSS_SECRET, client_key=TOSS_CLIENT):
    settings = get_settings()
    monkeypatch.setattr(settings, "billing_provider", "toss")
    monkeypatch.setattr(settings, "toss_payments_secret_key", secret)
    monkeypatch.setattr(settings, "toss_payments_client_key", client_key)
    if handler is not None:
        app.state.billing_http_client = httpx.Client(transport=httpx.MockTransport(handler))


def _use_portone(monkeypatch, handler=None, *, secret=PORTONE_SECRET):
    settings = get_settings()
    monkeypatch.setattr(settings, "billing_provider", "portone")
    monkeypatch.setattr(settings, "portone_api_secret", secret)
    monkeypatch.setattr(settings, "portone_store_id", PORTONE_STORE)
    monkeypatch.setattr(settings, "portone_channel_key", PORTONE_CHANNEL)
    if handler is not None:
        app.state.billing_http_client = httpx.Client(transport=httpx.MockTransport(handler))


def _create_payment(c: TestClient, key: str = "pg-k1", plan_id: str = "report_single"):
    return c.post("/api/billing/payments", json={"plan_id": plan_id, "idempotency_key": key})


def test_missing_pg_keys_fail_closed_with_503_and_create_nothing(provider_env, monkeypatch):
    c = _user("pg-missing-keys")
    settings = get_settings()
    monkeypatch.setattr(settings, "billing_provider", "toss")
    monkeypatch.setattr(settings, "toss_payments_secret_key", "")
    monkeypatch.setattr(settings, "toss_payments_client_key", "")

    created = _create_payment(c)
    assert created.status_code == 503, created.text
    body = created.json()
    assert body["error"] == "payment_provider_not_configured"
    assert body["provider"] == "toss" and body["real_pg_connected"] is False
    assert body["missing_env"] == ["TOSS_PAYMENTS_SECRET_KEY", "TOSS_PAYMENTS_CLIENT_KEY"]
    assert c.get("/api/billing/payments").json()["count"] == 0

    # 모든 실제 PG 진입점이 같은 503으로 닫힌다
    assert c.post("/api/billing/payments/pay-any/checkout", json={}).status_code == 503
    assert c.post("/api/billing/payments/pay-any/confirm", json={}).status_code == 503
    assert c.post("/api/billing/payments/pay-any/pg-cancel", json={}).status_code == 503
    assert c.get("/api/billing/payments/pay-any/provider-status").status_code == 503
    for r in (
        c.post("/api/billing/payments/pay-any/checkout", json={}),
        c.post("/api/billing/payments/pay-any/confirm", json={}),
    ):
        assert r.json()["error"] == "payment_provider_not_configured"

    # 포트원도 키가 없으면 같은 503
    monkeypatch.setattr(settings, "billing_provider", "portone")
    monkeypatch.setattr(settings, "portone_api_secret", "")
    portone = _create_payment(c, "pg-k2")
    assert portone.status_code == 503 and portone.json()["provider"] == "portone"
    assert "PORTONE_API_SECRET" in portone.json()["missing_env"]

    # 세션이 없으면 503보다 먼저 401 (기존 순서 유지)
    anon = TestClient(app)
    assert anon.post("/api/billing/payments/pay-any/confirm", json={}).status_code == 401

    # 플랜 카탈로그는 실제 연결 여부·빠진 키를 읽기 전용으로 보여 준다
    catalog = TestClient(app).get("/api/billing/plans").json()
    assert catalog["billing_provider"] == "portone"
    assert catalog["real_pg_connected"] is False
    assert "PORTONE_API_SECRET" in catalog["payment_gate"]["missing_env"]
    assert catalog["payment_gate"]["provider_not_configured"] == {
        "status": 503,
        "error": "payment_provider_not_configured",
    }


def test_provider_none_new_endpoints_503_but_legacy_501_kept(provider_env):
    c = _user("provider-none")
    created = _create_payment(c)
    assert created.status_code == 501 and created.json()["error"] == "payment_not_configured"

    # 새 실제-PG 엔드포인트는 provider=none이면 503 payment_provider_not_configured
    assert c.post("/api/billing/payments/pay-any/checkout", json={}).status_code == 503
    r = c.post("/api/billing/payments/pay-any/confirm", json={})
    assert r.status_code == 503 and r.json()["error"] == "payment_provider_not_configured"
    assert r.json()["provider"] == "none"

    catalog = TestClient(app).get("/api/billing/plans").json()
    assert catalog["billing_provider"] == "none"
    assert catalog["real_pg_connected"] is False
    assert catalog["payment_gate"]["provider_configured"] is False
    assert catalog["payment_gate"]["missing_env"] == []


def test_toss_api_flow_checkout_confirm_idempotent_and_cancel(provider_env, monkeypatch):
    calls: list[dict] = []
    order_id_box: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else None
        calls.append(
            {
                "method": request.method,
                "path": request.url.path,
                "auth": request.headers.get("authorization"),
                "idem": request.headers.get("idempotency-key"),
                "body": body,
            }
        )
        if request.method == "POST" and request.url.path == "/v1/payments/confirm":
            order_id_box["pid"] = body["orderId"]
            return httpx.Response(
                200,
                json={
                    "paymentKey": body["paymentKey"],
                    "orderId": body["orderId"],
                    "status": "DONE",
                    "totalAmount": body["amount"],
                    "currency": "KRW",
                },
            )
        if request.method == "POST" and request.url.path.endswith("/cancel"):
            return httpx.Response(
                200,
                json={
                    "paymentKey": "pk_live_1",
                    "orderId": order_id_box["pid"],
                    "status": "CANCELED",
                    "totalAmount": 2900,
                    "currency": "KRW",
                    "cancels": [
                        {
                            "cancelAmount": 2900,
                            "transactionKey": "tx-cancel-1",
                            "cancelReason": body["cancelReason"],
                        }
                    ],
                },
            )
        raise AssertionError(f"unexpected call: {request.method} {request.url}")

    _use_toss(monkeypatch, handler)
    c = _user("toss-flow")

    created = _create_payment(c, "toss-flow-1")
    assert created.status_code == 201, created.text
    payment = created.json()
    pid = payment["payment_id"]
    assert payment["status"] == "pending" and payment["test_mode"] is False
    assert payment["pg_provider"] == "toss" and payment["real_payment"] is False

    # 모의 승인·환불은 실제 PG 모드에서 막힌다(가짜 paid 방지)
    mock_approve = c.post(f"/api/billing/payments/{pid}/approve", json={})
    assert mock_approve.status_code == 409 and mock_approve.json()["error"] == (
        "mock_transition_disabled"
    )
    assert c.post(f"/api/billing/payments/{pid}/refund", json={}).status_code == 409

    checkout = c.post(
        f"/api/billing/payments/{pid}/checkout",
        json={
            "success_url": "https://ttedon.example/check/success",
            "fail_url": "https://ttedon.example/check/fail",
            "customer_key": "cust-uuid-1",
        },
    )
    assert checkout.status_code == 200, checkout.text
    co = checkout.json()
    assert co["provider"] == "toss" and co["order_id"] == pid and co["amount_krw"] == 2900
    assert co["client_fields"]["clientKey"] == TOSS_CLIENT
    assert co["client_fields"]["amount"] == {"currency": "KRW", "value": 2900}
    assert TOSS_SECRET not in json.dumps(co)

    # 금액을 바꿔 보내면 400 + PG 호출 0
    bad_amount = c.post(
        f"/api/billing/payments/{pid}/confirm",
        json={"payment_key": "pk_live_1", "amount_krw": 100},
    )
    assert bad_amount.status_code == 400 and bad_amount.json()["error"] == "amount_mismatch"
    assert calls == []
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "pending"

    confirmed = c.post(
        f"/api/billing/payments/{pid}/confirm",
        json={"payment_key": "pk_live_1", "amount_krw": 2900},
    )
    assert confirmed.status_code == 200, confirmed.text
    paid = confirmed.json()
    assert paid["status"] == "paid" and paid["real_payment"] is True
    assert paid["test_mode"] is False and paid["pg_provider"] == "toss"
    assert paid["pg_tx_id"] == "pk_live_1" and paid["provider_status"] == "DONE"
    assert paid["verified_amount_krw"] == 2900 and paid["idempotent_replay"] is False
    assert len(calls) == 1
    assert calls[0]["path"] == "/v1/payments/confirm"
    assert calls[0]["auth"] == toss_authorization_header(TOSS_SECRET)
    assert calls[0]["idem"] == f"confirm-{pid}"
    assert calls[0]["body"] == {"paymentKey": "pk_live_1", "orderId": pid, "amount": 2900}

    # 같은 confirm을 다시 보내도 PG를 다시 부르지 않고 같은 결과(멱등)
    again = c.post(
        f"/api/billing/payments/{pid}/confirm",
        json={"payment_key": "pk_live_1", "amount_krw": 2900},
    )
    assert again.status_code == 200 and again.json()["idempotent_replay"] is True
    assert again.json()["changed"] is False and again.json()["status"] == "paid"
    assert len(calls) == 1

    # 이미 paid인 결제는 checkout 불가
    assert c.post(f"/api/billing/payments/{pid}/checkout", json={}).status_code == 409

    # PG 취소(전액) → PG 성공 확인 뒤에만 로컬 환불 완료
    canceled = c.post(
        f"/api/billing/payments/{pid}/pg-cancel",
        json={"reason": "단순 변심", "idempotency_key": "cancel-1"},
    )
    assert canceled.status_code == 200, canceled.text
    out = canceled.json()
    assert out["status"] == "refunded" and out["refunded_krw"] == 2900
    assert out["last_refund"]["real_refund"] is True
    assert out["last_refund"]["test_mode"] is False
    assert out["last_refund"]["provider_cancel_id"] == "tx-cancel-1"
    assert out["provider_cancel"]["status"] == "cancelled"
    assert out["provider_cancel"]["cancelled_amount_krw"] == 2900
    assert len(calls) == 2 and calls[1]["path"] == "/v1/payments/pk_live_1/cancel"
    assert calls[1]["body"] == {"cancelReason": "단순 변심", "cancelAmount": 2900}

    # 환불 뒤에는 같은 결제를 또 취소할 수 없다
    twice = c.post(f"/api/billing/payments/{pid}/pg-cancel", json={"reason": "또"})
    assert twice.status_code == 409 and twice.json()["error"] == "invalid_transition"

    receipt = c.get(f"/api/billing/payments/{pid}/receipt").json()
    assert receipt["real_payment"] is True and receipt["test_mode"] is False


def test_toss_api_amount_and_order_mismatch_from_pg_leave_payment_pending(
    provider_env, monkeypatch
):
    mode = {"amount": 100, "order": None}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={
                "paymentKey": body["paymentKey"],
                "orderId": mode["order"] or body["orderId"],
                "status": "DONE",
                "totalAmount": mode["amount"],
                "currency": "KRW",
            },
        )

    _use_toss(monkeypatch, handler)
    c = _user("toss-mismatch")
    pid = _create_payment(c, "toss-mismatch-1").json()["payment_id"]

    r = c.post(f"/api/billing/payments/{pid}/confirm", json={"payment_key": "pk_1"})
    assert r.status_code == 400 and r.json()["error"] == "amount_mismatch"
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "pending"

    mode["amount"] = 2900
    mode["order"] = "pay-someone-else"
    r2 = c.post(f"/api/billing/payments/{pid}/confirm", json={"payment_key": "pk_1"})
    assert r2.status_code == 409 and r2.json()["error"] == "order_mismatch"
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "pending"


def test_portone_api_flow_checkout_confirm_and_partial_cancel(provider_env, monkeypatch):
    calls: list[dict] = []
    pid_box: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else None
        calls.append(
            {
                "method": request.method,
                "path": request.url.path,
                "auth": request.headers.get("authorization"),
                "idem": request.headers.get("idempotency-key"),
                "body": body,
            }
        )
        if request.method == "GET" and request.url.path.startswith("/payments/"):
            return httpx.Response(
                200,
                json={
                    "status": "PAID",
                    "id": pid_box["pid"],
                    "transactionId": "tx-portone-1",
                    "amount": {"total": 2900},
                    "currency": "KRW",
                },
            )
        if request.method == "POST" and request.url.path.endswith("/cancel"):
            return httpx.Response(
                200,
                json={
                    "cancellation": {
                        "status": "SUCCEEDED",
                        "id": "cancel-p-1",
                        "totalAmount": body["amount"],
                    },
                    "transactionId": "tx-portone-1",
                },
            )
        raise AssertionError(f"unexpected call: {request.method} {request.url}")

    _use_portone(monkeypatch, handler)
    c = _user("portone-flow")
    created = _create_payment(c, "portone-flow-1")
    assert created.status_code == 201, created.text
    pid = created.json()["payment_id"]
    pid_box["pid"] = pid
    assert created.json()["pg_provider"] == "portone" and created.json()["test_mode"] is False

    checkout = c.post(f"/api/billing/payments/{pid}/checkout", json={})
    assert checkout.status_code == 200, checkout.text
    fields = checkout.json()["client_fields"]
    assert fields["storeId"] == PORTONE_STORE and fields["channelKey"] == PORTONE_CHANNEL
    assert fields["paymentId"] == pid and fields["totalAmount"] == 2900
    assert PORTONE_SECRET not in json.dumps(checkout.json())

    confirmed = c.post(f"/api/billing/payments/{pid}/confirm", json={"amount_krw": 2900})
    assert confirmed.status_code == 200, confirmed.text
    paid = confirmed.json()
    assert paid["status"] == "paid" and paid["pg_provider"] == "portone"
    assert paid["pg_tx_id"] == "tx-portone-1" and paid["real_payment"] is True
    assert calls[0]["method"] == "GET" and calls[0]["path"] == f"/payments/{pid}"
    assert calls[0]["auth"] == f"PortOne {PORTONE_SECRET}"

    # 상태 조회는 상태를 바꾸지 않는다
    status = c.get(f"/api/billing/payments/{pid}/provider-status")
    assert status.status_code == 200 and status.json()["status"] == "paid"
    assert status.json()["local_status"] == "paid" and status.json()["verified"] is True

    # 부분 취소 1,000원 → partially_refunded
    partial = c.post(
        f"/api/billing/payments/{pid}/pg-cancel",
        json={"amount_krw": 1000, "reason": "부분 환불"},
    )
    assert partial.status_code == 200, partial.text
    out = partial.json()
    assert out["status"] == "partially_refunded" and out["refunded_krw"] == 1000
    assert out["last_refund"]["type"] == "partial" and out["last_refund"]["real_refund"] is True
    assert out["last_refund"]["provider_cancel_id"] == "cancel-p-1"
    cancel_call = calls[-1]
    assert cancel_call["path"] == f"/payments/{pid}/cancel"
    assert cancel_call["body"] == {"reason": "부분 환불", "amount": 1000}
    assert cancel_call["idem"].startswith('"') and cancel_call["idem"].endswith('"')


def test_pg_cancel_does_not_record_refund_when_pg_rejects(provider_env, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/cancel"):
            return httpx.Response(
                409, json={"type": "PaymentAlreadyCancelledError", "message": "이미 취소됨"}
            )
        raise AssertionError("unexpected")  # pragma: no cover

    _use_portone(monkeypatch, handler)
    c = _user("pg-cancel-fail")
    pid = _create_payment(c, "pg-cancel-fail-1").json()["payment_id"]
    reg = app.state.billing_registry
    record = reg.get("payment", pid)
    record["status"] = "paid"
    record["real_payment"] = True
    record["test_mode"] = False
    # 환불 규칙(P-11)이 결제 시각을 본다 — 방금 승인된 결제로 둔다
    from app.approval.store import now

    record["paid_at"] = now().isoformat()
    reg.put("payment", pid, record)

    r = c.post(f"/api/billing/payments/{pid}/pg-cancel", json={"reason": "환불"})
    assert r.status_code == 409 and r.json()["error"] == "payment_provider_conflict"
    after = c.get(f"/api/billing/payments/{pid}").json()
    assert after["status"] == "paid" and after["refunded_krw"] == 0
    assert after["refunds"] == []


def _toss_webhook_sig(secret: str, body: bytes, transmission_time: str) -> str:
    digest = hmac.new(
        secret.encode(), body + b":" + transmission_time.encode(), hashlib.sha256
    ).digest()
    return "v1:" + base64.b64encode(digest).decode()


def _post_toss_webhook(payload: dict):
    raw = json.dumps(payload).encode()
    sent = str(int(time.time()))
    return TestClient(app).post(
        "/api/billing/webhook/toss",
        content=raw,
        headers={
            "content-type": "application/json",
            "tosspayments-webhook-signature": _toss_webhook_sig(TOSS_WEBHOOK_SECRET, raw, sent),
            "tosspayments-webhook-transmission-time": sent,
        },
    )


def test_webhook_cross_checks_with_pg_api_when_provider_enabled(provider_env, monkeypatch):
    order_id_box: dict[str, str] = {}
    pg_amount = {"total": 2900}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == f"/v1/payments/orders/{order_id_box['pid']}"
        assert request.headers["authorization"] == toss_authorization_header(TOSS_SECRET)
        return httpx.Response(
            200,
            json={
                "paymentKey": "pk_webhook_1",
                "orderId": order_id_box["pid"],
                "status": "DONE",
                "totalAmount": pg_amount["total"],
                "currency": "KRW",
            },
        )

    _use_toss(monkeypatch, handler)
    monkeypatch.setattr(get_settings(), "toss_payments_webhook_secret", TOSS_WEBHOOK_SECRET)
    c = _user("toss-webhook-cross")
    pid = _create_payment(c, "toss-webhook-1").json()["payment_id"]
    order_id_box["pid"] = pid
    payload = {
        "eventType": "PAYMENT_STATUS_CHANGED",
        "eventId": "toss-cross-evt-1",
        "data": {
            "orderId": pid,
            "status": "DONE",
            "totalAmount": 2900,
            "paymentKey": "pk_webhook_1",
        },
    }

    # PG 조회 금액이 웹훅·주문과 다르면 웹훅을 반영하지 않는다
    pg_amount["total"] = 100
    mismatch = _post_toss_webhook(payload)
    assert mismatch.status_code == 400 and mismatch.json()["error"] == "amount_mismatch"
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "pending"

    # PG 조회 결과가 일치할 때만 승인 처리 + PG 거래번호·real_payment 기록
    pg_amount["total"] = 2900
    ok = _post_toss_webhook(payload)
    assert ok.status_code == 200, ok.text
    assert ok.json()["processed"] is True and ok.json()["status"] == "paid"
    after = c.get(f"/api/billing/payments/{pid}").json()
    assert after["status"] == "paid" and after["real_payment"] is True
    assert after["pg_provider"] == "toss" and after["pg_tx_id"] == "pk_webhook_1"


def test_webhook_cross_check_fails_closed_503_when_provider_key_missing(provider_env, monkeypatch):
    # 대기 결제는 테스트 모드로 만들고, 그 뒤에 PG를 켜되 키를 비운다
    settings = get_settings()
    monkeypatch.setattr(settings, "payment_test_mode", True)
    c = _user("toss-webhook-nokey")
    pid = _create_payment(c, "toss-webhook-nokey-1").json()["payment_id"]
    monkeypatch.setattr(settings, "payment_test_mode", False)
    monkeypatch.setattr(settings, "billing_provider", "toss")
    monkeypatch.setattr(settings, "toss_payments_secret_key", "")
    monkeypatch.setattr(settings, "toss_payments_webhook_secret", TOSS_WEBHOOK_SECRET)
    payload = {
        "eventType": "PAYMENT_STATUS_CHANGED",
        "eventId": "toss-cross-evt-2",
        "data": {"orderId": pid, "status": "DONE", "totalAmount": 2900},
    }
    r = _post_toss_webhook(payload)
    assert r.status_code == 503 and r.json()["error"] == "payment_provider_not_configured"
    assert r.json()["provider"] == "toss"
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "pending"


def test_webhook_provider_none_does_not_call_pg(provider_env, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("PG 호출이 일어나면 안 된다")

    app.state.billing_http_client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(get_settings(), "toss_payments_webhook_secret", TOSS_WEBHOOK_SECRET)
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    c = _user("toss-webhook-none")
    pid = _create_payment(c, "toss-webhook-none-1").json()["payment_id"]
    payload = {
        "eventType": "PAYMENT_STATUS_CHANGED",
        "eventId": "toss-cross-evt-3",
        "data": {"orderId": pid, "status": "DONE", "totalAmount": 2900},
    }
    ok = _post_toss_webhook(payload)
    assert ok.status_code == 200 and ok.json()["processed"] is True
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "paid"
