"""본전 영수증 생성 + 계약 생애주기 타임라인.

본전 영수증 (``build_receipt``)
- C안 장부/영수증 리듬: 문서 번호 · 기준일 → 장부 행 → 확인 근거 → 발급 안내.
- **확인(confirmed)** 과 **추정(estimated)** 을 행마다 분리 표시하고, 성격이 다른 금액은
  하나로 더하지 않는다(``totals_policy.combined_total_allowed = False``).
- 실제 결제 금액은 ``pass.payment.amount``, 계약서상 금액은 ``pass.contract.price`` 로
  따로 보여 준다(둘이 다르면 차이를 확인된 값으로 표시).
- 회당 단가·본전 진행률은 저장값이 아니라 결제·횟수에서 결정형(Decimal)으로 계산한다.
- 모르는 값(총 횟수·사용 횟수·만료일 등)이 있으면 숫자를 지어내지 않고 ``None`` + 이유.
- 소멸 위험은 ``twin.service.infer_weekly_uses`` 의 같은 사용 속도 추정을 재사용한다.

생애주기 타임라인 (``build_lifecycle``)
- 세션 저장소에 **실제로 있는 기록**만 시간순으로 보여 준다:
  계약·결제일, 등록 스냅샷, 문서 인식 확정, 사용 기록 로그, 계약 버전 변경(연장·변경),
  공지 사건·요청서 처리 기록, 양도 검토, 환불 예정·응답·해결 기록, 이벤트 장부, 만료일.
- 기록이 없는 단계는 빈 목록으로 두고 **가짜 이벤트를 만들지 않는다**.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.p0b import contract_diff, prevention
from app.twin import service as twin_service
from app.v15.common import KST, as_date, now_kst

STAGES = (
    "registered",
    "usage",
    "pause_extend",
    "notice_change",
    "transfer",
    "refund",
    "payment",
    "expiry",
)

STAGE_LABEL = {
    "registered": "등록",
    "usage": "사용",
    "pause_extend": "휴회·연장",
    "notice_change": "공지·변경",
    "transfer": "양도",
    "refund": "환불",
    "payment": "결제",
    "expiry": "만료",
}

METHOD_LABEL = {
    "card_installment": "카드 할부",
    "card_lump_sum": "카드 일시불",
    "bank_transfer": "계좌이체",
    "cash": "현금",
}
ROUTE_LABEL = {
    "card_company": "카드사",
    "business": "업체",
    "consumer_agency": "소비자원",
    "successor": "승계 업체",
    "guarantor": "보증기관",
}
FIELD_LABEL = {
    "product_name": "상품명",
    "total_sessions": "총 횟수",
    "price": "계약 금액",
    "signed_on": "계약일",
    "expires_on": "만료일",
    "prepayment_guarantee": "선수금 보증",
}
RECORD_TITLE = {
    "draft_ready": "요청서 준비",
    "approved": "요청서 승인",
    "rejected": "요청서 거절",
    "invalidated": "요청서 무효",
    "edited": "요청서 수정",
    "mock_sent": "모의 발송함 저장",
}
RESOLUTION_TITLE = {
    "refund_received": "환불 입금 확인",
    "installment_stopped": "할부 청구 중지",
    "successor_accepted": "승계 수락",
    "claim_filed": "환불·분쟁 신청 접수",
}
REFUND_RESPONSE_TITLE = {
    "received": "환불 다 받음",
    "partial": "환불 일부 받음",
    "not_received": "아직 못 받음",
    "later": "나중에 확인",
}
LEDGER_EVENT_STAGE = {
    "pass_expiry": ("expiry", "유효기간 도래 알림"),
    "prepay_deadline": ("payment", "할부 청구일 도래"),
    "prepay_followup": ("notice_change", "요청서 발송 후 재확인"),
    "prepay_refund_check": ("refund", "환불 예정일 경과 확인 요청"),
}
LIFECYCLE_SOURCES_CHECKED = [
    "pass",
    "contract_snapshot",
    "pass_intake",
    "usage_log",
    "case",
    "notice",
    "record",
    "transfer_review",
    "refund_check",
    "event_ledger",
    "resolutions",
]


class ReceiptError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


# ---------------------------------------------------------------- 숫자 도우미


def _dec_div(numerator: int, denominator: int | None) -> Decimal | None:
    if denominator is None or denominator <= 0:
        return None
    return Decimal(int(numerator)) / Decimal(int(denominator))


def _round_won(value: Decimal | None) -> int | None:
    if value is None:
        return None
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _num2(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _remaining(total: int | None, used: int | None) -> int | None:
    if total is None or used is None:
        return None
    return max(total - used, 0)


def _won_text(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "미기재"
    return f"{int(value):,}원"


def _method_value(p) -> str:
    method = p.payment.method
    return method.value if hasattr(method, "value") else str(method)


def _method_label(p) -> str:
    return METHOD_LABEL.get(_method_value(p), _method_value(p))


def _day_iso(day: date) -> str:
    return datetime(day.year, day.month, day.day, tzinfo=KST).isoformat()


def _dt_iso(value: Any) -> str | None:
    """datetime/ISO 문자열 → KST ISO. 못 읽으면 None (시각을 지어내지 않는다)."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=KST)
    return value.astimezone(KST).isoformat()


# ---------------------------------------------------------------- 본전 영수증


def _refund_check_rows(store, pass_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for _doc_id, _v, body in store.list_docs("refund_check"):
        if body.get("pass_id") != pass_id:
            continue
        rows.append(body)
    rows.sort(key=lambda b: str(b.get("created_at") or ""))
    return rows


def _horizon_risk(
    *,
    remaining: int | None,
    unit_payment: Decimal | None,
    pace: Decimal | None,
    expires_on: date | None,
    as_of_d: date,
    horizon_days: int,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "horizon_days": horizon_days,
        "estimated_loss_krw": None,
        "at_risk_sessions": None,
        "expires_within_horizon": None,
        "verification": "estimated",
        "confirmed": False,
        "basis": "",
    }
    if remaining is None or unit_payment is None:
        base["basis"] = "남은 횟수나 실제 결제 단가를 몰라 소멸 위험을 계산하지 않았어요"
        return base
    if expires_on is None:
        base["expires_within_horizon"] = False
        base["basis"] = "만료일이 없어 기간 만료로 소멸하는 금액은 없어요"
        return base
    days_left = (expires_on - as_of_d).days
    if days_left < 0:
        base.update(
            at_risk_sessions=float(remaining),
            estimated_loss_krw=_round_won(unit_payment * remaining),
            expires_within_horizon=True,
            basis=(
                f"유효기간이 이미 {abs(days_left)}일 지나 남은 {remaining}회 전부가 소멸 위험(추정)"
            ),
        )
        return base
    if days_left > horizon_days:
        base.update(
            at_risk_sessions=0.0,
            estimated_loss_krw=0,
            expires_within_horizon=False,
            basis=f"만료까지 {days_left}일 남아 {horizon_days}일 안에 소멸하는 금액은 없어요",
        )
        return base
    if pace is None:
        base.update(
            expires_within_horizon=True,
            basis=(
                f"만료까지 {days_left}일 · 사용 속도를 알 수 없어 예상 소멸액은 계산하지 않았어요 "
                "(만료 시 최대 위험액은 따로 표시)"
            ),
        )
        return base
    to_expiry = pace * Decimal(days_left) / Decimal(7)
    at_risk = max(Decimal(remaining) - to_expiry, Decimal(0))
    base.update(
        at_risk_sessions=_num2(at_risk),
        estimated_loss_krw=_round_won(at_risk * unit_payment),
        expires_within_horizon=True,
        basis=(
            f"만료까지 {days_left}일 · 현재 속도(주 {_num2(pace)}회)면 약 {_num2(at_risk)}회가 "
            "만료 시 소멸 예상(추정)"
        ),
    )
    return base


def build_receipt(
    store,
    pass_id: str,
    *,
    as_of: date | None = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """이용권 1개의 본전 영수증 JSON (확인·추정 분리, 합산 금지)."""
    p = store.get_pass(pass_id)
    if p is None:
        raise ReceiptError(404, "pass_not_found", f"이용권 없음: {pass_id}")
    as_of_d = as_date(as_of) or now_kst().date()
    issued = (now_dt or now_kst()).astimezone(KST).isoformat()

    contract = p.contract
    payment = p.payment
    usage = p.usage
    total = contract.total_sessions
    used = usage.used_sessions
    remaining = _remaining(total, used)
    amount = int(payment.amount)
    price = int(contract.price) if contract.price is not None else None

    logs = prevention.usage_logs(store, pass_id)
    snapshots = contract_diff.list_versions(store, pass_id)
    refund_checks = _refund_check_rows(store, pass_id)

    # ---- 회당 단가 (결정형 계산, 저장값 아님)
    unit_payment = _dec_div(amount, total)
    unit_contract = _dec_div(price, total) if price is not None else None
    unit_realized = _dec_div(amount, used) if used else None
    per_session = {
        "payment_per_session_krw": _round_won(unit_payment),
        "contract_per_session_krw": _round_won(unit_contract),
        "realized_per_session_krw": _round_won(unit_realized),
        "verification": "confirmed",
        "basis": (
            "실제 결제 금액 ÷ 총 횟수 / 계약서상 금액 ÷ 총 횟수 / "
            "실제 결제 금액 ÷ 지금까지 사용 횟수"
        ),
        "note": (
            "회당 단가는 저장값이 아니라 결제·횟수에서 계산한 값이에요. "
            "사용 횟수가 0이거나 총 횟수를 모르면 계산하지 않아요."
        ),
    }

    # ---- 사용 속도·본전 (twin의 결정형 추정 재사용)
    pace, pace_source, pace_basis = twin_service.infer_weekly_uses(p, logs, as_of_d)
    break_even: dict[str, Any] = {
        "target_sessions": total,
        "used_sessions": used,
        "remaining_sessions_to_break_even": remaining,
        "progress_pct": None,
        "achieved": None,
        "weekly_uses_required": None,
        "possible_before_expiry": None,
        "basis": "",
    }
    if total is None or used is None:
        break_even["basis"] = "총 횟수나 사용 횟수를 몰라 본전 진행률을 계산하지 않았어요"
    else:
        break_even["progress_pct"] = min(100, (used * 100) // total) if total > 0 else 100
        break_even["achieved"] = used >= total
        sim = twin_service.simulate_pass(p, as_of=as_of_d, usage_logs=logs)
        sim_be = sim.get("break_even") or {}
        break_even["weekly_uses_required"] = sim_be.get("weekly_uses_required")
        break_even["possible_before_expiry"] = sim_be.get("possible_before_expiry")
        break_even["basis"] = sim_be.get("basis") or (
            f"총 {total}회 중 {used}회 사용 · 남은 {remaining}회"
        )

    # ---- 절약·소멸 위험 (확인과 추정을 나눈다)
    price_difference = (price - amount) if price is not None else None
    confirmed_savings = max(price_difference, 0) if price_difference is not None else None
    used_value = (
        _round_won(unit_payment * used) if unit_payment is not None and used is not None else None
    )
    remaining_value = (
        _round_won(unit_payment * remaining)
        if unit_payment is not None and remaining is not None
        else None
    )
    expires_on = contract.expires_on
    days_left = (expires_on - as_of_d).days if expires_on is not None else None
    expired = (days_left < 0) if days_left is not None else None
    max_risk = (
        _round_won(unit_payment * remaining)
        if unit_payment is not None and remaining is not None and expires_on is not None
        else None
    )
    risk_30 = _horizon_risk(
        remaining=remaining,
        unit_payment=unit_payment,
        pace=pace,
        expires_on=expires_on,
        as_of_d=as_of_d,
        horizon_days=30,
    )
    risk_90 = _horizon_risk(
        remaining=remaining,
        unit_payment=unit_payment,
        pace=pace,
        expires_on=expires_on,
        as_of_d=as_of_d,
        horizon_days=90,
    )
    savings = {
        "confirmed_savings_krw": confirmed_savings,
        "contract_price_krw": price,
        "actual_payment_krw": amount,
        "price_difference_krw": price_difference,
        "confirmed_basis": (
            "계약서상 금액 − 실제 결제 금액 (양수면 실제로 덜 낸 금액, 확인된 값)"
            if price is not None
            else "계약서상 금액이 없어 확인된 절약을 계산하지 않았어요"
        ),
        "estimated_used_value_krw": used_value,
        "estimated_remaining_value_krw": remaining_value,
        "estimated_basis": (
            "실제 결제 금액 ÷ 총 횟수 × 사용/남은 횟수 (단순 배분 추정 — 회수 금액 아님)"
        ),
        "mixed_total_allowed": False,
    }
    expiry_risk = {
        "as_of": as_of_d.isoformat(),
        "expires_on": expires_on.isoformat() if expires_on else None,
        "days_left": days_left,
        "expired": expired,
        "remaining_sessions": remaining,
        "max_risk_if_unused_krw": max_risk,
        "max_risk_basis": (
            "아무것도 더 쓰지 않을 경우 만료 시 소멸 위험 상한(실제 결제 단가 기준 추정)"
        ),
        "horizon_30d": risk_30,
        "horizon_90d": risk_90,
        "pace_weekly_uses": _num2(pace),
        "pace_source": pace_source,
        "pace_basis": pace_basis,
        "verification": "estimated",
        "confirmed": False,
        "nonexpiring_note": (
            "만료일이 없으면 기간 만료로 소멸하는 금액은 없어요." if expires_on is None else None
        ),
    }

    # ---- 확인된 사실 (confirmed)
    refund_items: list[dict[str, Any]] = []
    for body in refund_checks:
        refund_items.append(
            {
                "case_id": body.get("case_id"),
                "status": body.get("status"),
                "expected_refund_on": body.get("expected_refund_on"),
                "expected_refund_amount_krw": body.get("expected_refund_amount"),
                "received_amount_krw": body.get("received_amount"),
                "remaining_amount_krw": body.get("remaining_amount"),
                "responded_at": body.get("responded_at"),
                "verification": "confirmed",
                "source": "refund_check",
            }
        )
    received_values = [
        int(x["received_amount_krw"])
        for x in refund_items
        if isinstance(x.get("received_amount_krw"), int)
    ]
    confirmed = {
        "payment": {
            "amount_krw": amount,
            "method": _method_value(p),
            "method_label": _method_label(p),
            "paid_on": payment.paid_on.isoformat(),
            "card_label": payment.card_label,
            "installment": (
                payment.installment.model_dump(mode="json") if payment.installment else None
            ),
            "verification": "confirmed",
            "source": "pass.payment",
        },
        "contract": {
            "product_name": contract.product_name,
            "total_sessions": total,
            "price_krw": price,
            "signed_on": contract.signed_on.isoformat(),
            "expires_on": expires_on.isoformat() if expires_on else None,
            "prepayment_guarantee": contract.prepayment_guarantee.value,
            "version": contract.version,
            "verification": "confirmed",
            "source": "pass.contract",
        },
        "usage": {
            "used_sessions": used,
            "total_sessions": total,
            "remaining_sessions": remaining,
            "last_used_on": usage.last_used_on.isoformat() if usage.last_used_on else None,
            "usage_log_count": len(logs),
            "latest_log": logs[-1] if logs else None,
            "log_vias": sorted({str(r.get("via")) for r in logs if r.get("via")}),
            "verification": "confirmed",
            "verification_source": "usage_log" if logs else "pass.usage",
            "source": "pass.usage + usage_log",
            "note": "이용권에 저장된 사용 기록이에요. 센터의 최종 출입 기록과 다를 수 있어요.",
        },
        "refunds": {
            "items": refund_items,
            "received_total_krw": sum(received_values) if received_values else None,
            "verification": "confirmed",
            "note": "사용자가 환불 확인에 응답해 확인된 수령액만 더해요.",
        },
        "resolutions": [
            {
                "kind": r.kind.value,
                "route": r.route.value,
                "recorded_at": _dt_iso(r.recorded_at),
                "note": r.note,
                "settles_all": bool(r.settles_all),
                "verification": "confirmed",
                "source": "pass.resolutions",
            }
            for r in p.resolutions
        ],
    }

    # ---- C안 장부 행 (각 행은 따로 보며 합산하지 않는다)
    ledger: list[dict[str, Any]] = [
        {
            "id": "actual_payment",
            "label": "실제 결제 금액",
            "amount_krw": amount,
            "kind": "paid",
            "verification": "confirmed",
            "source": "pass.payment.amount",
            "basis": f"{_method_label(p)} · 결제일 {payment.paid_on.isoformat()}",
        }
    ]
    if price is not None:
        diff_note = (
            f" · 실제 결제와 차이 {price_difference:,}원"
            if price_difference not in (None, 0)
            else " · 실제 결제와 같음"
        )
        ledger.append(
            {
                "id": "contract_price",
                "label": "계약서상 금액",
                "amount_krw": price,
                "kind": "contracted",
                "verification": "confirmed",
                "source": "pass.contract.price",
                "basis": "계약서에 적힌 금액" + diff_note,
            }
        )
    if used_value is not None:
        ledger.append(
            {
                "id": "used_value_estimate",
                "label": "지금까지 쓴 만큼의 추정 가치",
                "amount_krw": used_value,
                "kind": "estimated",
                "verification": "estimated",
                "source": "실제 결제 금액 ÷ 총 횟수 × 사용 횟수",
                "basis": f"{used}회 사용 기준(단순 배분 추정)",
            }
        )
    if remaining_value is not None:
        ledger.append(
            {
                "id": "remaining_value_estimate",
                "label": "남은 횟수 추정 가치",
                "amount_krw": remaining_value,
                "kind": "estimated",
                "verification": "estimated",
                "source": "실제 결제 금액 ÷ 총 횟수 × 남은 횟수",
                "basis": f"남은 {remaining}회 기준(단순 배분 추정, 환불 가능액 아님)",
            }
        )
    if risk_90.get("estimated_loss_krw") is not None:
        ledger.append(
            {
                "id": "expiry_risk_90d",
                "label": "90일 안 만료 시 소멸 위험(추정)",
                "amount_krw": risk_90["estimated_loss_krw"],
                "kind": "estimated",
                "verification": "estimated",
                "source": "contract.expires_on + 사용 속도 추정",
                "basis": risk_90.get("basis") or "",
            }
        )

    totals_policy = {
        "combined_total_allowed": False,
        "rows_are_not_additive": True,
        "note": (
            "확인된 금액과 추정 금액은 성격이 달라 하나로 더하지 않아요. 장부의 각 행을 "
            "따로 봐 주세요. '쓴 만큼의 추정 가치'와 '남은 횟수 추정 가치'는 결제액을 "
            "나눠 본 추정일 뿐 회수 금액이 아니에요."
        ),
        "actual_payment_krw": amount,
        "estimated_total_krw": None,
        "confirmed_refunds_received_krw": confirmed["refunds"]["received_total_krw"],
    }

    # ---- 확인 근거 (근거를 종류·출처별로 분리)
    evidence: list[dict[str, Any]] = [
        {
            "id": "pass.contract",
            "label": "계약 조건",
            "source": "pass.contract",
            "verification": "confirmed",
            "record_ref": f"{pass_id}:contract:v{contract.version}",
            "summary": (
                f"{contract.product_name} · 총 {total if total is not None else '미기재'}회 · "
                f"계약서상 {_won_text(price)} · 계약일 {contract.signed_on.isoformat()} · "
                f"만료일 {expires_on.isoformat() if expires_on else '미기재'}"
            ),
        },
        {
            "id": "pass.payment",
            "label": "실제 결제 기록",
            "source": "pass.payment",
            "verification": "confirmed",
            "summary": (f"{_method_label(p)} {amount:,}원 · 결제일 {payment.paid_on.isoformat()}"),
        },
        {
            "id": "pass.usage",
            "label": "사용 횟수 기록",
            "source": "pass.usage",
            "verification": "confirmed",
            "summary": (
                f"누적 {used if used is not None else '미기재'}회"
                + (
                    f" · 마지막 사용일 {usage.last_used_on.isoformat()}"
                    if usage.last_used_on
                    else ""
                )
            ),
        },
    ]
    if logs:
        evidence.append(
            {
                "id": "usage_log",
                "label": "사용 기록 로그",
                "source": "usage_log",
                "verification": "confirmed",
                "count": len(logs),
                "latest_on": logs[-1].get("on"),
                "vias": sorted({str(r.get("via")) for r in logs if r.get("via")}),
                "summary": f"실제 사용 기록 로그 {len(logs)}건",
            }
        )
    if snapshots:
        evidence.append(
            {
                "id": "contract_snapshot",
                "label": "계약 버전 스냅샷",
                "source": "contract_snapshot",
                "verification": "confirmed",
                "versions": [v["version"] for v in snapshots],
                "summary": f"계약 스냅샷 v{', v'.join(str(v['version']) for v in snapshots)}",
            }
        )
    if refund_items:
        evidence.append(
            {
                "id": "refund_check",
                "label": "환불 확인 기록",
                "source": "refund_check",
                "verification": "confirmed",
                "count": len(refund_items),
                "summary": f"환불 확인 기록 {len(refund_items)}건",
            }
        )
    evidence.append(
        {
            "id": "expiry_risk_estimate",
            "label": "만료 소멸 위험 추정",
            "source": "contract.expires_on + usage pace",
            "verification": "estimated",
            "summary": (risk_90.get("basis") or "만료일·사용 속도가 있어야 추정할 수 있어요"),
        }
    )

    business_name = f"{p.business.name} {p.business.branch or ''}".strip()
    return {
        "schema_version": "pass_receipt.v1",
        "document_no": f"RCPT-{pass_id}-{as_of_d.strftime('%Y%m%d')}",
        "kind": "pass_breakeven_receipt",
        "title": "본전 영수증",
        "pass_id": pass_id,
        "issued_at": issued,
        "as_of": as_of_d.isoformat(),
        "business_name": business_name,
        "product_name": contract.product_name,
        "pass": {
            "pass_id": pass_id,
            "business_name": p.business.name,
            "branch": p.business.branch,
            "product_name": contract.product_name,
            "contract_version": contract.version,
            "signed_on": contract.signed_on.isoformat(),
            "paid_on": payment.paid_on.isoformat(),
            "total_sessions": total,
            "used_sessions": used,
            "remaining_sessions": remaining,
            "expires_on": expires_on.isoformat() if expires_on else None,
            "days_left": days_left,
            "expired": expired,
        },
        "confirmed": confirmed,
        "per_session": per_session,
        "break_even": break_even,
        "savings": savings,
        "expiry_risk": expiry_risk,
        "ledger": ledger,
        "totals_policy": totals_policy,
        "evidence": evidence,
        "hypothesis_note": None,
        "notes": [
            "모든 금액은 원(KRW) 단위이며 저장값과 결정형 계산으로만 만들었어요.",
            "확인(confirmed)과 추정(estimated)은 성격이 달라 합산하지 않아요.",
            "이 영수증은 이용권 1개 기준이며 다른 이용권·차용금·환불과 합치지 않아요.",
        ],
    }


# ---------------------------------------------------------------- 생애주기 타임라인


def _field_change_text(change: dict[str, Any]) -> str:
    field = change.get("field")
    label = FIELD_LABEL.get(str(field), str(field))
    before, after = change.get("before"), change.get("after")

    def fmt(value: Any) -> str:
        if value is None:
            return "미기재"
        if field == "price" and isinstance(value, (int, float)):
            return f"{int(value):,}원"
        if field == "total_sessions" and isinstance(value, (int, float)):
            return f"{int(value)}회"
        return str(value)

    return f"{label} {fmt(before)} → {fmt(after)}"


def build_lifecycle(
    store,
    pass_id: str,
    *,
    as_of: date | None = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """계약 생애주기 타임라인 — 저장소에 실제로 있는 기록만 시간순으로."""
    p = store.get_pass(pass_id)
    if p is None:
        raise ReceiptError(404, "pass_not_found", f"이용권 없음: {pass_id}")
    as_of_d = as_date(as_of) or now_kst().date()
    generated = (now_dt or now_kst()).astimezone(KST).isoformat()

    seq = 0
    entries: list[tuple[tuple[bool, str, int], dict[str, Any]]] = []

    def add(
        stage: str,
        typ: str,
        title: str,
        detail: str,
        *,
        at: str | None,
        source: dict[str, Any],
        verification: str = "confirmed",
        status: str = "occurred",
        event_date: str | None = None,
        time_known: bool = True,
        **extra: Any,
    ) -> None:
        nonlocal seq
        seq += 1
        date_str = event_date or (at[:10] if at else None)
        item = {
            "id": f"ev-{seq:02d}",
            "seq": seq,
            "stage": stage,
            "type": typ,
            "title": title,
            "detail": detail,
            "at": at,
            "date": date_str,
            "time_known": bool(time_known and at is not None),
            "verification": verification,
            "status": status,
            "source": source,
            **extra,
        }
        entries.append(((at is None, at or "", seq), item))

    contract = p.contract
    total = contract.total_sessions
    used = p.usage.used_sessions
    remaining = _remaining(total, used)

    # 1) 등록 — 계약일·결제일 (저장된 날짜 그대로)
    add(
        "registered",
        "contract_signed",
        "계약일",
        f"계약서에 적힌 계약일 {contract.signed_on.isoformat()}",
        at=_day_iso(contract.signed_on),
        source={"kind": "pass", "id": pass_id, "field": "contract.signed_on"},
        event_date=contract.signed_on.isoformat(),
        time_known=False,
    )
    add(
        "registered",
        "payment_paid",
        "결제일",
        f"{_method_label(p)} {int(p.payment.amount):,}원 결제 기록",
        at=_day_iso(p.payment.paid_on),
        source={"kind": "pass", "id": pass_id, "field": "payment.paid_on"},
        event_date=p.payment.paid_on.isoformat(),
        time_known=False,
    )

    # 2) 계약 버전 스냅샷 (등록 기록 + 버전 간 변경)
    snapshots: list[dict[str, Any]] = []
    for doc_id, _v, body in store.list_docs(contract_diff.SNAPSHOT):
        if body.get("pass_id") == pass_id and isinstance(body.get("contract"), dict):
            snapshots.append(
                {
                    "doc_id": doc_id,
                    "version": int(body.get("version") or 0),
                    "saved_at": body.get("saved_at"),
                    "contract": body["contract"],
                }
            )
    snapshots.sort(key=lambda s: s["version"])
    if snapshots:
        first = snapshots[0]
        first_at = _dt_iso(first.get("saved_at")) or _day_iso(contract.signed_on)
        add(
            "registered",
            "registered",
            "이용권 등록",
            f"계약 v{first['version']} 스냅샷 저장 (등록 기록)",
            at=first_at,
            source={"kind": "contract_snapshot", "id": first["doc_id"], "field": "saved_at"},
            time_known=_dt_iso(first.get("saved_at")) is not None,
            contract_version=first["version"],
        )
    for prev, cur in zip(snapshots, snapshots[1:], strict=False):
        diff = contract_diff.diff_contracts(dict(prev["contract"]), dict(cur["contract"]))
        at = _dt_iso(cur.get("saved_at"))
        field_changes = list(diff.get("field_changes") or [])
        extends = []
        others = []
        for change in field_changes:
            field = change.get("field")
            before, after = change.get("before"), change.get("after")
            is_extend = bool(
                field == "expires_on" and after and (not before or str(after) > str(before))
            )
            if is_extend:
                extends.append(change)
            else:
                others.append(change)
        for change in extends:
            add(
                "pause_extend",
                "expires_extended",
                "유효기간 연장",
                f"만료일 {change.get('before') or '미기재'} → {change.get('after')}",
                at=at,
                source={"kind": "contract_snapshot", "id": cur["doc_id"], "field": "expires_on"},
                time_known=at is not None,
                contract_version=cur["version"],
                before=change.get("before"),
                after=change.get("after"),
            )
        clauses = diff.get("clauses") or {}
        clause_counts = {
            "added": len(clauses.get("added") or []),
            "removed": len(clauses.get("removed") or []),
            "changed": len(clauses.get("changed") or []),
        }
        if others or any(clause_counts.values()):
            parts = [_field_change_text(c) for c in others]
            if any(clause_counts.values()):
                parts.append(
                    f"조항 추가 {clause_counts['added']}·삭제 {clause_counts['removed']}·"
                    f"수정 {clause_counts['changed']}"
                )
            add(
                "notice_change",
                "contract_changed",
                f"계약 변경 (v{prev['version']} → v{cur['version']})",
                " · ".join(parts),
                at=at,
                source={"kind": "contract_snapshot", "id": cur["doc_id"]},
                time_known=at is not None,
                contract_version=cur["version"],
                changes=others,
                clause_changes=clause_counts,
            )

    # 3) 문서 인식으로 등록 확정된 기록
    for doc_id, _v, body in store.list_docs("pass_intake"):
        if body.get("pass_id") != pass_id or not body.get("confirmed_at"):
            continue
        add(
            "registered",
            "intake_confirmed",
            "문서 인식으로 등록 확정",
            f"업로드 문서에서 읽은 값으로 등록 (파일 {body.get('filename') or '이름 없음'})",
            at=_dt_iso(body.get("confirmed_at")),
            source={"kind": "pass_intake", "id": doc_id},
        )

    # 4) 사용 기록 — usage_log 문서만 실제 기록으로 센다
    usage_rows: list[tuple[str, dict[str, Any]]] = [
        (doc_id, body)
        for doc_id, _v, body in store.list_docs(prevention.USAGE_LOG)
        if body.get("pass_id") == pass_id and body.get("used_sessions") is not None
    ]
    usage_rows.sort(key=lambda r: (r[1].get("on") or "", r[1].get("recorded_at") or ""))
    for doc_id, body in usage_rows:
        on = body.get("on")
        rec_at = _dt_iso(body.get("recorded_at"))
        at = rec_at
        if at is None and on:
            try:
                at = _day_iso(date.fromisoformat(str(on)))
            except ValueError:
                at = None
        via = body.get("via")
        via_text = {"api": "직접 기록", "family_share": "가족 공유 기록"}.get(
            str(via), str(via) if via else ""
        )
        detail = f"누적 {int(body['used_sessions'])}회 사용 기록"
        if via_text:
            detail += f" · {via_text}"
        add(
            "usage",
            "usage_logged",
            "사용 기록",
            detail,
            at=at,
            source={"kind": "usage_log", "id": doc_id},
            event_date=str(on) if on else None,
            time_known=rec_at is not None,
            used_sessions=int(body["used_sessions"]),
            on=on,
            via=via,
        )
    if not usage_rows and used:
        if p.usage.last_used_on is not None:
            add(
                "usage",
                "usage_recorded",
                "사용 기록",
                f"마지막 사용일 기준 누적 {used}회 사용 (사용 로그 없음)",
                at=_day_iso(p.usage.last_used_on),
                source={"kind": "pass", "id": pass_id, "field": "usage.last_used_on"},
                event_date=p.usage.last_used_on.isoformat(),
                time_known=False,
                used_sessions=used,
            )
        else:
            add(
                "usage",
                "usage_recorded",
                "사용 기록",
                f"누적 {used}회 사용 (기록 시점은 저장되지 않음)",
                at=None,
                source={"kind": "pass", "id": pass_id, "field": "usage.used_sessions"},
                time_known=False,
                used_sessions=used,
            )

    # 5) 공지 사건·요청서 처리 기록
    cases = sorted(store.list_cases(pass_id), key=lambda c: c.created_at)
    case_ids = set()
    for case in cases:
        case_ids.add(case.case_id)
        notice = store.get_notice(case.notice_id)
        at = _dt_iso(notice.received_at if notice is not None else None) or _dt_iso(case.created_at)
        excerpt = None
        if notice is not None:
            text = " ".join((notice.body or "").split())
            excerpt = text[:80] + ("…" if len(text) > 80 else "")
        add(
            "notice_change",
            "notice_case",
            f"공지 수신 · 판단 {case.decision.value}",
            case.summary,
            at=at,
            source={
                "kind": "case",
                "id": case.case_id,
                "notice_id": case.notice_id,
            },
            notice_id=case.notice_id,
            case_id=case.case_id,
            decision=case.decision.value,
            reasons=[r.value for r in case.reasons],
            notice_excerpt=excerpt,
        )
    for rec in store.list_records():
        if rec.case_id not in case_ids:
            continue
        rec_kind = rec.kind.value
        if rec_kind in ("notice_received", "decided"):
            continue  # 사건 이벤트가 이미 보여 준다 (같은 순간 중복 방지)
        add(
            "notice_change",
            f"record_{rec_kind}",
            RECORD_TITLE.get(rec_kind, f"처리 기록 ({rec_kind})"),
            rec.message,
            at=_dt_iso(rec.at),
            source={"kind": "record", "id": rec.record_id, "case_id": rec.case_id},
            record_kind=rec_kind,
        )

    # 6) 양도·양수 검토 기록
    for doc_id, _v, body in store.list_docs("transfer_review"):
        if body.get("pass_id") != pass_id:
            continue
        transferability = body.get("transferability") or {}
        add(
            "transfer",
            "transfer_review",
            "양도·양수 검토",
            str(transferability.get("label") or "양도·양수 읽기 전용 검토 기록"),
            at=_dt_iso(body.get("created_at")),
            source={"kind": "transfer_review", "id": doc_id},
            review_id=body.get("review_id") or doc_id,
            transferability_status=transferability.get("status"),
            read_only=True,
            transaction_performed=False,
        )

    # 7) 환불 — 해결 기록 + 환불 확인(예정일·응답)
    resolution_times = set()
    for r in p.resolutions:
        kind = r.kind.value
        at = _dt_iso(r.recorded_at)
        if kind == "refund_received" and at:
            resolution_times.add(at)
        route = r.route.value if hasattr(r.route, "value") else str(r.route)
        detail = ROUTE_LABEL.get(route, route)
        if r.note:
            detail += f" · {r.note}"
        add(
            "notice_change" if kind == "successor_accepted" else "refund",
            f"resolution_{kind}",
            RESOLUTION_TITLE.get(kind, kind),
            detail,
            at=at,
            source={
                "kind": "pass",
                "id": pass_id,
                "field": "resolutions",
                "detail": f"{kind}:{route}",
            },
            resolution_kind=kind,
            route=route,
            settles_all=bool(r.settles_all),
        )
    for doc_id, _v, body in store.list_docs("refund_check"):
        if body.get("pass_id") != pass_id:
            continue
        created_at = _dt_iso(body.get("created_at"))
        if created_at and body.get("expected_refund_on"):
            expected_amount = body.get("expected_refund_amount")
            detail = f"예정일 {body.get('expected_refund_on')}"
            if isinstance(expected_amount, int):
                detail += f" · 예상 환불액 {expected_amount:,}원"
            add(
                "refund",
                "refund_plan",
                "환불 예정일 기록",
                detail,
                at=created_at,
                source={"kind": "refund_check", "id": doc_id},
                case_id=body.get("case_id"),
                expected_refund_on=body.get("expected_refund_on"),
            )
        for response in body.get("history") or []:
            resp = response.get("response")
            resp_at = _dt_iso(response.get("at"))
            if resp in ("received", "partial") and resp_at in resolution_times:
                continue  # 같은 응답은 해결 기록(resolutions)이 이미 보여 준다 (중복 방지)
            pieces = []
            if response.get("received_amount") is not None:
                pieces.append(f"이번 수령 {int(response['received_amount']):,}원")
            if response.get("received_total") is not None:
                pieces.append(f"누적 {int(response['received_total']):,}원")
            if response.get("remaining_amount") is not None:
                pieces.append(f"남은 {int(response['remaining_amount']):,}원")
            add(
                "refund",
                f"refund_response_{resp}",
                REFUND_RESPONSE_TITLE.get(str(resp), f"환불 확인 응답 {resp}"),
                " · ".join(pieces) or "환불 확인 응답",
                at=resp_at,
                source={"kind": "refund_check", "id": doc_id, "field": "history"},
                case_id=body.get("case_id"),
                response=resp,
            )

    # 8) 공통 이벤트 장부(EventEnvelope) — 이 이용권에 붙은 것만
    for doc_id, _v, body in store.list_docs("events"):
        ref = body.get("ref") or {}
        if ref.get("kind") != "pass" or ref.get("ref_id") != pass_id:
            continue
        event_kind = str(body.get("kind") or "")
        if event_kind == "notice":
            continue  # 공지 사건(case)이 이미 보여 준다
        stage, title = LEDGER_EVENT_STAGE.get(event_kind, ("notice_change", f"이벤트 {event_kind}"))
        add(
            stage,
            f"event_{event_kind}",
            title,
            f"기록된 이벤트 ({body.get('source_kind') or 'internal'})",
            at=_dt_iso(body.get("occurred_at") or body.get("received_at")),
            source={"kind": "event_ledger", "id": doc_id},
            event_id=body.get("event_id"),
            event_kind=event_kind,
        )

    # 9) 만료일 — 계약서에 적힌 날짜 (지어낸 날짜 아님)
    if contract.expires_on is not None:
        exp_day = contract.expires_on
        passed = exp_day < as_of_d
        detail = f"계약서 기재 만료일 {exp_day.isoformat()}"
        if passed and remaining:
            detail += f" · 만료일이 지나 현재 기준 남은 {remaining}회가 남아 있어요"
        add(
            "expiry",
            "expires",
            "유효기간 만료일 도래" if passed else "유효기간 만료 예정",
            detail,
            at=_day_iso(exp_day),
            source={"kind": "pass", "id": pass_id, "field": "contract.expires_on"},
            event_date=exp_day.isoformat(),
            time_known=False,
            status="passed" if passed else "scheduled",
        )

    entries.sort(key=lambda pair: pair[0])
    timeline = [item for _key, item in entries]
    counts = {stage: 0 for stage in STAGES}
    for item in timeline:
        counts[item["stage"]] = counts.get(item["stage"], 0) + 1
    days_left = (contract.expires_on - as_of_d).days if contract.expires_on else None
    business_name = f"{p.business.name} {p.business.branch or ''}".strip()
    return {
        "schema_version": "pass_lifecycle.v1",
        "document_no": f"LIFE-{pass_id}-{as_of_d.strftime('%Y%m%d')}",
        "kind": "pass_lifecycle",
        "pass_id": pass_id,
        "issued_at": generated,
        "generated_at": generated,
        "as_of": as_of_d.isoformat(),
        "business_name": business_name,
        "product_name": contract.product_name,
        "schedule": {
            "signed_on": contract.signed_on.isoformat(),
            "paid_on": p.payment.paid_on.isoformat(),
            "expires_on": contract.expires_on.isoformat() if contract.expires_on else None,
            "days_left": days_left,
            "expired": (days_left < 0) if days_left is not None else None,
        },
        "event_count": len(timeline),
        "timeline": timeline,
        "stages": list(STAGES),
        "stage_labels": dict(STAGE_LABEL),
        "counts_by_stage": counts,
        "empty_stages": [stage for stage in STAGES if counts.get(stage, 0) == 0],
        "sources_checked": list(LIFECYCLE_SOURCES_CHECKED),
        "sources_with_events": sorted({item["source"]["kind"] for item in timeline}),
        "note": (
            "저장소에 실제로 기록된 사실만 시간순으로 보여요. "
            "기록이 없는 단계는 비워 두고 지어내지 않아요."
        ),
    }


__all__ = [
    "ReceiptError",
    "STAGES",
    "STAGE_LABEL",
    "build_lifecycle",
    "build_receipt",
]
