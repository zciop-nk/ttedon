"""돈의 디지털 트윈 — 분야별 분리 집계와 결정형 미래 시뮬레이션.

핵심 원칙
- 이용권 잔여가치·받을 차용금·갚을 차용금·환불 예정액은 서로 다른 돈이라 **합산하지 않는다**.
  각 섹션은 자체 합계·근거 레코드 ID·산식만 가진다.
- 시뮬레이션은 AI·무작위 없이 순수 계산(Decimal, 반올림 규칙 고정)으로만 만든다.
  만료일이나 사용 기록이 없으면 숫자를 지어내지 않고 ``None`` + 이유를 남긴다.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.loans import service as loan_service
from app.p0b import prevention
from app.schemas import LoanRole, LoanStatus, Pass
from app.v15 import monthly_report as mr
from app.v15 import transfer_review as tr
from app.v15.common import as_date, now_kst
from app.verify import money as money_verify

SCENARIO_FACTORS: dict[str, Decimal] = {
    "current_pace": Decimal("1"),
    "reduced": Decimal("0.5"),
    "pause": Decimal("0"),
}
ALT_ORDER = ("continue", "pause", "transfer", "refund")
ALT_LABEL = {
    "continue": "계속 쓰기",
    "pause": "휴회",
    "transfer": "양도",
    "refund": "해지·환불",
}


class TwinError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def _d(value: Any) -> Decimal:
    return Decimal(str(value))


def _won(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _num2(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------- 분리 집계


def _pass_items(store, as_of: date) -> tuple[list[dict[str, Any]], int, int, list[dict[str, Any]]]:
    items: list[dict[str, Any]] = []
    valued = 0
    unknown = 0
    at_risk: list[dict[str, Any]] = []
    for p in store.list_passes():
        summary = money_verify.summarize(p)
        value = summary.unused_value
        remaining = summary.remaining_sessions
        item = {
            "record_id": p.pass_id,
            "record_type": "pass",
            "label": f"{p.business.name} {p.business.branch or ''}".strip(),
            "product_name": p.contract.product_name,
            "remaining_sessions": remaining,
            "value_krw": value,
            "estimated": True,
            "basis": summary.basis or "총 결제금액과 남은 횟수가 확인돼야 계산할 수 있어요",
            "expires_on": p.contract.expires_on.isoformat() if p.contract.expires_on else None,
            "days_left": ((p.contract.expires_on - as_of).days if p.contract.expires_on else None),
        }
        items.append(item)
        if value is None:
            unknown += 1
        else:
            valued += 1
        if p.contract.expires_on is not None and remaining and value is not None:
            days_left = (p.contract.expires_on - as_of).days
            if 0 <= days_left <= 30:
                at_risk.append(
                    {
                        "record_id": p.pass_id,
                        "record_type": "pass",
                        "label": item["label"],
                        "remaining_sessions": remaining,
                        "value_krw": value,
                        "expires_on": p.contract.expires_on.isoformat(),
                        "days_left": days_left,
                        "estimated": True,
                        "basis": "30일 안에 만료되는 이용권의 남은 횟수 단순 환산 (확정 아님)",
                    }
                )
    return items, valued, unknown, at_risk


def _loan_sections(store) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {"receivable": [], "payable": []}
    for loan in loan_service.list_loans(store):
        if loan.status in (LoanStatus.COMPLETED, LoanStatus.CANCELLED):
            continue
        bal = loan_service.balance(loan)
        if bal is not None and bal <= 0:
            continue
        key = "receivable" if loan.role is LoanRole.LENDER else "payable"
        out[key].append(
            {
                "record_id": loan.loan_id,
                "record_type": "loan",
                "label": "빌려준 돈" if key == "receivable" else "빌린 돈",
                "counterparty_ref": loan.counterparty_ref,
                "due_on": loan.due_on.isoformat() if loan.due_on else None,
                "value_krw": bal,
                "estimated": True,
                "basis": (
                    "원금에서 증빙 확인된 상환만 뺀 잔액"
                    if bal is not None
                    else "원금을 몰라 잔액을 계산하지 않았어요"
                ),
            }
        )
    return out


def _refund_items(store) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        expected, _total = mr.collect_expected(store)
    except Exception:  # noqa: BLE001 — 환불 기록이 깨져도 다른 섹션은 계산한다
        expected = []
    for row in expected:
        if row.get("kind") != "refund_expected":
            continue
        items.append(
            {
                "record_id": row.get("case_id") or row.get("evidence_ref"),
                "record_type": "refund",
                "pass_id": row.get("pass_id"),
                "label": "환불 예정 잔액",
                "value_krw": int(row.get("amount") or 0),
                "expected_refund_on": row.get("expected_refund_on"),
                "status": row.get("status"),
                "estimated": True,
                "confirmed": False,
                "basis": row.get("basis") or "계약 기준 예상 환불액 − 받은 금액",
                "evidence_ref": row.get("evidence_ref"),
            }
        )
    return items


def build_summary(store, *, as_of: date | None = None) -> dict[str, Any]:
    """본인 이용권·차용·환불을 분야별로 분리 집계한 디지털 트윈 스냅샷."""
    as_of_d = as_date(as_of) or now_kst().date()
    pass_items, pass_valued, pass_unknown, at_risk_items = _pass_items(store, as_of_d)
    loans = _loan_sections(store)
    refund_items = _refund_items(store)
    pass_total = sum(i["value_krw"] for i in pass_items if i["value_krw"] is not None)
    rec_total = sum(i["value_krw"] for i in loans["receivable"] if i["value_krw"] is not None)
    pay_total = sum(i["value_krw"] for i in loans["payable"] if i["value_krw"] is not None)
    refund_total = sum(i["value_krw"] for i in refund_items)
    risk_total = sum(i["value_krw"] for i in at_risk_items if i["value_krw"] is not None)
    return {
        "as_of": as_of_d.isoformat(),
        "generated_at": now_kst().isoformat(),
        "no_combined_total": True,
        "separation_note": (
            "이용권 잔여가치·받을 차용금·갚을 차용금·환불 예정액·만료 위험은 "
            "서로 다른 돈이라 하나로 합치지 않아요. 각 섹션의 합계와 근거 ID만 따로 봐 주세요."
        ),
        "passes_remaining_value": {
            "label": "이용권 남은 횟수 추정가치",
            "total_krw": pass_total,
            "count": len(pass_items),
            "valued_count": pass_valued,
            "unknown_count": pass_unknown,
            "estimated": True,
            "basis": "결제금액 ÷ 총 횟수 × 남은 횟수 (단순 환산 추정, 실제 환불·양도가 아님)",
            "items": pass_items,
            "record_ids": [i["record_id"] for i in pass_items],
            "note": "실제 환불액·양도가는 계약 조항과 센터 정책에 따라 달라요",
        },
        "loans_receivable": {
            "label": "받을 차용금 잔액",
            "total_krw": rec_total,
            "count": len(loans["receivable"]),
            "unknown_count": sum(1 for i in loans["receivable"] if i["value_krw"] is None),
            "estimated": True,
            "basis": "원금 − 증빙 확인된 상환 (확인 전 상환은 빼지 않음)",
            "items": loans["receivable"],
            "record_ids": [i["record_id"] for i in loans["receivable"]],
        },
        "loans_payable": {
            "label": "갚을 차용금 잔액",
            "total_krw": pay_total,
            "count": len(loans["payable"]),
            "unknown_count": sum(1 for i in loans["payable"] if i["value_krw"] is None),
            "estimated": True,
            "basis": "원금 − 증빙 확인된 상환 (확인 전 상환은 빼지 않음)",
            "items": loans["payable"],
            "record_ids": [i["record_id"] for i in loans["payable"]],
        },
        "refunds_expected": {
            "label": "환불 예정액",
            "total_krw": refund_total,
            "count": len(refund_items),
            "estimated": True,
            "confirmed": False,
            "basis": "계약 기준 예상 환불액에서 이미 받은 금액을 뺀 잔액",
            "items": refund_items,
            "record_ids": [i["record_id"] for i in refund_items if i.get("record_id")],
            "note": "아직 받지 못한 예상 금액이라 실제 수령액과 합치지 않아요",
        },
        "at_risk_30d": {
            "label": "30일 안에 만료되는 이용권 잔여 위험액",
            "total_krw": risk_total,
            "count": len(at_risk_items),
            "estimated": True,
            "basis": "오늘부터 30일 안에 만료되는 이용권의 남은 횟수 단순 환산 (확정 아님)",
            "items": at_risk_items,
            "record_ids": [i["record_id"] for i in at_risk_items],
            "not_added_to_any_total": True,
        },
    }


# ---------------------------------------------------------------- 사용 속도·시뮬레이션


def infer_weekly_uses(
    p: Pass,
    logs: list[dict[str, Any]] | None,
    as_of: date,
    override: float | None = None,
) -> tuple[Decimal | None, str, str]:
    """실측 로그 → 계약 경과 → 없음 순으로 주당 사용 횟수를 계산한다(추정 금지)."""
    if override is not None:
        if override < 0:
            raise TwinError(422, "invalid_weekly_uses", "주당 사용 횟수는 0 이상이어야 해요")
        return _d(override), "override", "요청에서 지정한 주당 사용 횟수"
    points: list[tuple[date, int]] = []
    for row in logs or []:
        try:
            day = date.fromisoformat(str(row.get("on")))
            used = int(row.get("used_sessions"))
        except (TypeError, ValueError):
            continue
        if day <= as_of:
            points.append((day, used))
    points.sort()
    if len(points) >= 2 and points[-1][0] > points[0][0]:
        span = (points[-1][0] - points[0][0]).days
        gain = points[-1][1] - points[0][1]
        if gain > 0:
            return _d(gain) * 7 / _d(span), "usage_log", f"{span}일 동안 {gain}회 사용 기록"
    used = p.usage.used_sessions
    signed = p.contract.signed_on
    last = p.usage.last_used_on
    if used and signed and last and last > signed:
        span = (last - signed).days
        return _d(used) * 7 / _d(span), "contract_elapsed", f"계약일부터 마지막 이용까지 {span}일"
    if used == 0:
        return Decimal("0"), "no_usage", "사용 기록이 0회"
    return None, "insufficient_data", "사용 기록이 부족해 주당 사용 횟수를 추정하지 않아요"


def _horizon_projection(
    *,
    remaining: int | None,
    weekly_uses: Decimal | None,
    unit_value: Decimal | None,
    expires_on: date | None,
    as_of: date,
    horizon_days: int,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "horizon_days": horizon_days,
        "weekly_uses": _num2(weekly_uses) if weekly_uses is not None else None,
        "used_sessions": None,
        "unused_sessions": None,
        "expiring_sessions": None,
        "unused_expiry_value_krw": None,
        "expires_within_horizon": None,
        "basis": "",
    }
    if remaining is None or weekly_uses is None:
        base["basis"] = "남은 횟수나 사용 속도를 알 수 없어 계산하지 않았어요"
        return base
    weeks = _d(horizon_days) / _d(7)
    projected = min(_d(remaining), max(weekly_uses * weeks, Decimal("0")))
    unused = max(_d(remaining) - projected, Decimal("0"))
    base["used_sessions"] = _num2(projected)
    base["unused_sessions"] = _num2(unused)
    if expires_on is None:
        base["expires_within_horizon"] = None
        base["basis"] = "만료일이 없어 만료 소멸액은 계산하지 않아요 (남은 횟수의 기한 소멸 없음)"
        return base
    days_left = (expires_on - as_of).days
    if days_left < 0:
        expiring = _d(remaining)
        base.update(
            expiring_sessions=_num2(expiring),
            unused_expiry_value_krw=(
                _won(expiring * unit_value) if unit_value is not None else None
            ),
            expires_within_horizon=True,
            basis="유효기간이 이미 지나 남은 횟수 전부가 위험해요",
        )
        return base
    if days_left <= horizon_days:
        used_to_expiry = min(_d(remaining), max(weekly_uses * _d(days_left) / _d(7), Decimal("0")))
        expiring = max(_d(remaining) - used_to_expiry, Decimal("0"))
        base.update(
            expiring_sessions=_num2(expiring),
            unused_expiry_value_krw=(
                _won(expiring * unit_value) if unit_value is not None else None
            ),
            expires_within_horizon=True,
            basis=(
                f"만료까지 {days_left}일 · 이 속도면 약 {_num2(expiring)}회가 만료 시 소멸 예상"
            ),
        )
        return base
    base.update(
        expiring_sessions=0.0,
        unused_expiry_value_krw=0,
        expires_within_horizon=False,
        basis=f"만료까지 {days_left}일 남아 {horizon_days}일 안에 소멸하는 금액은 없어요",
    )
    return base


def _transfer_fee_for(p: Pass, as_of: date) -> dict[str, Any]:
    try:
        clauses = [
            {"clause_id": c.clause_id, "title": c.title, "text": c.text} for c in p.contract.clauses
        ]
        out = tr.review(
            None,  # type: ignore[arg-type]
            payload={"clauses": clauses},
            role="seller",
            as_of=as_of,
            save=False,
        )
        return out.get("transfer_fee") or {"found": False}
    except Exception:  # noqa: BLE001
        return {"found": False}


def _fee_amount(price: int | None, fee: dict[str, Any]) -> int | None:
    if not fee.get("found"):
        return None
    if fee.get("type") == "amount" and isinstance(fee.get("amount"), int):
        return int(fee["amount"])
    if fee.get("type") == "percent" and isinstance(fee.get("percent"), (int, float)):
        if price is None:
            return None
        return _won(_d(price) * _d(fee["percent"]) / _d(100))
    return None


def simulate_pass(
    p: Pass,
    *,
    as_of: date,
    usage_logs: list[dict[str, Any]] | None = None,
    current_weekly_uses: float | None = None,
) -> dict[str, Any]:
    """이용권 1개에 대한 30/90일 소멸 예상·본전 주당 횟수·대안 비교(순수 결정형)."""
    total = p.contract.total_sessions
    used = p.usage.used_sessions
    price = p.contract.price
    remaining = max(total - used, 0) if total is not None and used is not None else None
    unit_value = (
        _d(price) / _d(total) if price is not None and total is not None and total > 0 else None
    )
    expires_on = p.contract.expires_on
    days_left = (expires_on - as_of).days if expires_on else None
    pace, pace_source, pace_basis = infer_weekly_uses(p, usage_logs, as_of, current_weekly_uses)
    scenarios: dict[str, Any] = {}
    for name, factor in SCENARIO_FACTORS.items():
        weekly = pace * factor if pace is not None else None
        scenarios[name] = {
            "weekly_uses": _num2(weekly) if weekly is not None else None,
            "factor": float(factor),
            "horizon_30d": _horizon_projection(
                remaining=remaining,
                weekly_uses=weekly,
                unit_value=unit_value,
                expires_on=expires_on,
                as_of=as_of,
                horizon_days=30,
            ),
            "horizon_90d": _horizon_projection(
                remaining=remaining,
                weekly_uses=weekly,
                unit_value=unit_value,
                expires_on=expires_on,
                as_of=as_of,
                horizon_days=90,
            ),
        }

    break_even: dict[str, Any] = {
        "weekly_uses_required": None,
        "possible_before_expiry": None,
        "reason": None,
        "basis": "",
    }
    if remaining is None:
        break_even.update(
            reason="missing_usage", basis="총 횟수·사용 횟수를 몰라 계산하지 않았어요"
        )
    elif remaining == 0:
        break_even.update(
            weekly_uses_required=0.0,
            possible_before_expiry=True,
            basis="남은 횟수가 없어 이미 본전을 다 썼어요",
        )
    elif expires_on is None:
        break_even.update(
            reason="no_expiry_date",
            basis="만료일이 없어 본전까지 필요한 주당 횟수를 정할 기한이 없어요",
        )
    elif days_left is not None and days_left <= 0:
        break_even.update(
            reason="expired",
            possible_before_expiry=False,
            basis="유효기간이 이미 지나 남은 횟수로 본전을 채우기 어려워요",
        )
    else:
        weeks_left = _d(days_left) / _d(7)
        required = _d(remaining) / weeks_left
        possible = bool(pace is not None and pace >= required)
        break_even.update(
            weekly_uses_required=_num2(required),
            possible_before_expiry=possible,
            basis=(
                f"남은 {remaining}회 ÷ 만료까지 {days_left}일(약 {_num2(weeks_left)}주) "
                f"→ 주당 {_num2(required)}회 필요"
            ),
        )

    remaining_value = (
        _won(_d(remaining) * unit_value)
        if remaining is not None and unit_value is not None
        else None
    )
    cont90 = scenarios["current_pace"]["horizon_90d"]
    if remaining is None or unit_value is None or cont90.get("unused_sessions") is None:
        continue_value = None
        continue_note = "남은 횟수·결제가·사용 속도가 확인돼야 계산할 수 있어요"
    elif cont90.get("expires_within_horizon"):
        used_value = _d(remaining - (cont90.get("expiring_sessions") or 0)) * unit_value
        continue_value = _won(max(used_value, Decimal("0")))
        continue_note = "90일 안 만료 전까지 현재 속도로 회수할 수 있는 추정가치"
    elif expires_on is None:
        projected = _d(cont90.get("used_sessions") or 0)
        continue_value = _won(projected * unit_value)
        continue_note = "만료일이 없어 향후 90일 현재 속도로 쓸 수 있는 추정가치"
    else:
        projected = _d(cont90.get("used_sessions") or 0)
        continue_value = _won(projected * unit_value)
        continue_note = "향후 90일 현재 속도로 쓸 수 있는 추정가치 (만료 전까지)"

    fee = _transfer_fee_for(p, as_of)
    fee_amount = _fee_amount(price, fee)
    if remaining_value is None:
        transfer_value = None
    elif fee_amount is not None:
        transfer_value = max(remaining_value - fee_amount, 0)
    else:
        transfer_value = remaining_value
    refund_value = remaining_value

    alternatives: list[dict[str, Any]] = [
        {
            "id": "continue",
            "label": ALT_LABEL["continue"],
            "estimated_recovery_krw": continue_value,
            "requires_confirmation": False,
            "basis": continue_note,
        },
        {
            "id": "pause",
            "label": ALT_LABEL["pause"],
            "estimated_recovery_krw": remaining_value,
            "requires_confirmation": True,
            "basis": (
                "휴회가 가능하면 만료가 미뤄져 남은 횟수를 지킬 수 있다고 가정(센터 확인 필요)"
            ),
        },
        {
            "id": "transfer",
            "label": ALT_LABEL["transfer"],
            "estimated_recovery_krw": transfer_value,
            "requires_confirmation": True,
            "fee_krw": fee_amount,
            "fee_known": fee_amount is not None,
            "fee_raw": fee,
            "basis": (
                "남은 횟수 추정가치에서 확인된 양도 수수료를 뺀 금액(사업자 동의 필요)"
                if fee_amount is not None
                else "남은 횟수 추정가치(양도 수수료 미확인 — 확인 필요)"
            ),
        },
        {
            "id": "refund",
            "label": ALT_LABEL["refund"],
            "estimated_recovery_krw": refund_value,
            "requires_confirmation": True,
            "basis": "남은 횟수 단순 환산 상한(실제 공제·위약금은 계약 조항과 협의에 따라 달라요)",
        },
    ]
    eligible = [a for a in alternatives if a["estimated_recovery_krw"] is not None]
    best = None
    if eligible:
        best = max(
            eligible,
            key=lambda a: (
                int(a["estimated_recovery_krw"]),
                -ALT_ORDER.index(a["id"]),
            ),
        )
        for a in alternatives:
            a["recommended"] = a["id"] == best["id"]
    else:
        for a in alternatives:
            a["recommended"] = False
    return {
        "pass_id": p.pass_id,
        "business_name": f"{p.business.name} {p.business.branch or ''}".strip(),
        "product_name": p.contract.product_name,
        "as_of": as_of.isoformat(),
        "expires_on": expires_on.isoformat() if expires_on else None,
        "days_left": days_left,
        "total_sessions": total,
        "used_sessions": used,
        "remaining_sessions": remaining,
        "price_krw": price,
        "price_per_session_krw": (_won(unit_value) if unit_value is not None else None),
        "current_weekly_uses": _num2(pace) if pace is not None else None,
        "pace_source": pace_source,
        "pace_basis": pace_basis,
        "scenarios": scenarios,
        "break_even": break_even,
        "alternatives": alternatives,
        "best_alternative": best["id"] if best else None,
        "notes": [
            "모든 금액은 단순 환산 추정이며 확정된 환불·양도 대금이 아니에요",
            "휴회·양도 가능 여부와 수수료는 센터 확인이 필요해요",
            "이 계산은 이용권 1개 기준이며 다른 이용권·차용금과 합산하지 않아요",
        ],
    }


def simulate(
    store,
    *,
    pass_id: str | None = None,
    as_of: date | None = None,
    current_weekly_uses: float | None = None,
) -> dict[str, Any]:
    as_of_d = as_date(as_of) or now_kst().date()
    if pass_id is not None:
        p = store.get_pass(pass_id)
        if p is None:
            raise TwinError(404, "pass_not_found", f"이용권 없음: {pass_id}")
        logs = prevention.usage_logs(store, pass_id)
        return simulate_pass(
            p, as_of=as_of_d, usage_logs=logs, current_weekly_uses=current_weekly_uses
        )
    results = []
    for p in store.list_passes():
        logs = prevention.usage_logs(store, p.pass_id)
        results.append(
            simulate_pass(
                p, as_of=as_of_d, usage_logs=logs, current_weekly_uses=current_weekly_uses
            )
        )
    return {
        "as_of": as_of_d.isoformat(),
        "count": len(results),
        "passes": results,
        "note": "이용권별로 따로 계산하며 서로 합산하지 않아요",
    }


__all__ = [
    "SCENARIO_FACTORS",
    "TwinError",
    "build_summary",
    "infer_weekly_uses",
    "simulate",
    "simulate_pass",
]
