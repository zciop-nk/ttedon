"""환불 규칙 코드 강제 (B05 환불 신청 · 출시 체크리스트 P-11).

확정 전 가설이지만 **코드로 강제**한다. 안내 문구(``REFUND_POLICY_HYPOTHESIS``)만 있던
규칙을 실제 환불·PG 취소 API가 확인하도록 옮겼다.

- 상품은 결제 즉시 제공이 시작되는 디지털 콘텐츠(안심 점검 리포트)다.
- **유료 결과를 열람하기 전 + 결제 후 5분 이내**: 남은 금액 전액 환불 가능.
- **유료 결과를 한 번이라도 열람한 뒤**: 청약철회 제한 — PG 취소·환불 신청을 서버가 차단한다
  (409 ``refund_blocked_after_view`` + 사유·열람 시각). 결제한 본인이어도 막는다.
- **결제 후 5분이 지나고 아직 열람하지 않은 경우**: 자동 환불 창이 닫힌다
  (409 ``refund_window_expired``). 결제 오류·중복 결제는 문의로 수동 확인한다.
- 최대 14일(청약철회 예외 고지)은 안내값으로 함께 내려 준다.

"열람"은 결제한 본인이 유료 항목을 실제로 연 시점을 말한다.

- 점검 결과 조회 ``GET /api/check/{id}`` — 유료 항목이 열린 공개본(reveal)을 내려 준 때
- 유료 PDF 내려받기 ``GET /api/check/{id}/report.pdf`` · ``/pdf``

``POST /api/check/{id}/unlock``(잠금 해제)만 한 상태는 아직 열람 전이다. 잠금 해제는 결제 확인
뒤 저장된 데이터를 열어 두는 처리이고, 리포트 화면은 결제 성공 화면의 "열린 리포트 보기"로
들어가 ``GET /api/check/{id}``를 다시 부를 때 보인다. 그래서 결제 직후 리포트를 열지 않았다면
5분 안에는 전액 환불을 받을 수 있다.

모의(test_mode) 환불 API(``/refund``·paid ``/cancel``)는 실제 PG 호출이 없고 기존 테스트가
그 경로를 쓴다. 실제 돈이 나가는 경로 — ``POST /api/billing/payments/{id}/pg-cancel``과
새 환불 신청 ``POST /api/billing/payments/{id}/refund-request`` — 에서 이 규칙을 먼저 확인한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.v15.common import KST, now_kst

from .service import (
    CANCELLED,
    FAILED,
    PAID,
    PARTIALLY_REFUNDED,
    PENDING,
    REFUNDED,
    STATUS_LABEL,
    BillingError,
)

POLICY_VERSION = "2026-12-23.refund-v2"
FULL_REFUND_WINDOW_MINUTES = 5
MAX_DAYS = 14
ERROR_REFUND_WINDOW_HOURS = 24

REFUND_POLICY: dict[str, Any] = {
    "version": POLICY_VERSION,
    "hypothesis": True,
    "enforced": True,
    "summary": [
        f"유료 결과를 열람하기 전 · 결제 후 {FULL_REFUND_WINDOW_MINUTES}분 이내: 전액 환불",
        "유료 결과를 열람한 뒤: 디지털 콘텐츠 특성상 청약철회 제한(환불 차단)",
        f"결제 후 {FULL_REFUND_WINDOW_MINUTES}분이 지나고 미열람: 자동 환불 창 마감 · "
        "문의로 수동 확인",
        f"결제 오류·중복 결제는 {ERROR_REFUND_WINDOW_HOURS}시간 안에 문의로 확인",
        f"최대 {MAX_DAYS}일(청약철회 예외 고지) · 약관·법무 검토 전 가설",
    ],
    "full_refund_window_minutes": FULL_REFUND_WINDOW_MINUTES,
    "error_refund_window_hours": ERROR_REFUND_WINDOW_HOURS,
    "max_days": MAX_DAYS,
    "view_rule": (
        "점검 결과 조회(GET /api/check/{id}) 또는 유료 PDF 저장(report.pdf)으로 "
        "유료 항목을 내려 받은 시각을 열람으로 기록해요. 잠금 해제(POST unlock)만 한 "
        "상태는 열람 전이에요."
    ),
    "consumer_note": "14일 청약철회 예외(디지털 콘텐츠) 고지 필요(가설)",
}

COLLECTION_REFUND_REQUEST = "refund_request"


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=KST)
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=KST)


def _iso(moment: datetime | None = None) -> str:
    return (moment or now_kst()).astimezone(KST).isoformat()


# ---------------------------------------------------------------- 열람·연결 기록


def content_of(payment: dict[str, Any]) -> dict[str, Any]:
    """결제에 묶인 유료 결과와 열람 기록(없으면 빈 dict)."""
    content = payment.get("content")
    return dict(content) if isinstance(content, dict) else {}


def link_content(
    reg,
    *,
    payment_id: str,
    principal: str | None = None,
    kind: str = "check_report",
    content_id: str,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """유료 결과(점검 리포트)를 결제에 묶는다. 이미 묶여 있으면 그대로 둔다(멱등)."""
    moment = _iso(now)
    with reg.lock:
        payment = reg.get("payment", payment_id)
        if payment is None:
            return None
        if principal is not None and payment.get("owner_principal") != principal:
            return None
        content = content_of(payment)
        if content.get("kind") == kind and content.get("content_id") == content_id:
            return content
        if not content:
            content = {
                "kind": kind,
                "content_id": content_id,
                "linked_at": moment,
                "viewed_at": None,
                "views": 0,
                "view_channels": [],
            }
            payment["content"] = content
            payment["updated_at"] = moment
            reg.put("payment", payment_id, payment)
        return content


def record_content_view(
    reg,
    *,
    payment_id: str,
    principal: str | None = None,
    channel: str = "check_view",
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """유료 결과 열람 기록. 첫 열람 시각(``viewed_at``)은 바뀌지 않는다."""
    moment = _iso(now)
    with reg.lock:
        payment = reg.get("payment", payment_id)
        if payment is None:
            return None
        if principal is not None and payment.get("owner_principal") != principal:
            return None
        content = content_of(payment)
        if not content:
            content = {
                "kind": "check_report",
                "content_id": None,
                "linked_at": moment,
                "viewed_at": None,
                "views": 0,
                "view_channels": [],
            }
        if not content.get("viewed_at"):
            content["viewed_at"] = moment
        content["views"] = int(content.get("views") or 0) + 1
        channels = list(content.get("view_channels") or [])
        channels.append({"channel": channel, "at": moment})
        content["view_channels"] = channels[-20:]
        content["last_viewed_at"] = moment
        payment["content"] = content
        payment["updated_at"] = moment
        reg.put("payment", payment_id, payment)
        return content


# ---------------------------------------------------------------- 환불 규칙 판정


def _blocked(
    base: dict[str, Any],
    *,
    decision: str,
    reason_code: str,
    reason: str,
    http_status: int = 409,
) -> dict[str, Any]:
    return {
        **base,
        "allowed": False,
        "decision": decision,
        "reason_code": reason_code,
        "reason": reason,
        "http_status": http_status,
        "refund_amount_krw": 0,
    }


def evaluate_refund(payment: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """결제 1건의 환불 가능 여부를 정책으로 판정한다(읽기 전용).

    응답의 ``allowed``·``decision``·``reason_code``·``reason``이 화면과 API의 판단 근거다.
    """
    moment = now or now_kst()
    status = str(payment.get("status") or "")
    amount = int(payment.get("amount_krw") or 0)
    refunded = int(payment.get("refunded_krw") or 0)
    remaining = max(amount - refunded, 0)
    content = content_of(payment)
    viewed_at = content.get("viewed_at")
    paid_at = _parse_dt(payment.get("paid_at"))
    window_closes = (
        paid_at.astimezone(KST) + timedelta(minutes=FULL_REFUND_WINDOW_MINUTES)
        if paid_at is not None
        else None
    )
    seconds_remaining = (
        max(int((window_closes - moment.astimezone(KST)).total_seconds()), 0)
        if window_closes is not None
        else 0
    )
    base: dict[str, Any] = {
        "payment_id": payment.get("payment_id"),
        "plan_id": payment.get("plan_id"),
        "status": status,
        "status_label": STATUS_LABEL.get(status, status),
        "amount_krw": amount,
        "refunded_krw": refunded,
        "refundable_krw": remaining,
        "test_mode": bool(payment.get("test_mode")),
        "real_payment": bool(payment.get("real_payment")),
        "paid_at": payment.get("paid_at"),
        "content": {
            "kind": content.get("kind"),
            "content_id": content.get("content_id"),
            "linked_at": content.get("linked_at"),
            "viewed": bool(viewed_at),
            "viewed_at": viewed_at,
            "views": int(content.get("views") or 0),
        },
        "window_minutes": FULL_REFUND_WINDOW_MINUTES,
        "window_closes_at": _iso(window_closes) if window_closes is not None else None,
        "seconds_remaining": seconds_remaining,
        "policy_version": POLICY_VERSION,
        "policy": REFUND_POLICY,
        "checked_at": _iso(moment),
    }
    if status not in (PAID, PARTIALLY_REFUNDED):
        if status == REFUNDED or remaining <= 0:
            return _blocked(
                base,
                decision="already_refunded",
                reason_code="already_refunded",
                reason="이미 전액 환불된 결제예요",
                http_status=409,
            )
        if status == PENDING:
            return _blocked(
                base,
                decision="not_paid",
                reason_code="payment_not_paid",
                reason="아직 결제가 승인되지 않아 환불할 금액이 없어요",
                http_status=409,
            )
        if status in (CANCELLED, FAILED):
            return _blocked(
                base,
                decision="not_paid",
                reason_code=f"payment_{status}",
                reason=(f"'{STATUS_LABEL.get(status, status)}' 결제는 환불할 수 없어요"),
                http_status=409,
            )
        return _blocked(
            base,
            decision="blocked_status",
            reason_code="invalid_transition",
            reason=f"'{STATUS_LABEL.get(status, status)}' 결제는 환불할 수 없어요",
            http_status=409,
        )
    if remaining <= 0:
        return _blocked(
            base,
            decision="already_refunded",
            reason_code="already_refunded",
            reason="이미 전액 환불된 결제예요",
            http_status=409,
        )
    if viewed_at:
        return _blocked(
            base,
            decision="blocked_after_view",
            reason_code="refund_blocked_after_view",
            reason=(
                "유료 결과를 이미 열람해서 환불할 수 없어요. "
                "결제 즉시 제공되는 디지털 콘텐츠는 열람한 뒤 청약철회가 제한돼요"
            ),
            http_status=409,
        )
    if paid_at is None or window_closes is None:
        return _blocked(
            base,
            decision="blocked_window_unknown",
            reason_code="refund_window_unknown",
            reason=(
                "결제 승인 시각을 확인할 수 없어 자동 환불을 진행하지 않아요. 문의로 확인해 주세요"
            ),
            http_status=409,
        )
    if moment.astimezone(KST) > window_closes:
        return _blocked(
            base,
            decision="blocked_window_expired",
            reason_code="refund_window_expired",
            reason=(
                f"결제 후 {FULL_REFUND_WINDOW_MINUTES}분 안에 열람하지 않은 경우에만 "
                "자동 환불할 수 있어요. 결제 오류·중복 결제는 문의로 확인해 주세요"
            ),
            http_status=409,
        )
    return {
        **base,
        "allowed": True,
        "decision": "full_refund_allowed",
        "reason_code": None,
        "reason": (
            f"아직 유료 결과를 열람하지 않았고 결제 후 {FULL_REFUND_WINDOW_MINUTES}분 안이라 "
            "전액 환불할 수 있어요"
        ),
        "http_status": 200,
        "refund_amount_krw": remaining,
    }


def assert_refund_allowed(
    payment: dict[str, Any], *, now: datetime | None = None
) -> dict[str, Any]:
    """환불이 막혀 있으면 ``BillingError``(409 + 사유·열람 시각)를 던진다."""
    verdict = evaluate_refund(payment, now=now)
    if verdict["allowed"]:
        return verdict
    raise BillingError(
        int(verdict["http_status"]),
        str(verdict["reason_code"]),
        str(verdict["reason"]),
        {
            "decision": verdict["decision"],
            "policy_version": verdict["policy_version"],
            "window_minutes": verdict["window_minutes"],
            "viewed": verdict["content"]["viewed"],
            "viewed_at": verdict["content"]["viewed_at"],
            "paid_at": verdict["paid_at"],
            "window_closes_at": verdict["window_closes_at"],
            "refundable_krw": verdict["refundable_krw"],
            "payment_id": verdict["payment_id"],
        },
    )


__all__ = [
    "COLLECTION_REFUND_REQUEST",
    "ERROR_REFUND_WINDOW_HOURS",
    "FULL_REFUND_WINDOW_MINUTES",
    "MAX_DAYS",
    "POLICY_VERSION",
    "REFUND_POLICY",
    "assert_refund_allowed",
    "content_of",
    "evaluate_refund",
    "link_content",
    "record_content_view",
]
