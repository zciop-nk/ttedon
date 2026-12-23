"""PG 웹훅 서명 어댑터 — 토스페이먼츠 · 포트원 V2(Standard Webhooks).

기존 내부/레거시 형식(``X-Webhook-Signature: sha256=<hex>``)은
``service.verify_webhook_signature``를 그대로 두고, 여기서는 PG가 실제로 보내는
서명 형식을 검증한 뒤 내부 이벤트 모양으로 옮긴다.

- 토스페이먼츠 공식 형식
  - 헤더: ``tosspayments-webhook-signature`` = ``v1:<base64>`` (쉼표로 2개 이상 가능)
  - 서명 대상: ``{raw body}:{tosspayments-webhook-transmission-time}``
  - HMAC-SHA256(비밀값 UTF-8, 대상) → base64. 헤더 값 중 하나라도 같으면 통과
  - ``tosspayments-webhook-transmission-time``이 수신 시각과 5분을 넘게 차이 나면 거부
- 포트원 V2(2024-04-25, Standard Webhooks)
  - 헤더: ``webhook-id`` · ``webhook-timestamp`` · ``webhook-signature``
  - 서명: ``webhook-signature`` 값은 ``v1,<base64>`` 목록(공백 구분)
  - 서명 대상: ``{webhook-id}.{webhook-timestamp}.{raw body}``
  - 키: ``whsec_`` 접두를 뗀 base64 문자열을 디코딩한 바이트(디코딩 불가면 원문 UTF-8)
  - ``webhook-timestamp``(유닉스 초)가 수신 시각과 5분을 넘게 차이 나면 거부

서명이 맞아도 PG 웹훅 본문의 금액·상태를 그대로 믿으면 안 된다(토스·포트원 공식 문서 모두
결제 조회 API 교차 확인을 권장). 이 모듈은 서명·타임스탬프 검증과 이벤트 모양 변환까지만 맡고,
결제 조회 API 교차 확인은
실제 PG 연동 때 붙인다(이번 작업에서는 유료 API 호출 0건). 금액은 내부 결제 레코드와 다르면
``apply_webhook_event``→``approve_payment``이 422 ``amount_mismatch``로 거절한다.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

TOLERANCE_SECONDS = 300

TOSS_SIGNATURE_HEADER = "tosspayments-webhook-signature"
TOSS_TIME_HEADER = "tosspayments-webhook-transmission-time"
TOSS_TRANSMISSION_ID_HEADER = "tosspayments-webhook-transmission-id"

PORTONE_ID_HEADER = "webhook-id"
PORTONE_SIGNATURE_HEADER = "webhook-signature"
PORTONE_TIMESTAMP_HEADER = "webhook-timestamp"

# 이번 어댑터가 내부 이벤트로 옮기는 토스 이벤트 종류(나머지는 422 unsupported_event_type)
TOSS_SUPPORTED_EVENTS = ("PAYMENT_STATUS_CHANGED",)

# 포트원 V2 2024-04-25 결제 이벤트 → 내부 이벤트 종류
PORTONE_PAYMENT_EVENT_MAP = {
    "Transaction.Paid": "payment.approved",
    "Transaction.Failed": "payment.failed",
    "Transaction.Cancelled": "payment.cancelled",
    "Transaction.PartialCancelled": "payment.refunded",
}

_KST = timezone(timedelta(hours=9))


class WebhookAdapterError(Exception):
    """어댑터가 거절한 이유(HTTP 상태 + 코드 + detail + extra)."""

    def __init__(
        self, status: int, code: str, detail: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


def _invalid(detail: str, reason: str) -> WebhookAdapterError:
    return WebhookAdapterError(401, "invalid_signature", detail, {"reason": reason})


def _b64decode(value: str) -> bytes | None:
    text = value.strip()
    if not text:
        return None
    padded = text + "=" * (-len(text) % 4)
    try:
        return base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        return None


def _parse_toss_time(value: str) -> float | None:
    """토스 전송 시각 — ISO 8601(타임존 없으면 KST) 또는 유닉스 초 숫자."""
    text = (value or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text)
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_KST)
    return parsed.timestamp()


def verify_toss_signature(
    secret: str,
    payload: bytes,
    signature: str | None,
    transmission_time: str | None,
    *,
    now: float | None = None,
    tolerance_s: int = TOLERANCE_SECONDS,
) -> None:
    """토스페이먼츠 웹훅 서명·전송 시각을 검증한다. 실패하면 ``WebhookAdapterError(401)``."""
    if not signature:
        raise _invalid("토스페이먼츠 웹훅 서명 헤더가 없어요", "missing_signature")
    if not transmission_time:
        raise _invalid("토스페이먼츠 웹훅 전송 시각 헤더가 없어요", "missing_timestamp")
    sent = _parse_toss_time(transmission_time)
    if sent is None:
        raise _invalid("토스페이먼츠 웹훅 전송 시각을 읽을 수 없어요", "invalid_timestamp")
    current = now if now is not None else datetime.now(UTC).timestamp()
    if abs(current - sent) > tolerance_s:
        raise _invalid(
            f"토스페이먼츠 웹훅 전송 시각이 허용 범위({tolerance_s}초)를 벗어났어요",
            "timestamp_expired",
        )
    message = payload + b":" + transmission_time.encode("utf-8")
    expected = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    for part in signature.split(","):
        candidate = part.strip()
        if candidate.startswith("v1:"):
            encoded = candidate[len("v1:") :]
        elif candidate.startswith("v1="):
            encoded = candidate[len("v1=") :]
        else:
            continue
        decoded = _b64decode(encoded)
        if decoded is not None and hmac.compare_digest(expected, decoded):
            return
    raise _invalid("토스페이먼츠 웹훅 서명이 올바르지 않아요", "signature_mismatch")


def _standard_webhook_key(secret: str) -> bytes:
    """Standard Webhooks 비밀값 → HMAC 키 바이트. ``whsec_`` 접두 뒤 base64를 디코딩한다."""
    text = (secret or "").strip()
    body = text[len("whsec_") :] if text.startswith("whsec_") else text
    decoded = _b64decode(body)
    if decoded:
        return decoded
    return body.encode("utf-8")


def verify_portone_signature(
    secret: str,
    payload: bytes,
    webhook_id: str | None,
    webhook_timestamp: str | None,
    webhook_signature: str | None,
    *,
    now: float | None = None,
    tolerance_s: int = TOLERANCE_SECONDS,
) -> None:
    """포트원 V2(Standard Webhooks) 서명·타임스탬프를 검증한다. 실패 시 401."""
    if not webhook_signature:
        raise _invalid("포트원 웹훅 서명 헤더가 없어요", "missing_signature")
    if not webhook_id:
        raise _invalid("포트원 webhook-id 헤더가 없어요", "missing_webhook_id")
    if not webhook_timestamp:
        raise _invalid("포트원 webhook-timestamp 헤더가 없어요", "missing_timestamp")
    text = webhook_timestamp.strip()
    if not re.fullmatch(r"\d+", text):
        raise _invalid("포트원 webhook-timestamp를 읽을 수 없어요", "invalid_timestamp")
    sent = float(text)
    current = now if now is not None else datetime.now(UTC).timestamp()
    if abs(current - sent) > tolerance_s:
        raise _invalid(
            f"포트원 웹훅 타임스탬프가 허용 범위({tolerance_s}초)를 벗어났어요",
            "timestamp_expired",
        )
    signed_content = webhook_id.encode("utf-8") + b"." + text.encode("utf-8") + b"." + payload
    expected = hmac.new(_standard_webhook_key(secret), signed_content, hashlib.sha256).digest()
    for entry in webhook_signature.split():
        if "," not in entry:
            continue
        version, _, encoded = entry.partition(",")
        if version.strip() != "v1":
            continue
        decoded = _b64decode(encoded)
        if decoded is not None and hmac.compare_digest(expected, decoded):
            return
    raise _invalid("포트원 웹훅 서명이 올바르지 않아요", "signature_mismatch")


# ---------------------------------------------------------------- 이벤트 모양 변환


def _canonical_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _body_event_id(payload: dict[str, Any]) -> str:
    value = str(payload.get("eventId") or "").strip()
    return value


def normalize_toss_event(payload: dict[str, Any]) -> dict[str, Any] | None:
    """토스페이먼츠 웹훅 본문 → 내부 이벤트. 상태 변화가 없으면 ``None``.

    - ``event_id``: 본문 ``eventId``가 있으면 그것, 없으면 본문 정규화 JSON의 SHA-256 앞 40자
      (같은 본문 재전송 = 같은 키 → 멱등. ``transmission-id``는 재전송마다 새로 발급되므로
      쓰지 않는다)
    - ``PAYMENT_STATUS_CHANGED``의
      ``DONE``/``CANCELED``/``PARTIAL_CANCELED``/``ABORTED``/``EXPIRED``만 내부 상태 전이로
      옮긴다. ``READY``·``IN_PROGRESS``·``WAITING_FOR_DEPOSIT``는 상태 변화 없음(None)
    """
    event_type = str(payload.get("eventType") or "").strip()
    if event_type not in TOSS_SUPPORTED_EVENTS:
        raise WebhookAdapterError(
            422,
            "unsupported_event_type",
            f"토스페이먼츠 웹훅 이벤트를 아직 처리하지 않아요: {event_type or '(없음)'}",
            {"provider": "toss", "allowed_event_types": list(TOSS_SUPPORTED_EVENTS)},
        )
    data = payload.get("data")
    if not isinstance(data, dict):
        raise WebhookAdapterError(
            422, "invalid_payload", "토스페이먼츠 웹훅 본문에 data 객체가 없어요"
        )
    order_id = str(data.get("orderId") or "").strip()
    if not order_id:
        raise WebhookAdapterError(
            422, "invalid_payload", "토스페이먼츠 웹훅 본문에 orderId가 없어요"
        )
    status = str(data.get("status") or "").strip().upper()
    event_id = f"toss:{_body_event_id(payload) or _canonical_hash(payload)}"
    base: dict[str, Any] = {
        "event_id": event_id,
        "payment_id": order_id,
        "provider": "toss",
        "provider_event_type": event_type,
        "provider_status": status,
        "tx_id": str(data.get("paymentKey") or "").strip() or None,
    }
    if status == "DONE":
        amount = _as_int(data.get("totalAmount"))
        event = {**base, "type": "payment.approved"}
        if amount is not None:
            event["amount_krw"] = amount
        return event
    if status == "CANCELED":
        return {**base, "type": "payment.cancelled", "reason": "toss_canceled"}
    if status == "PARTIAL_CANCELED":
        total = _as_int(data.get("totalAmount"))
        balance = _as_int(data.get("balanceAmount"))
        if total is None or balance is None or total - balance <= 0:
            raise WebhookAdapterError(
                422,
                "invalid_payload",
                "토스페이먼츠 부분 취소 금액(totalAmount - balanceAmount)을 읽을 수 없어요",
            )
        return {
            **base,
            "type": "payment.refunded",
            "amount_krw": total - balance,
            "reason": "toss_partial_canceled",
            "note": "누적 취소 금액 기준(partial cancel snapshot)",
        }
    if status in ("ABORTED", "EXPIRED"):
        return {**base, "type": "payment.failed", "reason": f"toss_{status.lower()}"}
    if status in ("READY", "IN_PROGRESS", "WAITING_FOR_DEPOSIT"):
        return None
    raise WebhookAdapterError(
        422,
        "unsupported_event_type",
        f"토스페이먼츠 결제 상태를 아직 처리하지 않아요: {status or '(없음)'}",
        {
            "provider": "toss",
            "allowed_statuses": ["DONE", "CANCELED", "PARTIAL_CANCELED", "ABORTED", "EXPIRED"],
        },
    )


def _portone_amount(data: dict[str, Any]) -> int | None:
    direct = _as_int(data.get("amount_krw"))
    if direct is not None:
        return direct
    amount = data.get("amount")
    if isinstance(amount, dict):
        total = _as_int(amount.get("total"))
        if total is not None:
            return total
    cancellation = data.get("cancellation")
    if isinstance(cancellation, dict):
        for key in ("totalAmount", "amount"):
            value = _as_int(cancellation.get(key))
            if value is not None:
                return value
    return _as_int(data.get("totalAmount"))


def normalize_portone_event(
    payload: dict[str, Any], *, webhook_id: str | None = None
) -> dict[str, Any]:
    """포트원 V2(2024-04-25) 웹훅 본문 → 내부 이벤트.

    - ``event_id``: ``portone:{webhook-id}`` (Standard Webhooks의 webhook-id는 재전송해도 같다)
    - 결제 이벤트 4종만 옮긴다. 빌링키·본인인증 등 나머지는 422 unsupported_event_type
    - 부분 취소는 취소 금액을 본문에서 읽을 수 없으면 422(금액 없이 전액 환불로 처리하지 않는다)
    """
    ptype = str(payload.get("type") or "").strip()
    internal = PORTONE_PAYMENT_EVENT_MAP.get(ptype)
    if internal is None:
        raise WebhookAdapterError(
            422,
            "unsupported_event_type",
            f"포트원 웹훅 이벤트를 아직 처리하지 않아요: {ptype or '(없음)'}",
            {
                "provider": "portone",
                "allowed_event_types": sorted(PORTONE_PAYMENT_EVENT_MAP),
            },
        )
    data = payload.get("data")
    if not isinstance(data, dict):
        raise WebhookAdapterError(422, "invalid_payload", "포트원 웹훅 본문에 data 객체가 없어요")
    payment_id = str(data.get("paymentId") or "").strip()
    if not payment_id:
        raise WebhookAdapterError(422, "invalid_payload", "포트원 웹훅 본문에 paymentId가 없어요")
    event_id = f"portone:{webhook_id or _canonical_hash(payload)}"
    event: dict[str, Any] = {
        "event_id": event_id,
        "type": internal,
        "payment_id": payment_id,
        "provider": "portone",
        "provider_event_type": ptype,
        "tx_id": str(data.get("transactionId") or "").strip() or None,
    }
    if internal == "payment.failed":
        event["reason"] = "portone_failed"
    elif internal == "payment.cancelled":
        event["reason"] = "portone_cancelled"
    elif internal == "payment.refunded":
        amount = _as_int(
            (data.get("cancellation") or {}).get("totalAmount")
            if isinstance(data.get("cancellation"), dict)
            else None
        )
        if amount is None:
            amount = _as_int(data.get("amount_krw"))
        if amount is None:
            raise WebhookAdapterError(
                422,
                "invalid_payload",
                "포트원 부분 취소 웹훅에서 취소 금액을 읽을 수 없어요",
            )
        event["amount_krw"] = amount
        event["reason"] = "portone_partial_cancelled"
    elif internal == "payment.approved":
        amount = _portone_amount(data)
        if amount is not None:
            event["amount_krw"] = amount
    return event


__all__ = [
    "PORTONE_ID_HEADER",
    "PORTONE_PAYMENT_EVENT_MAP",
    "PORTONE_SIGNATURE_HEADER",
    "PORTONE_TIMESTAMP_HEADER",
    "TOLERANCE_SECONDS",
    "TOSS_SIGNATURE_HEADER",
    "TOSS_SUPPORTED_EVENTS",
    "TOSS_TIME_HEADER",
    "TOSS_TRANSMISSION_ID_HEADER",
    "WebhookAdapterError",
    "normalize_portone_event",
    "normalize_toss_event",
    "verify_portone_signature",
    "verify_toss_signature",
]
