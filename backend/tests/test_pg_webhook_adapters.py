"""토스페이먼츠·포트원 V2 웹훅 서명 어댑터 테스트.

정상/변조/만료/미설정을 로컬 mock·HMAC만으로 검증한다(실제 PG 호출 0).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.billing import webhook_adapters as adapters
from app.billing.store import BillingRegistry
from app.billing.webhook_adapters import (
    WebhookAdapterError,
    normalize_portone_event,
    normalize_toss_event,
    verify_portone_signature,
    verify_toss_signature,
)
from app.check.store import CheckRegistry
from app.config import get_settings
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"
LEGACY_SECRET = "legacy-webhook-secret-value"
TOSS_SECRET = "toss-webhook-secret-value"
PORTONE_SECRET = "whsec_" + base64.b64encode(b"portone-webhook-key-bytes").decode()


# ---------------------------------------------------------------- 서명 단위 테스트


def _toss_sig(secret: str, body: bytes, transmission_time: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"), body + b":" + transmission_time.encode("utf-8"), hashlib.sha256
    ).digest()
    return "v1:" + base64.b64encode(digest).decode()


def _portone_sig(secret: str, body: bytes, webhook_id: str, timestamp: str) -> str:
    raw = secret[len("whsec_") :] if secret.startswith("whsec_") else secret
    try:
        key = base64.b64decode(raw)
        if not key:
            raise ValueError
    except Exception:  # noqa: BLE001
        key = raw.encode("utf-8")
    signed = f"{webhook_id}.{timestamp}.".encode() + body
    digest = hmac.new(key, signed, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode()


def test_toss_signature_accepts_valid_and_any_of_multiple_signatures():
    body = b'{"eventType":"PAYMENT_STATUS_CHANGED"}'
    now = time.time()
    sent = adapters.datetime.fromtimestamp(now, adapters.timezone.utc).isoformat()
    good = _toss_sig(TOSS_SECRET, body, sent)
    verify_toss_signature(TOSS_SECRET, body, good, sent, now=now)
    # 키 교체 기간처럼 쉼표로 여러 v1 서명이 와도 하나만 맞으면 통과
    verify_toss_signature(TOSS_SECRET, body, f"v1:{'A' * 43}, {good}", sent, now=now)
    # 타임존 없는 ISO 8601은 KST(+09:00)로 해석
    naive = adapters.datetime.fromtimestamp(now, adapters._KST).strftime("%Y-%m-%dT%H:%M:%S.%f")
    sig_naive = _toss_sig(TOSS_SECRET, body, naive)
    verify_toss_signature(TOSS_SECRET, body, sig_naive, naive, now=now)


def test_toss_signature_rejects_tampered_expired_and_malformed():
    body = b'{"eventType":"PAYMENT_STATUS_CHANGED","data":{"orderId":"pay-1","status":"DONE"}}'
    now = time.time()
    sent = str(int(now))
    good = _toss_sig(TOSS_SECRET, body, sent)

    with pytest.raises(WebhookAdapterError) as e:
        verify_toss_signature(TOSS_SECRET, body + b" ", good, sent, now=now)
    assert e.value.status == 401 and e.value.extra["reason"] == "signature_mismatch"

    with pytest.raises(WebhookAdapterError) as e:
        verify_toss_signature(TOSS_SECRET, body, good, str(int(now - 301)), now=now)
    assert e.value.status == 401 and e.value.extra["reason"] == "timestamp_expired"

    with pytest.raises(WebhookAdapterError) as e:
        verify_toss_signature(TOSS_SECRET, body, good, str(int(now + 400)), now=now)
    assert e.value.status == 401 and e.value.extra["reason"] == "timestamp_expired"

    with pytest.raises(WebhookAdapterError) as e:
        verify_toss_signature(TOSS_SECRET, body, None, sent, now=now)
    assert e.value.extra["reason"] == "missing_signature"
    with pytest.raises(WebhookAdapterError) as e:
        verify_toss_signature(TOSS_SECRET, body, good, None, now=now)
    assert e.value.extra["reason"] == "missing_timestamp"
    with pytest.raises(WebhookAdapterError) as e:
        verify_toss_signature(TOSS_SECRET, body, good, "not-a-time", now=now)
    assert e.value.extra["reason"] == "invalid_timestamp"
    with pytest.raises(WebhookAdapterError) as e:
        verify_toss_signature("other-secret", body, good, sent, now=now)
    assert e.value.extra["reason"] == "signature_mismatch"
    with pytest.raises(WebhookAdapterError) as e:
        verify_toss_signature(TOSS_SECRET, body, "garbage", sent, now=now)
    assert e.value.extra["reason"] == "signature_mismatch"


def test_portone_signature_accepts_valid_whsec_and_plain_secret():
    body = b'{"type":"Transaction.Paid","data":{"paymentId":"pay-1"}}'
    now = int(time.time())
    ts = str(now)
    good = _portone_sig(PORTONE_SECRET, body, "msg_123", ts)
    verify_portone_signature(PORTONE_SECRET, body, "msg_123", ts, good, now=now)
    # 공백 구분 복수 서명 중 하나만 맞아도 통과
    verify_portone_signature(
        PORTONE_SECRET,
        body,
        "msg_123",
        ts,
        f"v1,{base64.b64encode(b'x' * 32).decode()} {good}",
        now=now,
    )
    # whsec_ 접두가 없는 평문 비밀값도 같은 규칙으로 검증(디코딩 불가 시 원문 바이트)
    plain = "plain-portone-secret"
    sig_plain = _portone_sig(plain, body, "msg_9", ts)
    verify_portone_signature(plain, body, "msg_9", ts, sig_plain, now=now)


def test_portone_signature_rejects_tampered_expired_and_malformed():
    body = b'{"type":"Transaction.Paid","data":{"paymentId":"pay-1"}}'
    now = int(time.time())
    ts = str(now)
    good = _portone_sig(PORTONE_SECRET, body, "msg_1", ts)

    with pytest.raises(WebhookAdapterError) as e:
        verify_portone_signature(PORTONE_SECRET, body + b"!", "msg_1", ts, good, now=now)
    assert e.value.status == 401 and e.value.extra["reason"] == "signature_mismatch"

    with pytest.raises(WebhookAdapterError) as e:
        verify_portone_signature(PORTONE_SECRET, body, "msg_1", str(now - 301), good, now=now)
    assert e.value.status == 401 and e.value.extra["reason"] == "timestamp_expired"

    with pytest.raises(WebhookAdapterError) as e:
        verify_portone_signature(PORTONE_SECRET, body, "msg_2", ts, good, now=now)
    assert e.value.extra["reason"] == "signature_mismatch"

    for kwargs, reason in (
        ({"webhook_signature": None}, "missing_signature"),
        ({"webhook_id": None}, "missing_webhook_id"),
        ({"webhook_timestamp": None}, "missing_timestamp"),
        ({"webhook_timestamp": "soon"}, "invalid_timestamp"),
    ):
        args = {
            "webhook_id": "msg_1",
            "webhook_timestamp": ts,
            "webhook_signature": good,
            **kwargs,
        }
        with pytest.raises(WebhookAdapterError) as e:
            verify_portone_signature(
                PORTONE_SECRET,
                body,
                args["webhook_id"],
                args["webhook_timestamp"],
                args["webhook_signature"],
                now=now,
            )
        assert e.value.status == 401 and e.value.extra["reason"] == reason

    with pytest.raises(WebhookAdapterError):
        verify_portone_signature("whsec_other", body, "msg_1", ts, good, now=now)


# ---------------------------------------------------------------- 이벤트 모양 변환


def test_normalize_toss_event_maps_payment_status_changes():
    done = {
        "eventType": "PAYMENT_STATUS_CHANGED",
        "data": {"orderId": "pay-1", "status": "DONE", "totalAmount": 2900},
    }
    event = normalize_toss_event(done)
    assert event["type"] == "payment.approved" and event["payment_id"] == "pay-1"
    assert event["amount_krw"] == 2900 and event["event_id"].startswith("toss:")

    canceled = normalize_toss_event(
        {"eventType": "PAYMENT_STATUS_CHANGED", "data": {"orderId": "pay-1", "status": "CANCELED"}}
    )
    assert canceled["type"] == "payment.cancelled"
    partial = normalize_toss_event(
        {
            "eventType": "PAYMENT_STATUS_CHANGED",
            "data": {
                "orderId": "pay-1",
                "status": "PARTIAL_CANCELED",
                "totalAmount": 2900,
                "balanceAmount": 1900,
            },
        }
    )
    assert partial["type"] == "payment.refunded" and partial["amount_krw"] == 1000
    failed = normalize_toss_event(
        {"eventType": "PAYMENT_STATUS_CHANGED", "data": {"orderId": "pay-1", "status": "ABORTED"}}
    )
    assert failed["type"] == "payment.failed"
    assert (
        normalize_toss_event(
            {
                "eventType": "PAYMENT_STATUS_CHANGED",
                "data": {"orderId": "pay-1", "status": "IN_PROGRESS"},
            }
        )
        is None
    )


def test_normalize_toss_event_uses_body_event_id_and_rejects_unknown():
    payload = {
        "eventType": "PAYMENT_STATUS_CHANGED",
        "eventId": "evt-toss-1",
        "data": {"orderId": "pay-1", "status": "DONE", "totalAmount": 2900},
    }
    event = normalize_toss_event(payload)
    assert event["event_id"] == "toss:evt-toss-1"
    # 본문이 같으면 같은 event_id(재전송 멱등), 다르면 다른 event_id
    assert normalize_toss_event(dict(payload))["event_id"] == event["event_id"]
    without_id = {k: v for k, v in payload.items() if k != "eventId"}
    first = normalize_toss_event(without_id)
    other = normalize_toss_event(
        {**without_id, "data": {**without_id["data"], "status": "CANCELED"}}
    )
    assert first["event_id"].startswith("toss:") and other["event_id"] != first["event_id"]

    with pytest.raises(WebhookAdapterError) as e:
        normalize_toss_event({"eventType": "PAYOUT_CHANGED", "data": {}})
    assert e.value.status == 422 and e.value.code == "unsupported_event_type"
    with pytest.raises(WebhookAdapterError) as e:
        normalize_toss_event({"eventType": "PAYMENT_STATUS_CHANGED", "data": {"status": "DONE"}})
    assert e.value.code == "invalid_payload"


def test_normalize_portone_event_maps_supported_payment_events():
    base = {"data": {"paymentId": "pay-1", "transactionId": "tx-1"}}
    paid = normalize_portone_event({**base, "type": "Transaction.Paid"}, webhook_id="msg-1")
    assert paid["type"] == "payment.approved" and paid["payment_id"] == "pay-1"
    assert paid["event_id"] == "portone:msg-1"
    failed = normalize_portone_event({**base, "type": "Transaction.Failed"}, webhook_id="msg-2")
    assert failed["type"] == "payment.failed"
    cancelled = normalize_portone_event(
        {**base, "type": "Transaction.Cancelled"}, webhook_id="msg-3"
    )
    assert cancelled["type"] == "payment.cancelled"
    partial = normalize_portone_event(
        {
            "type": "Transaction.PartialCancelled",
            "data": {"paymentId": "pay-1", "cancellation": {"totalAmount": 1000}},
        },
        webhook_id="msg-4",
    )
    assert partial["type"] == "payment.refunded" and partial["amount_krw"] == 1000

    with pytest.raises(WebhookAdapterError) as e:
        normalize_portone_event({"type": "BillingKey.Deleted", "data": {}}, webhook_id="msg-5")
    assert e.value.status == 422 and e.value.code == "unsupported_event_type"
    with pytest.raises(WebhookAdapterError) as e:
        normalize_portone_event(
            {"type": "Transaction.PartialCancelled", "data": {"paymentId": "pay-1"}},
            webhook_id="msg-6",
        )
    assert e.value.code == "invalid_payload"
    with pytest.raises(WebhookAdapterError) as e:
        normalize_portone_event({"type": "Transaction.Paid", "data": {}}, webhook_id="msg-7")
    assert e.value.code == "invalid_payload"


# ---------------------------------------------------------------- API 통합 테스트


@pytest.fixture
def pg_env(monkeypatch):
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
    monkeypatch.setattr(get_settings(), "billing_webhook_secret", LEGACY_SECRET)
    monkeypatch.setattr(get_settings(), "toss_payments_webhook_secret", TOSS_SECRET)
    monkeypatch.setattr(get_settings(), "portone_webhook_secret", PORTONE_SECRET)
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


def _user(subject: str) -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    assert c.get("/api/auth/google/login", follow_redirects=True).status_code == 200
    return c


def _payment(c: TestClient, key: str) -> str:
    r = c.post("/api/billing/payments", json={"plan_id": "report_single", "idempotency_key": key})
    assert r.status_code == 201, r.text
    return r.json()["payment_id"]


def _toss_post(payload: dict | bytes, *, secret=TOSS_SECRET, signature=None, sent=None, now=None):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    sent = sent if sent is not None else str(int(time.time() if now is None else now))
    headers = {"content-type": "application/json", "tosspayments-webhook-transmission-time": sent}
    if signature is not None:
        headers["tosspayments-webhook-signature"] = signature
    elif secret is not None:
        headers["tosspayments-webhook-signature"] = _toss_sig(secret, raw, sent)
    return TestClient(app).post("/api/billing/webhook/toss", content=raw, headers=headers)


def _portone_post(
    payload: dict | bytes,
    *,
    secret=PORTONE_SECRET,
    webhook_id="msg-1",
    ts=None,
    signature=None,
    now=None,
):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    ts = ts if ts is not None else str(int(time.time() if now is None else now))
    headers = {
        "content-type": "application/json",
        "webhook-id": webhook_id,
        "webhook-timestamp": ts,
    }
    if signature is not None:
        headers["webhook-signature"] = signature
    elif secret is not None:
        headers["webhook-signature"] = _portone_sig(secret, raw, webhook_id, ts)
    return TestClient(app).post("/api/billing/webhook/portone", content=raw, headers=headers)


def test_toss_webhook_end_to_end_valid_tampered_expired_unset(pg_env, monkeypatch):
    c = _user("toss-user")
    pid = _payment(c, "toss-k1")
    payload = {
        "eventType": "PAYMENT_STATUS_CHANGED",
        "eventId": "toss-evt-1",
        "data": {"orderId": pid, "status": "DONE", "totalAmount": 2900},
    }

    # 미설정 → 503 fail-closed, 상태 불변
    monkeypatch.setattr(get_settings(), "toss_payments_webhook_secret", "")
    off = _toss_post(payload)
    assert off.status_code == 503 and off.json()["error"] == "webhook_not_configured"
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "pending"
    monkeypatch.setattr(get_settings(), "toss_payments_webhook_secret", TOSS_SECRET)

    # 변조 본문(서명은 원래 본문 기준) → 401
    raw = json.dumps(payload).encode()
    sent = str(int(time.time()))
    good = _toss_sig(TOSS_SECRET, raw, sent)
    tampered = TestClient(app).post(
        "/api/billing/webhook/toss",
        content=raw.replace(b"2900", b"1"),
        headers={
            "tosspayments-webhook-signature": good,
            "tosspayments-webhook-transmission-time": sent,
        },
    )
    assert tampered.status_code == 401 and tampered.json()["error"] == "invalid_signature"
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "pending"

    # 타임스탬프 만료(301초 전) → 401
    expired_sent = str(int(time.time()) - 301)
    expired = _toss_post(
        payload, signature=_toss_sig(TOSS_SECRET, raw, expired_sent), sent=expired_sent
    )
    assert expired.status_code == 401 and expired.json()["reason"] == "timestamp_expired"

    # 헤더 없음 → 401
    missing = TestClient(app).post(
        "/api/billing/webhook/toss", content=raw, headers={"content-type": "application/json"}
    )
    assert missing.status_code == 401 and missing.json()["reason"] == "missing_signature"

    # 정상 → 승인 + 같은 이벤트 재전송 duplicate
    ok = _toss_post(payload)
    assert ok.status_code == 200, ok.text
    assert ok.json()["processed"] is True and ok.json()["provider"] == "toss"
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "paid"
    again = _toss_post(payload)
    assert again.status_code == 200 and again.json()["duplicate"] is True

    # 금액 변조 이벤트(서명은 유효하지만 금액이 다름) → 422 amount_mismatch
    pid2 = _payment(c, "toss-k2")
    mismatch = _toss_post(
        {
            "eventType": "PAYMENT_STATUS_CHANGED",
            "eventId": "toss-evt-2",
            "data": {"orderId": pid2, "status": "DONE", "totalAmount": 100},
        }
    )
    assert mismatch.status_code == 422 and mismatch.json()["error"] == "amount_mismatch"
    assert c.get(f"/api/billing/payments/{pid2}").json()["status"] == "pending"


def test_toss_webhook_payload_errors_and_legacy_endpoint_still_works(pg_env):
    c = _user("toss-legacy")
    pid = _payment(c, "legacy-k1")
    bad_json = _toss_post(b"not-json")
    assert bad_json.status_code == 422 and bad_json.json()["error"] == "invalid_payload"
    unknown = _toss_post({"eventType": "PAYOUT_CHANGED", "data": {}})
    assert unknown.status_code == 422 and unknown.json()["error"] == "unsupported_event_type"
    no_change = _toss_post(
        {"eventType": "PAYMENT_STATUS_CHANGED", "data": {"orderId": pid, "status": "READY"}}
    )
    assert no_change.status_code == 200 and no_change.json()["ignored"] is True

    # 기존 X-Webhook-Signature: sha256=<hex> 레거시 웹훅은 그대로 동작한다
    event = {"event_id": "legacy-evt-1", "type": "payment.approved", "payment_id": pid}
    raw = json.dumps(event).encode()
    sig = "sha256=" + hmac.new(LEGACY_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    legacy = TestClient(app).post(
        "/api/billing/webhook",
        content=raw,
        headers={"content-type": "application/json", "x-webhook-signature": sig},
    )
    assert legacy.status_code == 200, legacy.text
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "paid"


def test_portone_webhook_end_to_end_valid_tampered_expired_unset(pg_env, monkeypatch):
    c = _user("portone-user")
    pid = _payment(c, "portone-k1")
    payload = {"type": "Transaction.Paid", "data": {"paymentId": pid, "storeId": "store-1"}}

    monkeypatch.setattr(get_settings(), "portone_webhook_secret", "")
    off = _portone_post(payload)
    assert off.status_code == 503 and off.json()["error"] == "webhook_not_configured"
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "pending"
    monkeypatch.setattr(get_settings(), "portone_webhook_secret", PORTONE_SECRET)

    raw = json.dumps(payload).encode()
    ts = str(int(time.time()))
    good = _portone_sig(PORTONE_SECRET, raw, "msg-1", ts)
    tampered = TestClient(app).post(
        "/api/billing/webhook/portone",
        content=raw.replace(b"store-1", b"store-2"),
        headers={"webhook-id": "msg-1", "webhook-timestamp": ts, "webhook-signature": good},
    )
    assert tampered.status_code == 401 and tampered.json()["error"] == "invalid_signature"

    expired_ts = str(int(time.time()) - 301)
    expired = _portone_post(payload, ts=expired_ts)
    assert expired.status_code == 401 and expired.json()["reason"] == "timestamp_expired"

    missing = TestClient(app).post(
        "/api/billing/webhook/portone", content=raw, headers={"content-type": "application/json"}
    )
    assert missing.status_code == 401 and missing.json()["reason"] == "missing_signature"

    ok = _portone_post(payload)
    assert ok.status_code == 200, ok.text
    assert ok.json()["processed"] is True and ok.json()["provider"] == "portone"
    assert c.get(f"/api/billing/payments/{pid}").json()["status"] == "paid"
    again = _portone_post(payload)
    assert again.status_code == 200 and again.json()["duplicate"] is True

    unsupported = _portone_post({"type": "BillingKey.Deleted", "data": {}}, webhook_id="msg-2")
    assert (
        unsupported.status_code == 422 and unsupported.json()["error"] == "unsupported_event_type"
    )
