"""디지털 트윈 · 미래 손실·본전 확장 (F02-01 · F02-04 · F02-06 · F02-07 · F02-08 · F11-06).

기존 ``app.twin.service``(분리 집계·30/90일 시뮬레이션)를 그대로 재사용하고, 요청에 따라
아직 없던 다섯 가지 계산/기록을 결정형(외부 호출 0원, 난수 없음)으로 더한다.

- F02-01 이용 패턴: 타임스탬프가 있는 사용 로그만으로 요일·시간대 분포를 센다.
  관측 기간이 14일 미만이면 숫자를 지어내지 않고 ``status="unknown"``("아직 몰라요").
- F02-04 생활 변화 시나리오: 생활 변화(이직·이사·부상 등)를 1개 이상 동시에 넣으면
  주당 이용 가능 횟수에 곱해지는 계수로 30/60/90일 손실을 다시 계산해 기준선과 비교한다.
- F02-06 통합 일정: 이용권별 남은 횟수를 만료 전에 배치한 일정과 .ics 문자열을 만들고,
  승인(approve)해야만 앱 내 달력 장부(calendar_write)에 기록한다(승인 2회 → 기록 1건).
- F02-07 과다 지출 경고: 과거 실측 속도와 비교해 구매 전에 "이 속도면 얼마가 남는다"를 경고한다.
- F02-08 예측 스냅샷 ↔ 실제: 시점의 예측을 저장해 두고 기간이 끝나면 실제 사용·미사용과 맞춰
  오차·적중률을 집계한다.
- F11-06 음성 목표: "50만원 3개월" 같은 말에서 금액·기간을 읽어 필요한 월/주/일 금액을 계산한다.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.p0b import prevention
from app.v15.common import now_kst

from . import service as twin

PREDICTION_DOC = "twin_prediction"
SCHEDULE_DOC = "twin_schedule_plan"
CALENDAR_WRITE_DOC = "twin_calendar_write"

PATTERN_MIN_DAYS = 14
HORIZONS = (30, 60, 90)
MAX_CHANGES = 5


def _d(value: Any) -> Decimal:
    return Decimal(str(value))


def _won(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _num2(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _h(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


# =============================================================== F02-01 이용 패턴


def _event_time(row: dict[str, Any]) -> datetime | None:
    """로그 1건의 이용 시각. ``used_at`` → 같은 날짜의 ``recorded_at`` 순. 없으면 None."""
    raw = row.get("used_at")
    if raw:
        try:
            dt = datetime.fromisoformat(str(raw))
            return (
                dt.astimezone(now_kst().tzinfo)
                if dt.tzinfo
                else dt.replace(tzinfo=now_kst().tzinfo)
            )
        except ValueError:
            pass
    rec = row.get("recorded_at")
    on = row.get("on")
    if rec and on:
        try:
            dt = datetime.fromisoformat(str(rec))
            if dt.tzinfo:
                dt = dt.astimezone(now_kst().tzinfo)
            if dt.date().isoformat() == str(on):
                return dt
        except ValueError:
            return None
    return None


def _pattern_events(store, pass_id: str, as_of: date) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for row in prevention.usage_logs(store, pass_id):
        try:
            on = date.fromisoformat(str(row.get("on")))
        except ValueError:
            continue
        if on > as_of:
            continue
        ts = _event_time(row)
        if ts is None or ts.date() > as_of:
            continue
        events.append({"pass_id": pass_id, "on": on.isoformat(), "at": ts, "sessions": 1})
    events.sort(key=lambda e: e["at"])
    return events


_WEEKDAY_LABEL = ("월", "화", "수", "목", "금", "토", "일")
_HOUR_BANDS = (
    ("night", "새벽(0–5시)", 0, 5),
    ("morning", "오전(6–11시)", 6, 11),
    ("afternoon", "오후(12–17시)", 12, 17),
    ("evening", "저녁(18–23시)", 18, 23),
)


def _band_of(hour: int) -> str:
    for key, _label, start, end in _HOUR_BANDS:
        if start <= hour <= end:
            return key
    return "night"


def usage_pattern(
    store, *, pass_id: str | None = None, as_of: date | None = None
) -> dict[str, Any]:
    """요일·시간대 이용 패턴. 기록 기간이 14일 미만이면 모름(unknown)으로 남긴다."""
    as_of_d = as_of or now_kst().date()
    if pass_id is not None:
        if store.get_pass(pass_id) is None:
            raise twin.TwinError(404, "pass_not_found", f"이용권 없음: {pass_id}")
        passes = [pass_id]
    else:
        passes = [p.pass_id for p in store.list_passes()]
    events: list[dict[str, Any]] = []
    per_pass: dict[str, Any] = {}
    for pid in passes:
        ev = _pattern_events(store, pid, as_of_d)
        per_pass[pid] = _summarize_pattern(ev, as_of_d)
        events.extend(ev)
    out = _summarize_pattern(events, as_of_d)
    out["pass_id"] = pass_id
    out["passes"] = per_pass if pass_id is None else None
    return out


def _summarize_pattern(events: list[dict[str, Any]], as_of: date) -> dict[str, Any]:
    base: dict[str, Any] = {
        "as_of": as_of.isoformat(),
        "min_days_required": PATTERN_MIN_DAYS,
        "event_count": len(events),
        "span_days": 0,
        "status": "unknown",
        "reason": None,
        "message": None,
        "by_weekday": None,
        "by_hour_band": None,
        "by_hour": None,
        "peak": None,
        "basis": None,
    }
    if not events:
        base.update(
            reason="no_usage_logs",
            message="이용 기록이 없어 요일·시간대 패턴을 모아요",
            basis="사용 기록 로그가 1건 이상 있어야 패턴을 계산해요",
        )
        return base
    first = events[0]["at"].date()
    last = events[-1]["at"].date()
    span = (max(last, as_of) - first).days
    base["span_days"] = span
    base["first_seen_on"] = first.isoformat()
    base["last_seen_on"] = last.isoformat()
    if span < PATTERN_MIN_DAYS:
        base.update(
            reason="insufficient_history",
            message=(f"기록 기간이 {span}일(14일 미만)이라 요일·시간대 패턴은 아직 몰라요"),
            basis=f"{first.isoformat()}부터 {span}일 분량의 기록만 있어요",
        )
        return base
    wd = [0] * 7
    hour = [0] * 24
    band = {key: 0 for key, _l, _s, _e in _HOUR_BANDS}
    for e in events:
        dt: datetime = e["at"]
        wd[dt.weekday()] += 1
        hour[dt.hour] += 1
        band[_band_of(dt.hour)] += 1
    total = len(events)
    by_weekday = [
        {
            "weekday": i,
            "label": _WEEKDAY_LABEL[i],
            "count": wd[i],
            "share": round(wd[i] / total, 4),
        }
        for i in range(7)
    ]
    by_band = [
        {
            "band": key,
            "label": label,
            "count": band[key],
            "share": round(band[key] / total, 4),
        }
        for key, label, _s, _e in _HOUR_BANDS
    ]
    peak_wd = max(range(7), key=lambda i: (wd[i], -i))
    peak_hour = max(range(24), key=lambda i: (hour[i], -i))
    peak_band = max(band, key=lambda k: (band[k], -list(band).index(k)))
    base.update(
        status="ok",
        reason=None,
        message=_pattern_message(wd, band),
        by_weekday=by_weekday,
        by_hour_band=by_band,
        by_hour=[{"hour": h, "count": hour[h]} for h in range(24)],
        peak={
            "weekday": peak_wd,
            "weekday_label": _WEEKDAY_LABEL[peak_wd],
            "weekday_count": wd[peak_wd],
            "hour": peak_hour,
            "hour_band": peak_band,
        },
        basis=(
            f"{first.isoformat()}~{last.isoformat()} {span}일 · "
            f"기록 {total}건의 실제 기록 시각 분포 (표본이 적으면 참고용)"
        ),
    )
    return base


def _pattern_message(wd: list[int], band: dict[str, int]) -> str:
    """가장 많은 요일·시간대가 하나일 때만 단정한다(동률이면 '가장 많다'고 말하지 않는다)."""
    band_label = {key: label.split("(")[0] for key, label, _s, _e in _HOUR_BANDS}
    parts = []
    if wd.count(max(wd)) == 1:
        parts.append(f"{_WEEKDAY_LABEL[wd.index(max(wd))]}요일")
    top = [key for key, n in band.items() if n == max(band.values())]
    if len(top) == 1:
        parts.append(f"{band_label[top[0]]} 시간대")
    if not parts:
        return "아직 특별히 많이 이용한 요일이나 시간대는 없어요"
    return f"{', '.join(parts)}에 가장 많이 이용했어요"


# =============================================================== F02-04 생활 변화 시나리오

# 생활 변화별 주당 이용 가능 횟수 계수 — "일정이 이렇게 바뀐다고 가정"하는 결정형 가정값.
LIFE_CHANGES: dict[str, dict[str, Any]] = {
    "job_change": {
        "label": "이직·취업",
        "weekly_factor": 0.7,
        "why": "주간 시간이 줄어든다고 가정",
    },
    "relocation": {"label": "이사", "weekly_factor": 0.8, "why": "이동 거리가 늘어난다고 가정"},
    "injury": {"label": "부상·질병", "weekly_factor": 0.3, "why": "당분간 운동이 어렵다고 가정"},
    "semester_start": {
        "label": "학기 시작",
        "weekly_factor": 0.8,
        "why": "평일 시간이 줄어든다고 가정",
    },
    "vacation": {"label": "방학·휴가", "weekly_factor": 1.3, "why": "시간이 늘어난다고 가정"},
    "remote_work": {
        "label": "재택 전환",
        "weekly_factor": 1.3,
        "why": "가는 시간이 줄어든다고 가정",
    },
    "retirement": {"label": "퇴사·퇴직", "weekly_factor": 1.4, "why": "낮 시간이 열린다고 가정"},
    "childcare": {"label": "육아·돌봄", "weekly_factor": 0.6, "why": "돌봄 시간이 늘어난다고 가정"},
    "childbirth": {"label": "출산", "weekly_factor": 0.4, "why": "당분간 운동이 어렵다고 가정"},
    "business_trip": {
        "label": "출장",
        "weekly_factor": 0.5,
        "why": "자리를 비우는 날이 많다고 가정",
    },
    "income_drop": {"label": "소득 감소", "weekly_factor": 0.8, "why": "지출을 줄인다고 가정"},
}


def _apply_life_changes(
    changes: list[dict[str, Any]],
) -> tuple[Decimal, list[dict[str, Any]]]:
    if not changes:
        raise twin.TwinError(422, "no_changes", "생활 변화를 1개 이상 넣어 주세요")
    if len(changes) > MAX_CHANGES:
        raise twin.TwinError(
            422, "too_many_changes", f"생활 변화는 최대 {MAX_CHANGES}개까지 넣을 수 있어요"
        )
    factor = Decimal("1")
    applied: list[dict[str, Any]] = []
    for ch in changes:
        kind = str((ch or {}).get("kind") or "").strip()
        spec = LIFE_CHANGES.get(kind)
        if spec is None:
            raise twin.TwinError(
                422,
                "unknown_change",
                f"알 수 없는 생활 변화: {kind!r} (가능: {', '.join(LIFE_CHANGES)})",
            )
        raw_factor = ch.get("weekly_factor")
        f = _d(raw_factor) if raw_factor is not None else _d(spec["weekly_factor"])
        if f < 0 or f > 3:
            raise twin.TwinError(422, "invalid_factor", "weekly_factor는 0~3 사이여야 해요")
        factor *= f
        applied.append(
            {
                "kind": kind,
                "label": spec["label"],
                "weekly_factor": float(f),
                "why": spec["why"],
                "assumption": "가정" if raw_factor is not None else "기본 가정값",
            }
        )
    return factor, applied


def life_scenarios(
    store,
    *,
    pass_id: str | None = None,
    as_of: date | None = None,
    current_weekly_uses: float | None = None,
    changes: list[dict[str, Any]] | None = None,
    horizons: list[int] | None = None,
) -> dict[str, Any]:
    """생활 변화 N종을 동시에 반영해 30/60/90일 손실을 다시 계산한다(기준선 대비)."""
    as_of_d = as_of or now_kst().date()
    combined, applied = _apply_life_changes(list(changes or []))
    wanted = sorted({int(h) for h in (horizons or HORIZONS)})
    if any(h <= 0 or h > 365 for h in wanted):
        raise twin.TwinError(422, "invalid_horizon", "horizons는 1~365일 사이여야 해요")
    if pass_id is not None:
        targets = [store.get_pass(pass_id)]
        if targets[0] is None:
            raise twin.TwinError(404, "pass_not_found", f"이용권 없음: {pass_id}")
    else:
        targets = list(store.list_passes())

    results = []
    for p in targets:
        logs = prevention.usage_logs(store, p.pass_id)
        results.append(
            _scenario_for_pass(
                p,
                logs=logs,
                as_of=as_of_d,
                override=current_weekly_uses,
                combined=combined,
                horizons=wanted,
            )
        )
    out = {
        "as_of": as_of_d.isoformat(),
        "changes": applied,
        "combined_weekly_factor": float(combined.quantize(Decimal("0.0001"))),
        "horizons": wanted,
        "count": len(results),
        "note": (
            "생활 변화 계수는 '이렇게 바뀐다고 가정'한 값이에요. 실제 이용 속도는 달라질 수 있어요"
        ),
    }
    if pass_id is not None:
        out.update(results[0])
        out["pass_id"] = pass_id
    else:
        out["passes"] = results
    return out


def _scenario_for_pass(
    p,
    *,
    logs: list[dict[str, Any]],
    as_of: date,
    override: float | None,
    combined: Decimal,
    horizons: list[int],
) -> dict[str, Any]:
    total = p.contract.total_sessions
    used = p.usage.used_sessions
    price = p.contract.price
    remaining = max(total - used, 0) if total is not None and used is not None else None
    unit_value = _d(price) / _d(total) if price is not None and total and total > 0 else None
    expires_on = p.contract.expires_on
    pace, pace_source, pace_basis = twin.infer_weekly_uses(p, logs, as_of, override)
    base: dict[str, Any] = {
        "pass_id": p.pass_id,
        "product_name": p.contract.product_name,
        "as_of": as_of.isoformat(),
        "expires_on": expires_on.isoformat() if expires_on else None,
        "days_left": (expires_on - as_of).days if expires_on else None,
        "total_sessions": total,
        "used_sessions": used,
        "remaining_sessions": remaining,
        "price_krw": price,
        "baseline_weekly_uses": _num2(pace) if pace is not None else None,
        "pace_source": pace_source,
        "pace_basis": pace_basis,
        "status": "ok",
        "reason": None,
        "message": None,
        "changes_weekly_uses": _num2(pace * combined) if pace is not None else None,
        "comparison": None,
        "comparisons": None,
    }
    if remaining is None or pace is None:
        base.update(
            status="unknown",
            reason="insufficient_data",
            message="남은 횟수나 이용 속도를 알 수 없어 생활 변화 시나리오를 계산하지 않았어요",
        )
        return base
    changed_weekly = pace * combined
    per_horizon: list[dict[str, Any]] = []
    for h in horizons:
        baseline = twin._horizon_projection(
            remaining=remaining,
            weekly_uses=pace,
            unit_value=unit_value,
            expires_on=expires_on,
            as_of=as_of,
            horizon_days=h,
        )
        changed = twin._horizon_projection(
            remaining=remaining,
            weekly_uses=changed_weekly,
            unit_value=unit_value,
            expires_on=expires_on,
            as_of=as_of,
            horizon_days=h,
        )
        b_loss = baseline.get("unused_expiry_value_krw")
        c_loss = changed.get("unused_expiry_value_krw")
        delta = (c_loss - b_loss) if b_loss is not None and c_loss is not None else None
        per_horizon.append(
            {
                "horizon_days": h,
                "baseline": baseline,
                "changed": changed,
                "delta_unused_sessions": (
                    round(
                        (changed.get("expiring_sessions") or 0)
                        - (baseline.get("expiring_sessions") or 0),
                        2,
                    )
                    if changed.get("expiring_sessions") is not None
                    and baseline.get("expiring_sessions") is not None
                    else None
                ),
                "delta_unused_expiry_value_krw": delta,
                "direction": (
                    None
                    if delta is None
                    else ("more_loss" if delta > 0 else "less_loss" if delta < 0 else "same")
                ),
            }
        )
    base["comparisons"] = per_horizon
    base["comparison"] = {str(r["horizon_days"]): r for r in per_horizon}
    return base


# =============================================================== F02-07 과다 지출 경고


def _pace_references(store, as_of: date) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for p in store.list_passes():
        logs = prevention.usage_logs(store, p.pass_id)
        pace, source, basis = twin.infer_weekly_uses(p, logs, as_of, None)
        if pace is None:
            continue
        refs.append(
            {
                "pass_id": p.pass_id,
                "product_name": p.contract.product_name,
                "weekly_uses": pace,
                "pace_source": source,
                "pace_basis": basis,
                "used_sessions": p.usage.used_sessions,
            }
        )
    return refs


def prepurchase_warning(
    store,
    *,
    price: int | None = None,
    total_sessions: int | None = None,
    expires_on: date | None = None,
    as_of: date | None = None,
    weekly_uses: float | None = None,
    reference_pass_id: str | None = None,
) -> dict[str, Any]:
    """구매 전 과다 지출 경고 — 과거 실측 속도 대비 이 상품이 남길 금액을 계산한다."""
    as_of_d = as_of or now_kst().date()
    if price is None or price < 0:
        raise twin.TwinError(422, "invalid_price", "price는 0 이상의 원 단위여야 해요")
    if total_sessions is None or total_sessions <= 0:
        raise twin.TwinError(422, "invalid_total_sessions", "total_sessions는 1 이상이어야 해요")
    if expires_on is None or expires_on <= as_of_d:
        raise twin.TwinError(422, "invalid_expires_on", "만료일은 오늘 이후여야 해요")
    out: dict[str, Any] = {
        "as_of": as_of_d.isoformat(),
        "price_krw": price,
        "total_sessions": total_sessions,
        "expires_on": expires_on.isoformat(),
        "days_left": (expires_on - as_of_d).days,
        "level": "unknown",
        "warning": False,
        "messages": [],
        "past_pace": None,
        "figures": None,
        "rules": [],
    }
    if weekly_uses is not None:
        if weekly_uses < 0:
            raise twin.TwinError(422, "invalid_weekly_uses", "주당 사용 횟수는 0 이상이어야 해요")
        pace_d, source, basis = _d(weekly_uses), "override", "요청에서 지정한 주당 사용 횟수"
        ref_id = None
    else:
        refs = _pace_references(store, as_of_d)
        if reference_pass_id is not None:
            refs = [r for r in refs if r["pass_id"] == reference_pass_id]
            if not refs:
                if store.get_pass(reference_pass_id) is None:
                    raise twin.TwinError(404, "pass_not_found", f"이용권 없음: {reference_pass_id}")
        if not refs:
            out.update(
                reason="no_past_pace",
                messages=["과거 이용 속도를 알 수 없어 과다 지출인지 비교하지 않았어요"],
            )
            return out
        ref = max(refs, key=lambda r: (r["weekly_uses"], r["pass_id"]))
        pace_d, source, basis = ref["weekly_uses"], ref["pace_source"], ref["pace_basis"]
        ref_id = ref["pass_id"]
        out["past_pace"] = {
            "pass_id": ref_id,
            "weekly_uses": _num2(pace_d),
            "source": source,
            "basis": basis,
            "reference_count": len(refs),
        }
    days = (expires_on - as_of_d).days
    weeks = _d(days) / _d(7)
    required_weekly = _d(total_sessions) / weeks if weeks > 0 else None
    projected_used = min(_d(total_sessions), pace_d * weeks)
    projected_unused = max(_d(total_sessions) - projected_used, Decimal("0"))
    unit_value = _d(price) / _d(total_sessions)
    projected_waste = _won(projected_unused * unit_value)
    waste_ratio = float((projected_unused / _d(total_sessions)).quantize(Decimal("0.0001")))
    messages: list[str] = []
    rules: list[str] = []
    warn = False
    if required_weekly is not None and pace_d < required_weekly:
        warn = True
        rules.append("pace_below_required")
        messages.append(
            f"본전을 채우려면 주당 {_num2(required_weekly)}회가 필요한데, 과거 속도는 주 "
            f"{_num2(pace_d)}회예요"
        )
    if waste_ratio >= 0.3:
        warn = True
        rules.append("projected_unused_over_30pct")
        messages.append(
            f"과거 속도대로면 만료까지 {_num2(projected_used)}회만 쓰고 약 "
            f"{_num2(projected_unused)}회(약 {projected_waste:,}원)가 남을 수 있어요"
        )
    if not warn:
        rules.append("within_past_pace")
        messages.append(
            f"과거 속도(주 {_num2(pace_d)}회)면 만료 전에 {_num2(projected_used)}회를 쓸 수 있어요"
        )
    out.update(
        level="warn" if warn else "ok",
        warning=warn,
        messages=messages,
        rules=rules,
        figures={
            "weekly_uses_required": _num2(required_weekly) if required_weekly is not None else None,
            "past_weekly_uses": _num2(pace_d),
            "weeks_left": _num2(weeks),
            "projected_used_sessions": _num2(projected_used),
            "projected_unused_sessions": _num2(projected_unused),
            "projected_unused_value_krw": projected_waste,
            "projected_unused_ratio": waste_ratio,
            "price_per_session_krw": _won(unit_value),
        },
    )
    return out


def spend_warnings(store, *, as_of: date | None = None) -> dict[str, Any]:
    """가진 이용권 과다 지출 경고 규칙 — 실측 속도로 만료 전 다 못 쓸 것으로 보이면 경고."""
    as_of_d = as_of or now_kst().date()
    rows = []
    for p in store.list_passes():
        logs = prevention.usage_logs(store, p.pass_id)
        pace = prevention.predict_pace(p, logs, as_of_d)
        if pace.get("status") != "likely_unused":
            continue
        rows.append(
            {
                "pass_id": p.pass_id,
                "product_name": p.contract.product_name,
                "status": pace.get("status"),
                "projected_unused_sessions": pace.get("projected_unused_sessions"),
                "projected_unused_value": pace.get("projected_unused_value"),
                "message": pace.get("message"),
                "rule": "pace_below_required",
            }
        )
    return {
        "as_of": as_of_d.isoformat(),
        "warning_count": len(rows),
        "warnings": rows,
        "note": "실측 이용 기록이 3일 이상 있는 이용권만 경고해요",
    }


# =============================================================== F02-08 예측 ↔ 실제


def _prediction_projection(p, pace: Decimal, horizon_days: int, as_of: date) -> dict[str, Any]:
    total = p.contract.total_sessions
    used = p.usage.used_sessions
    price = p.contract.price
    remaining = max(total - used, 0) if total is not None and used is not None else None
    unit_value = _d(price) / _d(total) if price is not None and total and total > 0 else None
    return twin._horizon_projection(
        remaining=remaining,
        weekly_uses=pace,
        unit_value=unit_value,
        expires_on=p.contract.expires_on,
        as_of=as_of,
        horizon_days=horizon_days,
    )


def save_prediction(
    store,
    *,
    pass_id: str,
    as_of: date | None = None,
    horizon_days: int = 30,
    current_weekly_uses: float | None = None,
) -> dict[str, Any]:
    """지금 시점의 예측을 스냅샷으로 저장한다(나중에 실제와 맞춰 본다)."""
    as_of_d = as_of or now_kst().date()
    p = store.get_pass(pass_id)
    if p is None:
        raise twin.TwinError(404, "pass_not_found", f"이용권 없음: {pass_id}")
    if horizon_days <= 0 or horizon_days > 365:
        raise twin.TwinError(422, "invalid_horizon", "horizon_days는 1~365일 사이여야 해요")
    logs = prevention.usage_logs(store, pass_id)
    pace, source, basis = twin.infer_weekly_uses(p, logs, as_of_d, current_weekly_uses)
    if pace is None or p.usage.used_sessions is None:
        raise twin.TwinError(
            422,
            "insufficient_data",
            "이용 속도나 사용 횟수를 알 수 없어 예측 스냅샷을 만들지 않았어요",
        )
    proj = _prediction_projection(p, pace, horizon_days, as_of_d)
    snapshot_id = "pred-" + _h(pass_id, as_of_d.isoformat(), str(horizon_days))[:16]
    target_on = as_of_d + timedelta(days=horizon_days)
    doc = {
        "snapshot_id": snapshot_id,
        "pass_id": pass_id,
        "product_name": p.contract.product_name,
        "as_of": as_of_d.isoformat(),
        "horizon_days": horizon_days,
        "target_on": target_on.isoformat(),
        "used_at_snapshot": p.usage.used_sessions,
        "remaining_snapshot": (
            max(p.contract.total_sessions - p.usage.used_sessions, 0)
            if p.contract.total_sessions is not None
            else None
        ),
        "weekly_uses": _num2(pace),
        "pace_source": source,
        "pace_basis": basis,
        "predicted_used_sessions": proj.get("used_sessions"),
        "predicted_unused_sessions": proj.get("unused_sessions"),
        "predicted_unused_value_krw": proj.get("unused_expiry_value_krw"),
        "predicted_expiring_sessions": proj.get("expiring_sessions"),
        "expires_on": p.contract.expires_on.isoformat() if p.contract.expires_on else None,
        "created_at": now_kst().isoformat(),
        "basis": proj.get("basis"),
    }
    store.put_doc(PREDICTION_DOC, snapshot_id, doc)
    return {**doc, "saved": True}


def match_predictions(
    store, *, as_of: date | None = None, pass_id: str | None = None
) -> dict[str, Any]:
    """기간이 끝난 예측 스냅샷을 실제 사용·미사용과 맞춰 오차와 적중률을 집계한다."""
    as_of_d = as_of or now_kst().date()
    docs = [body for _id, _v, body in store.list_docs(PREDICTION_DOC)]
    if pass_id is not None:
        docs = [d for d in docs if d.get("pass_id") == pass_id]
    docs.sort(key=lambda d: (d.get("target_on") or "", d.get("snapshot_id") or ""))
    items: list[dict[str, Any]] = []
    for snap in docs:
        target = date.fromisoformat(snap["target_on"])
        item: dict[str, Any] = {
            "snapshot_id": snap["snapshot_id"],
            "pass_id": snap["pass_id"],
            "as_of": snap["as_of"],
            "target_on": snap["target_on"],
            "horizon_days": snap["horizon_days"],
            "predicted_used_sessions": snap.get("predicted_used_sessions"),
            "predicted_unused_sessions": snap.get("predicted_unused_sessions"),
            "predicted_unused_value_krw": snap.get("predicted_unused_value_krw"),
        }
        if target > as_of_d:
            item.update(status="pending", message="예측 기간이 아직 끝나지 않았어요")
            items.append(item)
            continue
        p = store.get_pass(snap["pass_id"])
        if p is None or p.usage.used_sessions is None:
            item.update(status="unknown", message="이용권이나 사용 기록이 없어 맞춰 보지 못했어요")
            items.append(item)
            continue
        actual_used = max(int(p.usage.used_sessions) - int(snap["used_at_snapshot"]), 0)
        remaining_snapshot = snap.get("remaining_snapshot")
        actual_unused = (
            max(int(remaining_snapshot) - actual_used, 0)
            if remaining_snapshot is not None
            else None
        )
        pred_used = float(snap.get("predicted_used_sessions") or 0.0)
        error = round(actual_used - pred_used, 2)
        abs_error = round(abs(error), 2)
        tolerance = max(1.0, 0.2 * pred_used)
        hit = abs_error <= tolerance
        item.update(
            status="matched",
            actual_used_sessions=actual_used,
            actual_unused_sessions=actual_unused,
            error_sessions=error,
            abs_error_sessions=abs_error,
            tolerance_sessions=round(tolerance, 2),
            hit=hit,
            message=(
                f"예측 {pred_used:.1f}회 vs 실제 {actual_used}회 (오차 {error:+.1f}회)"
                + (" — 적중" if hit else " — 벗어남")
            ),
        )
        items.append(item)
    matched = [i for i in items if i["status"] == "matched"]
    pending = [i for i in items if i["status"] == "pending"]
    hit_count = sum(1 for i in matched if i.get("hit"))
    return {
        "as_of": as_of_d.isoformat(),
        "snapshot_count": len(items),
        "matched_count": len(matched),
        "pending_count": len(pending),
        "hit_count": hit_count,
        "hit_rate": round(hit_count / len(matched), 4) if matched else None,
        "mean_abs_error_sessions": (
            round(sum(i["abs_error_sessions"] for i in matched) / len(matched), 2)
            if matched
            else None
        ),
        "mean_error_sessions": (
            round(sum(i["error_sessions"] for i in matched) / len(matched), 2) if matched else None
        ),
        "items": items,
        "note": "적중 = 오차가 max(1회, 예측의 20%) 이내. 기간이 끝난 스냅샷만 집계해요",
    }


# =============================================================== F02-06 일정 최적화·.ics·승인


def _ics_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def build_ics(
    events: list[dict[str, Any]],
    *,
    now_dt: datetime | None = None,
    cal_name: str = "떼돈 이용 일정",
) -> str:
    """일정 목록 → VCALENDAR 문자열(종일 일정). UID는 일정 내용 해시로 결정적이다."""
    at = now_dt or now_kst()
    stamp = at.strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ttedon//twin-schedule//KO",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_escape(cal_name)}",
    ]
    for ev in events:
        d = date.fromisoformat(ev["date"])
        uid = _h(ev.get("pass_id") or "", ev["date"], ev.get("title") or "")[:16]
        lines += [
            "BEGIN:VEVENT",
            f"UID:{uid}@ttedon.local",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{d.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(d + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{_ics_escape(str(ev.get('title') or '이용권 이용'))}",
            f"DESCRIPTION:{_ics_escape(str(ev.get('description') or ''))}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _plan_visits(
    *,
    pass_id: str,
    title: str,
    remaining: int,
    expires_on: date | None,
    as_of: date,
    horizon_days: int,
    weekly_pace: Decimal | None,
    preferred_weekdays: list[int],
) -> list[dict[str, Any]]:
    """만료 전에 남은 횟수를 고르게 배치한다(하루 1회·같은 요일 선호)."""
    last_day = expires_on if expires_on is not None else as_of + timedelta(days=horizon_days)
    end = min(last_day, as_of + timedelta(days=horizon_days))
    start = as_of + timedelta(days=1)
    if end < start or remaining <= 0:
        return []
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    if weekly_pace is not None:
        wanted = min(remaining, max(int(math.ceil(float(weekly_pace) * len(days) / 7.0)), 0))
        # 만료가 horizon 안이면 남은 횟수를 다 소진하는 것이 목표
    else:
        wanted = remaining
    wanted = min(max(wanted, min(remaining, 1)), len(days), remaining)
    if wanted <= 0:
        return []
    # 고르게 펼치기: index = round(i * (len(days)-1) / (wanted-1))
    if wanted == 1:
        idxs = [(len(days) - 1) // 2]
    else:
        idxs = sorted({round(i * (len(days) - 1) / (wanted - 1)) for i in range(wanted)})
    chosen = [days[i] for i in idxs]
    # 선호 요일(패턴 상위 요일)이 있으면 가장 가까운 날로 옮긴다(중복·역순 없이)
    if preferred_weekdays:
        pref = set(preferred_weekdays)
        used: set[date] = set()
        moved: list[date] = []
        for d in chosen:
            cand = d
            if cand.weekday() not in pref:
                for delta in range(1, 7):
                    for sign in (1, -1):
                        c = d + timedelta(days=sign * delta)
                        if start <= c <= end and c not in used and c not in moved:
                            cand = c
                            break
                    if cand.weekday() in pref:
                        break
            while cand in used or cand in moved:
                cand = cand + timedelta(days=1)
                if cand > end:
                    cand = start
            moved.append(cand)
            used.add(cand)
        chosen = sorted(moved)
    out = []
    for n, d in enumerate(chosen, start=1):
        out.append(
            {
                "date": d.isoformat(),
                "weekday": _WEEKDAY_LABEL[d.weekday()],
                "title": f"{title} {n}/{len(chosen)}회차",
                "pass_id": pass_id,
                "kind": "pass_visit",
                "all_day": True,
                "description": f"떼돈 이용 일정 · 남은 {remaining}회 중 {n}번째 이용 제안",
            }
        )
    return out


def schedule_plan(
    store,
    *,
    as_of: date | None = None,
    pass_id: str | None = None,
    horizon_days: int = 30,
    current_weekly_uses: float | None = None,
) -> dict[str, Any]:
    """이용권별 남은 횟수를 만료 전에 배치한 통합 일정 초안 + .ics. 승인 전에는 쓰지 않는다."""
    as_of_d = as_of or now_kst().date()
    if horizon_days <= 0 or horizon_days > 180:
        raise twin.TwinError(422, "invalid_horizon", "horizon_days는 1~180일 사이여야 해요")
    if pass_id is not None:
        target = store.get_pass(pass_id)
        if target is None:
            raise twin.TwinError(404, "pass_not_found", f"이용권 없음: {pass_id}")
        passes = [target]
    else:
        passes = list(store.list_passes())

    events: list[dict[str, Any]] = []
    breakdown: list[dict[str, Any]] = []
    for p in passes:
        total, used = p.contract.total_sessions, p.usage.used_sessions
        remaining = max(total - used, 0) if total is not None and used is not None else None
        expires_on = p.contract.expires_on
        logs = prevention.usage_logs(store, p.pass_id)
        pace, pace_source, _basis = twin.infer_weekly_uses(p, logs, as_of_d, current_weekly_uses)
        pattern = usage_pattern(store, pass_id=p.pass_id, as_of=as_of_d)
        pref = []
        if pattern.get("status") == "ok" and pattern.get("by_weekday"):
            ranked = sorted(pattern["by_weekday"], key=lambda w: (-w["count"], w["weekday"]))
            pref = [w["weekday"] for w in ranked[:2] if w["count"] > 0]
        if remaining is None or remaining <= 0:
            breakdown.append(
                {
                    "pass_id": p.pass_id,
                    "scheduled": 0,
                    "reason": "no_remaining_sessions" if remaining == 0 else "missing_sessions",
                }
            )
            continue
        if expires_on is not None and expires_on < as_of_d:
            breakdown.append({"pass_id": p.pass_id, "scheduled": 0, "reason": "expired"})
            continue
        visits = _plan_visits(
            pass_id=p.pass_id,
            title=f"{p.business.name} {p.contract.product_name}".strip(),
            remaining=remaining,
            expires_on=expires_on,
            as_of=as_of_d,
            horizon_days=horizon_days,
            weekly_pace=pace,
            preferred_weekdays=pref,
        )
        events.extend(visits)
        breakdown.append(
            {
                "pass_id": p.pass_id,
                "product_name": p.contract.product_name,
                "remaining_sessions": remaining,
                "expires_on": expires_on.isoformat() if expires_on else None,
                "days_left": (expires_on - as_of_d).days if expires_on else None,
                "weekly_pace": _num2(pace) if pace is not None else None,
                "pace_source": pace_source,
                "preferred_weekdays": pref,
                "scheduled": len(visits),
                "reason": None if visits else "no_slots_before_expiry",
            }
        )
    events.sort(key=lambda e: (e["date"], e["pass_id"]))
    plan_id = (
        "sch-"
        + _h(as_of_d.isoformat(), str(horizon_days), json.dumps(events, ensure_ascii=False))[:16]
    )
    ics = build_ics(events)
    plan = {
        "plan_id": plan_id,
        "as_of": as_of_d.isoformat(),
        "horizon_days": horizon_days,
        "pass_id": pass_id,
        "event_count": len(events),
        "events": events,
        "breakdown": breakdown,
        "approval_required": True,
        "approval_status": "pending",
        "written_to_calendar": False,
        "ics": ics,
        "ics_sha256": hashlib.sha256(ics.encode("utf-8")).hexdigest(),
        "ics_url": f"/api/twin/schedule/{plan_id}.ics",
        "note": (
            "일정 초안이에요. 승인해야 캘린더에 기록하며, 승인 없이는 아무것도 쓰지 않아요. "
            "외부 Google Calendar 쓰기 권한은 아직 연결되어 있지 않아 앱 내 달력 장부에 기록돼요"
        ),
    }
    store.put_doc(SCHEDULE_DOC, plan_id, plan)
    return {**plan, "saved": True}


def get_schedule_plan(store, plan_id: str) -> dict[str, Any]:
    hit = store.get_doc(SCHEDULE_DOC, plan_id)
    if hit is None:
        raise twin.TwinError(404, "plan_not_found", f"일정 초안 없음: {plan_id}")
    return dict(hit[1])


def approve_schedule(store, plan_id: str, *, approved: bool = True) -> dict[str, Any]:
    """일정 초안 승인 → 앱 내 달력 장부에 기록. 같은 승인을 두 번 눌러도 기록은 1건."""
    with store.lock:
        hit = store.get_doc(SCHEDULE_DOC, plan_id)
        if hit is None:
            raise twin.TwinError(404, "plan_not_found", f"일정 초안 없음: {plan_id}")
        plan = dict(hit[1])
        if not approved:
            plan["approval_status"] = "rejected"
            plan["rejected_at"] = now_kst().isoformat()
            store.put_doc(SCHEDULE_DOC, plan_id, plan)
            return {
                "plan_id": plan_id,
                "approved": False,
                "approval_status": "rejected",
                "written_to_calendar": False,
                "event_count": 0,
            }
        existing = store.get_doc(CALENDAR_WRITE_DOC, plan_id)
        if existing is not None:
            write = dict(existing[1])
            return {**write, "approved": True, "duplicate": True, "written_to_calendar": True}
        moment = now_kst().isoformat()
        write = {
            "plan_id": plan_id,
            "target": "local_calendar",
            "status": "written",
            "event_count": len(plan.get("events") or []),
            "events": plan.get("events") or [],
            "ics_sha256": plan.get("ics_sha256"),
            "written_at": moment,
        }
        store.put_doc(CALENDAR_WRITE_DOC, plan_id, write)
        plan["approval_status"] = "approved"
        plan["approved_at"] = moment
        plan["written_to_calendar"] = True
        store.put_doc(SCHEDULE_DOC, plan_id, plan)
        return {**write, "approved": True, "duplicate": False, "written_to_calendar": True}


def list_calendar_writes(store) -> dict[str, Any]:
    rows = [dict(body) for _id, _v, body in store.list_docs(CALENDAR_WRITE_DOC)]
    rows.sort(key=lambda r: (str(r.get("written_at") or ""), r.get("plan_id") or ""))
    return {
        "count": len(rows),
        "writes": rows,
        "target": "local_calendar",
        "note": "외부 Google Calendar 쓰기 권한이 연결되면 같은 목록을 그대로 밀어 넣어요",
    }


# =============================================================== F11-06 음성 목표 금액·기간

_KO_SMALL = {
    "한": 1,
    "두": 2,
    "세": 3,
    "네": 4,
    "다섯": 5,
    "여섯": 6,
    "일곱": 7,
    "여덟": 8,
    "아홉": 9,
    "열": 10,
    "반": 0.5,
}
_AMOUNT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(억|만|천)?\s*원?")
_BARE_AMOUNT_RE = re.compile(r"^[\d,]+$")
_PERIOD_RE = re.compile(r"(\d+|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(개월|달|주|일|년)")
_UNIT_DAYS = {"일": 1, "주": 7, "개월": 30, "달": 30, "년": 365}
_SESSIONS_RE = re.compile(r"(\d+)\s*회")


def _amount_tokens(text: str) -> list[tuple[int, bool]]:
    """(원 단위 금액, 단위가 붙었는지) 목록. '50만원'→(500000, True), '300,000원'→(300000, True)."""
    out: list[tuple[int, bool]] = []
    for m in _AMOUNT_RE.finditer(text):
        num = float(m.group(1).replace(",", ""))
        unit = m.group(2)
        has_won = "원" in m.group(0)
        if unit is None and not has_won:
            # 기간 숫자(3개월의 3)나 일반 숫자를 금액으로 세지 않는다
            continue
        mult = {"억": 100_000_000, "만": 10_000, "천": 1_000}.get(unit or "", 1)
        val = num * mult
        if unit is None and has_won and val < 1000 and re.search(r"\d\s*$", text[: m.start()]):
            pass
        out.append((int(round(val)), has_won or unit is not None))
    return out


def parse_goal_utterance(text: str, *, current_weekly_uses: float | None = None) -> dict[str, Any]:
    """음성 문장에서 목표 금액·기간·횟수를 읽어 계산한다.

    - '3개월 동안 50만원' → 월/주/일 필요 금액
    - '30회 180만원' → 회당 단가·본전에 필요한 주당 횟수(기간이 있으면)
    - ``current_weekly_uses``(지금 속도)를 주면 만료까지 남는 횟수·손실액을 계산한다
    """
    clean = (text or "").strip()
    out: dict[str, Any] = {
        "text": clean,
        "complete": False,
        "missing": [],
        "amount_krw": None,
        "period_days": None,
        "period_label": None,
        "sessions": None,
        "required": None,
        "loss": None,
        "basis": "한 달 30일·일주일 7일 기준 단순 나눗셈",
    }
    if not clean:
        out["missing"] = ["amount", "period"]
        return out
    # 기간을 먼저 지우고 금액을 읽어 '3개월'의 3이 금액으로 잡히지 않게 한다
    period_match = _PERIOD_RE.search(clean)
    stripped = clean
    if period_match:
        raw_n, unit = period_match.group(1), period_match.group(2)
        try:
            n = _KO_SMALL[raw_n] if raw_n in _KO_SMALL else int(raw_n)
        except (KeyError, ValueError):
            n = None
        if n:
            days = int(round(n * _UNIT_DAYS[unit]))
            out["period_days"] = days
            out["period_label"] = f"{raw_n}{unit}"
        stripped = clean[: period_match.start()] + " " + clean[period_match.end() :]
    sm = _SESSIONS_RE.search(stripped)
    if sm:
        out["sessions"] = int(sm.group(1))
        stripped = stripped[: sm.start()] + " " + stripped[sm.end() :]
    amounts = _amount_tokens(stripped)
    if amounts:
        # 가장 큰 금액을 목표액(또는 결제가)으로 본다(부가 금액이 여럿이면 합산하지 않고 최댓값)
        out["amount_krw"] = max(v for v, _ in amounts)
    if out["amount_krw"] is None:
        out["missing"].append("amount")
    if out["period_days"] is None and out["sessions"] is None:
        out["missing"].append("period")
    price_per_session = None
    if out["amount_krw"] is not None and out["sessions"]:
        price_per_session = _won(_d(out["amount_krw"]) / _d(out["sessions"]))
        out["price_per_session_krw"] = price_per_session
    weeks = _d(out["period_days"]) / _d(7) if out["period_days"] else None
    required_weekly = None
    if out["sessions"] and weeks and weeks > 0:
        required_weekly = _d(out["sessions"]) / weeks
    if required_weekly is not None:
        out["required_weekly_uses"] = _num2(required_weekly)
    if current_weekly_uses is not None and out["sessions"] and weeks:
        pace = _d(current_weekly_uses)
        projected_used = min(_d(out["sessions"]), pace * weeks)
        unused = max(_d(out["sessions"]) - projected_used, Decimal("0"))
        loss_value = _won(unused * _d(price_per_session)) if price_per_session is not None else None
        out["loss"] = {
            "current_weekly_uses": _num2(pace),
            "weeks_left": _num2(weeks),
            "projected_used_sessions": _num2(projected_used),
            "projected_unused_sessions": _num2(unused),
            "projected_unused_value_krw": loss_value,
            "message": (
                f"주 {_num2(pace)}회 속도면 {_num2(projected_used)}회만 쓰고 "
                f"{_num2(unused)}회(약 {loss_value:,}원)가 남을 수 있어요"
                if loss_value is not None
                else f"주 {_num2(pace)}회 속도면 {_num2(projected_used)}회만 쓸 수 있어요"
            ),
        }
    if out["amount_krw"] is not None and out["period_days"] and not out["sessions"]:
        days = out["period_days"]
        amount = _d(out["amount_krw"])
        weeks = _d(days) / _d(7)
        months = _d(days) / _d(30)
        out.update(
            complete=True,
            required={
                "daily_krw": _won(amount / _d(days)),
                "weekly_krw": _won(amount / weeks),
                "monthly_krw": _won(amount / months),
            },
            message=(
                f"{out['amount_krw']:,}원을 {out['period_label']}({days}일) 동안 모으려면 "
                f"한 달 약 {_won(amount / months):,}원, 일주일 약 {_won(amount / weeks):,}원이에요"
            ),
        )
    elif (
        out["amount_krw"] is not None
        and out["sessions"]
        and (out["period_days"] is None or required_weekly is not None)
    ):
        days_part = (
            f", {out['period_label']}({out['period_days']}일)이면 "
            f"주 {_num2(required_weekly)}회 필요"
            if required_weekly is not None
            else ""
        )
        out.update(
            complete=True,
            message=(
                f"{out['sessions']}회 {out['amount_krw']:,}원이면 회당 약 "
                f"{price_per_session:,}원이에요{days_part}"
                if price_per_session is not None
                else f"{out['sessions']}회 이용권이에요"
            ),
        )
    else:
        out["message"] = (
            "금액과 기간(또는 횟수)을 함께 말해 주세요 (예: 50만원 3개월, 30회 180만원)"
        )
    return out


__all__ = [
    "CALENDAR_WRITE_DOC",
    "HORIZONS",
    "LIFE_CHANGES",
    "PATTERN_MIN_DAYS",
    "PREDICTION_DOC",
    "SCHEDULE_DOC",
    "approve_schedule",
    "build_ics",
    "get_schedule_plan",
    "life_scenarios",
    "list_calendar_writes",
    "match_predictions",
    "parse_goal_utterance",
    "prepurchase_warning",
    "save_prediction",
    "schedule_plan",
    "spend_warnings",
    "usage_pattern",
]
