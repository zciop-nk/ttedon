"""F01-04 복합 이용권 — 횟수 + 기간을 섞은 이용권 전용 잔여·소멸 계산과 표시 규칙.

기존 이용권은 횟수제(total_sessions)나 기간제(expires_on) 중 하나가 중심이었다.
복합 이용권은 둘 다 있으므로 **둘 중 먼저 끝나는 조건**이 이 이용권의 끝이다.

- 횟수를 다 쓰면 기간이 남아도 끝난다 (남은 횟수 0)
- 기간이 지나면 횟수가 남아도 끝난다 (만료일 지남 · 남은 횟수 있음 → expired_with_remaining)
- 지금 속도로 다 쓰는 날(exhaust_on)이 만료일보다 먼저면 '횟수가 먼저 끝나요',
  만료일까지 다 못 쓰면 '기간이 먼저 끝나요'. 이용 기록이 부족해 속도를 알 수 없으면
  어느 쪽이 먼저인지 단정하지 않는다('unknown').
- 휴회 중이면 기간이 멈춘 상태로 표시하고, 휴회 뒤에 실제로 쓸 수 있는 날수를 따로 적는다.

새 판단 엔진을 만들지 않는다: 이용 속도 예측은 기존 `prevention.predict_pace`를 그대로 쓴다.
외부 호출·금액 이동 없음.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from app.p0b import prevention
from app.v15.common import as_date, now_kst

from . import pauses

RULE_VERSION = 1

DISPLAY_RULES = [
    "복합 이용권은 횟수와 기간 중 먼저 끝나는 조건까지만 쓸 수 있어요.",
    "횟수를 다 쓰면 기간이 남아도 이용할 수 없어요.",
    "기간이 지나면 횟수가 남아도 이용할 수 없어요.",
    "휴회 기간에는 기간이 흐르지 않아요. 휴회 기록을 남기면 그 날수만큼 만료일이 미뤄져요.",
]

LIMIT_LABEL = {
    "count": "횟수가 먼저 끝나요",
    "period": "기간이 먼저 끝나요",
    "unknown": "먼저 끝나는 조건은 알 수 없어요",
}


def _r(value: float, digits: int = 1) -> float:
    return round(float(value), digits)


def classify(p) -> str:
    """이용권 종류: hybrid(횟수+기간) · count(횟수만) · period(기간만) · unknown."""
    has_count = p.contract.total_sessions is not None
    has_period = p.contract.expires_on is not None
    if has_count and has_period:
        return "hybrid"
    if has_count:
        return "count"
    if has_period:
        return "period"
    return "unknown"


def _pace_info(
    store, p, today: date, pace_per_week: float | None, remaining: int | None, days_left: int | None
) -> dict[str, Any]:
    """이용 속도 예측. 입력한 주간 페이스가 있으면 그것을, 없으면 기존 predict_pace를 쓴다."""
    if pace_per_week is not None:
        rate_week = max(float(pace_per_week), 0.0)
        info: dict[str, Any] = {
            "basis": "given",
            "per_week": _r(rate_week, 2),
            "rate_per_day": _r(rate_week / 7, 4),
            "exhaust_on": None,
            "will_exhaust_before_expiry": None,
            "projected_unused_sessions": None,
            "note": "내가 적은 주간 이용 페이스로 계산했어요",
        }
        if remaining is not None and rate_week > 0 and remaining > 0 and days_left is not None:
            days_needed = remaining / (rate_week / 7.0)
            exhaust = today + timedelta(days=math.ceil(days_needed))
            info["exhaust_on"] = exhaust.isoformat()
            info["will_exhaust_before_expiry"] = exhaust <= (p.contract.expires_on)
            if not info["will_exhaust_before_expiry"] and days_left >= 0:
                projected = rate_week / 7.0 * days_left
                info["projected_unused_sessions"] = _r(max(remaining - projected, 0.0))
        elif remaining == 0:
            info["will_exhaust_before_expiry"] = True
        return info

    pace = prevention.predict_pace(p, prevention.usage_logs(store, p.pass_id), today)
    status = pace.get("status")
    return {
        "basis": "observed" if pace.get("method") else "unknown",
        "per_week": pace.get("rate_per_week"),
        "rate_per_day": (
            _r(float(pace["rate_per_week"]) / 7, 4) if pace.get("rate_per_week") else None
        ),
        "exhaust_on": pace.get("exhaust_on"),
        "will_exhaust_before_expiry": (
            True if status == "likely_exhaust" else False if status == "likely_unused" else None
        ),
        "projected_unused_sessions": pace.get("projected_unused_sessions"),
        "method": pace.get("method"),
        "status": status,
        "message": pace.get("message"),
        "note": pace.get("message"),
    }


def balance_for_pass(
    store,
    p,
    *,
    as_of: date | None = None,
    pace_per_week: float | None = None,
) -> dict[str, Any]:
    """복합 이용권 잔여·소멸 계산 한 건. 없는 값은 지어내지 않고 None/unknown으로 둔다."""
    today = as_date(as_of) or now_kst().date()
    kind = classify(p)
    total = p.contract.total_sessions
    used = p.usage.used_sessions
    remaining = max(total - used, 0) if total is not None and used is not None else None
    expires_on = p.contract.expires_on
    days_left = (expires_on - today).days if expires_on is not None else None
    expired = days_left is not None and days_left < 0

    state = pauses.pause_state(store, p.pass_id, as_of=today)
    current_pause = state.get("current")
    paused = bool(state.get("paused"))

    remaining_value = None
    value_note = None
    if remaining is not None and p.contract.price is not None and total:
        remaining_value = int(p.contract.price * remaining // total)
        value_note = "남은 횟수를 단순 환산한 참고 금액이에요 — 실제 환불액은 달라요"

    active_days_left = None
    if days_left is not None:
        active_days_left = days_left
        if paused and current_pause and current_pause.get("ends_on"):
            end = date.fromisoformat(current_pause["ends_on"])
            # 휴회가 끝나는 날 다음부터 만료일까지 실제로 쓸 수 있는 날수
            active_days_left = max((expires_on - end).days, 0)

    pace = _pace_info(store, p, today, pace_per_week, remaining, days_left)

    if remaining is None or days_left is None:
        factor = "unknown"
        limit_detail = "횟수나 기간 중 한쪽이 비어 있어 먼저 끝나는 조건을 계산하지 않았어요"
    elif remaining == 0:
        factor = "count"
        limit_detail = "남은 횟수가 0회라 횟수 조건이 먼저 끝났어요"
    elif expired:
        factor = "period"
        limit_detail = f"만료일({expires_on.isoformat()})이 지나 기간 조건이 먼저 끝났어요"
    elif pace.get("will_exhaust_before_expiry") is True:
        factor = "count"
        exhaust = pace.get("exhaust_on")
        limit_detail = (
            f"지금 속도면 {exhaust}쯤 남은 {remaining}회를 다 써요 — "
            f"만료일({expires_on.isoformat()})보다 먼저 끝나요"
            if exhaust
            else "지금 속도면 만료일보다 먼저 횟수를 다 써요"
        )
    elif pace.get("will_exhaust_before_expiry") is False:
        factor = "period"
        unused = pace.get("projected_unused_sessions")
        limit_detail = (
            f"지금 속도면 만료일({expires_on.isoformat()})까지 {unused}회가 남아 기간이 먼저 끝나요"
            if unused is not None
            else f"지금 속도면 만료일({expires_on.isoformat()})까지 다 쓰지 못해 기간이 먼저 끝나요"
        )
    else:
        factor = "unknown"
        limit_detail = "이용 기록이 부족해 횟수와 기간 중 어느 쪽이 먼저 끝나는지 단정하지 않아요"

    required_per_week = None
    if remaining is not None and remaining > 0 and days_left is not None and days_left >= 0:
        weeks = max(days_left, 1) / 7.0
        required_per_week = _r(remaining / weeks, 1)

    if paused:
        status = "paused"
    elif expired:
        status = "expired_with_remaining" if (remaining or 0) > 0 else "done"
    elif remaining == 0:
        status = "exhausted"
    elif remaining is None and days_left is None:
        status = "unknown"
    else:
        status = "active"

    count_text = f"{remaining}회 남음" if remaining is not None else "남은 횟수 확인 필요"
    period_text = (
        f"{days_left}일 남음"
        if days_left is not None and days_left >= 0
        else f"{abs(days_left)}일 지남"
        if days_left is not None
        else "만료일 확인 필요"
    )
    headline = f"{count_text} · {period_text}"

    if status == "paused":
        status_label = (
            f"휴회 중 · {current_pause['ends_on']}까지 기간이 멈춰요"
            if current_pause and current_pause.get("ends_on")
            else "휴회 중"
        )
    elif status == "expired_with_remaining":
        status_label = f"기간 만료 · {remaining}회 남음"
    elif status == "done":
        status_label = "횟수와 기간을 모두 다 썼어요"
    elif status == "exhausted":
        status_label = "횟수를 다 썼어요"
    elif status == "unknown":
        status_label = "횟수·기간 정보가 부족해요"
    else:
        status_label = "복합 이용권 이용 중" if kind == "hybrid" else "이용 중"

    conflicts: list[dict[str, str]] = []
    if expired and remaining and remaining > 0:
        conflicts.append(
            {
                "code": "expired_with_remaining",
                "message": f"유효기간이 지났는데 남은 횟수가 {remaining}회 있어요",
            }
        )
    if kind == "hybrid" and not expired and remaining == 0 and days_left is not None:
        conflicts.append(
            {
                "code": "count_exhausted_with_period_left",
                "message": f"횟수는 다 썼지만 기간은 {max(days_left, 0)}일 남아 있어요"
                " — 복합 이용권은 횟수를 다 쓰면 끝나요",
            }
        )

    return {
        "pass_id": p.pass_id,
        "as_of": today.isoformat(),
        "kind": kind,
        "is_hybrid": kind == "hybrid",
        "product_name": p.contract.product_name,
        "business": {"name": p.business.name, "branch": p.business.branch},
        "count": {
            "total": total,
            "used": used,
            "remaining": remaining,
            "exhausted": remaining == 0 if remaining is not None else None,
            "remaining_value": remaining_value,
            "value_note": value_note,
        },
        "period": {
            "expires_on": expires_on.isoformat() if expires_on is not None else None,
            "days_left": days_left,
            "active_days_left": active_days_left,
            "expired": expired if expires_on is not None else None,
            "paused": paused,
            "pause": current_pause,
        },
        "pace": pace,
        "required_per_week": required_per_week,
        "limiting": {
            "factor": factor,
            "label": LIMIT_LABEL.get(factor, factor),
            "detail": limit_detail,
        },
        "status": status,
        "status_label": status_label,
        "headline": headline,
        "conflicts": conflicts,
        "rules": list(DISPLAY_RULES),
        "rule_version": RULE_VERSION,
        "note": "복합 이용권은 횟수와 기간 중 먼저 끝나는 조건까지만 쓸 수 있어요",
    }


def balance(
    store,
    pass_id: str,
    *,
    as_of: date | None = None,
    pace_per_week: float | None = None,
) -> dict[str, Any]:
    p = store.get_pass(pass_id)
    if p is None:
        raise KeyError(pass_id)
    return balance_for_pass(store, p, as_of=as_of, pace_per_week=pace_per_week)


def summary(
    store,
    *,
    as_of: date | None = None,
    pace_per_week: float | None = None,
) -> dict[str, Any]:
    """내 모든 이용권의 계산 결과. 복합 이용권(hybrid)을 먼저 보여 준다."""
    today = as_date(as_of) or now_kst().date()
    items = [
        balance_for_pass(store, p, as_of=today, pace_per_week=pace_per_week)
        for p in store.list_passes()
    ]
    hybrid = [i for i in items if i["is_hybrid"]]
    order = {"hybrid": 0, "count": 1, "period": 2, "unknown": 3}
    items.sort(key=lambda i: (order.get(i["kind"], 9), i["pass_id"]))
    return {
        "as_of": today.isoformat(),
        "count": len(items),
        "hybrid_count": len(hybrid),
        "items": items,
        "rules": list(DISPLAY_RULES),
        "rule_version": RULE_VERSION,
        "note": "복합 이용권(횟수+기간)은 둘 중 먼저 끝나는 조건까지만 쓸 수 있어요",
    }


__all__ = [
    "DISPLAY_RULES",
    "LIMIT_LABEL",
    "RULE_VERSION",
    "balance",
    "balance_for_pass",
    "classify",
    "summary",
]
