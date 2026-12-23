"""선결제 예방 (02-02 이용 속도 예측 · 02-08 선결제 전 체크리스트)."""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

USAGE_LOG = "usage_log"


def log_usage(store, pass_id: str, used_sessions: int | None, on: date, **extra: Any) -> None:
    """사용량 기록이 실제로 들어올 때마다 한 줄 남긴다 (예측의 실측 표본)."""
    if used_sessions is None:
        return
    from app.approval.store import new_id, now

    body = {
        "pass_id": pass_id,
        "on": on.isoformat(),
        "used_sessions": int(used_sessions),
        "recorded_at": now().isoformat(),
        **extra,
    }
    with store.lock:
        store.put_doc(USAGE_LOG, new_id("ulog"), body)


def usage_logs(store, pass_id: str) -> list[dict[str, Any]]:
    rows = [
        body
        for _id, _v, body in store.list_docs(USAGE_LOG)
        if body.get("pass_id") == pass_id and body.get("used_sessions") is not None
    ]
    return sorted(rows, key=lambda r: (r.get("on", ""), r.get("recorded_at", "")))


def _r(x: float, nd: int = 1) -> float:
    return round(float(x), nd)


def predict_pace(p, logs: list[dict[str, Any]], as_of: date) -> dict[str, Any]:
    """만료 전에 남은 회차를 다 쓸 수 있는지 — 실측 기록만으로 계산한다.

    기록이 부족하면(관측 기간 3일 미만·이용 증가 0) 숫자를 만들지 않고 말하지 않는다.
    만료일·회차가 모르면 예측하지 않는다.
    """
    total, used = p.contract.total_sessions, p.usage.used_sessions
    base: dict[str, Any] = {
        "pass_id": p.pass_id,
        "as_of": as_of.isoformat(),
        "expires_on": p.contract.expires_on.isoformat() if p.contract.expires_on else None,
        # 이용권 요약(항상 서버가 계산): 전체/사용/남은 횟수와 만료까지 남은 일수(모르면 None)
        "total_sessions": total,
        "used_sessions": used,
        "remaining_sessions": (
            max(total - used, 0) if total is not None and used is not None else None
        ),
        "days_left": (
            (p.contract.expires_on - as_of).days if p.contract.expires_on is not None else None
        ),
        "method": None,
        "sample": {"events": 0, "span_days": 0, "used_in_span": 0},
    }
    if p.contract.expires_on is None:
        return {
            **base,
            "status": "unknown",
            "reason": "no_expiry_date",
            "message": "만료일이 없어 만료 전에 다 쓸 수 있을지 예측하지 않아요",
        }
    if total is None or used is None:
        return {
            **base,
            "status": "unknown",
            "reason": "missing_usage",
            "message": "총 회차나 사용 횟수를 몰라 예측하지 않아요",
        }
    remaining = max(total - used, 0)
    base["remaining_sessions"] = remaining
    if as_of > p.contract.expires_on:
        return {
            **base,
            "status": "expired",
            "reason": "expired",
            "message": "이용권 유효기간이 이미 지났어요",
        }
    if remaining == 0:
        return {
            **base,
            "status": "all_used",
            "reason": "all_used",
            "message": "남은 회차가 없어요. 다 썼어요",
        }

    # 실측 구간: 사용 로그 두 점 이상 → 첫 점과 마지막 점 사이
    points = [
        (date.fromisoformat(r["on"]), int(r["used_sessions"]))
        for r in logs
        if r.get("on") and date.fromisoformat(r["on"]) <= as_of
    ]
    points.sort()
    span_days = 0
    gain = 0
    method = None
    events = len(points)
    if len(points) >= 2 and points[-1][0] > points[0][0]:
        span_days = (points[-1][0] - points[0][0]).days
        gain = points[-1][1] - points[0][1]
        method = "usage_log_rate"
    elif (
        p.usage.last_used_on is not None
        and p.contract.signed_on is not None
        and p.usage.last_used_on > p.contract.signed_on
        and used > 0
    ):
        span_days = (p.usage.last_used_on - p.contract.signed_on).days
        gain = used
        method = "contract_elapsed_rate"
    if method is None or span_days < 3 or gain <= 0:
        return {
            **base,
            "sample": {"events": events, "span_days": span_days, "used_in_span": max(gain, 0)},
            "status": "insufficient_data",
            "reason": "insufficient_usage_history",
            "message": "이용 기록이 부족해 예측하지 않아요 (관측 기간이 3일 이상이어야 해요)",
        }

    rate = gain / span_days  # 하루 평균 사용 회차
    days_left = (p.contract.expires_on - as_of).days
    projected_used = used + rate * days_left
    will_exhaust = projected_used >= total
    out: dict[str, Any] = {
        **base,
        "scope": "count_only",
        "method": method,
        "sample": {"events": events, "span_days": span_days, "used_in_span": gain},
        "rate_per_week": _r(rate * 7),
        "days_left": days_left,
        "projected_used_at_expiry": _r(projected_used),
        "projected_unused_sessions": 0.0 if will_exhaust else _r(total - projected_used),
        "projected_unused_value": 0
        if will_exhaust
        else _wasted_value(p, total, total - projected_used),
        "will_exhaust_before_expiry": bool(will_exhaust),
        "confidence": "low" if span_days < 7 else "medium" if span_days < 21 else "high",
        "basis": (
            f"{span_days}일 동안 {gain}회 사용(하루 {rate:.2f}회) → 남은 {days_left}일이면 "
            f"약 {projected_used - used:.1f}회 더 사용 (남은 {remaining}회)"
        ),
    }
    if will_exhaust:
        need_days = remaining / rate
        exhaust_on = as_of + timedelta(days=math.ceil(need_days))
        out.update(
            status="likely_exhaust",
            exhaust_on=exhaust_on.isoformat(),
            message=(
                f"이 속도면 {exhaust_on.isoformat()}쯤 다 써요 "
                f"(만료 {p.contract.expires_on.isoformat()})"
            ),
        )
    else:
        out.update(
            status="likely_unused",
            exhaust_on=None,
            message=(
                f"이 속도면 만료일까지 {_r(total - projected_used)}회가 남아요 "
                f"(약 {_wasted_value(p, total, total - projected_used):,}원어치)"
                if p.contract.price is not None
                else f"이 속도면 만료일까지 {_r(total - projected_used)}회가 남아요"
            ),
        )
    return out


def _wasted_value(p, total: int, unused: float) -> int:
    if p.contract.price is None:
        return 0
    return max(p.contract.price * int(round(min(unused, total))) // total, 0)


# ---------------------------------------------------------------- 02-08 선결제 전 체크리스트

_BIZ_LABEL = {
    "active": "계속사업(정상 영업)",
    "suspended": "휴업",
    "closed": "폐업",
    "unregistered": "국세청에 없는 번호",
}


def build_checklist(
    *,
    price: int | None = None,
    months: int | None = None,
    method: str | None = None,
    biz_reg_no: str | None = None,
    biz_status: dict[str, Any] | None = None,
    business_name: str | None = None,
) -> dict[str, Any]:
    """선결제(이용권 결제) 전에 확인할 항목. 입력에 따라 필요한 항목만 더한다."""
    items: list[dict[str, Any]] = [
        {
            "id": "refund_clause",
            "required": True,
            "question": "계약서에 환불·위약금·해지 조항이 적혀 있나요?",
            "why": "분쟁이 났을 때 돌려받을 기준이 이 문장이에요. 조항이 없으면 받기 어려워요",
        },
        {
            "id": "identity",
            "required": True,
            "question": "상호·지점·사업자등록번호가 계약서와 결제 화면이 같나요?",
            "why": "다른 지점·다른 사업자 이름이면 분쟁 상대가 달라져요",
        },
        {
            "id": "biz_status",
            "required": True,
            "question": "사업자 상태(계속사업·휴업·폐업)를 확인했나요?",
            "why": "공지 없이 폐업했는지 먼저 보는 가장 빠른 확인이에요",
        },
        {
            "id": "guarantee",
            "required": True,
            "question": "선수금 보증보험(회원권 보증) 가입을 확인했나요?",
            "why": "보증이 확인돼야 폐업 때 보증기관 경로를 쓸 수 있어요",
        },
        {
            "id": "period",
            "required": True,
            "question": "총 회차·유효기간(만료일)을 적어 두었나요?",
            "why": "유효기간이 지나면 남은 회차를 못 쓸 수 있어요",
        },
        {
            "id": "receipt",
            "required": True,
            "question": "결제 증빙(카드 매출전표·계좌이체 내역·현금영수증)을 받았나요?",
            "why": "결제 사실을 증명하는 자료예요",
        },
        {
            "id": "written",
            "required": False,
            "question": "구두 약속(연기·양도·환불)을 계약서나 문자로 남겼나요?",
            "why": "말로만 한 약속은 확인이 안 돼요",
        },
    ]
    if method == "card_installment" or (months is not None and months >= 2):
        items.append(
            {
                "id": "installment",
                "required": True,
                "question": (
                    "카드 할부로 결제하나요? 할부 개월·납부 회차·다음 청구일을 적어 두었나요?"
                ),
                "why": "할부는 카드사에 할부 항변권을 물어볼 수 있는 경로가 생겨요",
            }
        )
    if price is not None and price >= 500_000:
        items.append(
            {
                "id": "large_amount",
                "required": False,
                "question": (
                    "금액이 50만 원 이상이에요. 환급식(이용 회차 비례)과 "
                    "소비자분쟁해결기준을 확인했나요?"
                ),
                "why": "금액이 클수록 위약금 문구가 돌려받을 금액을 크게 줄일 수 있어요",
            }
        )
    out: dict[str, Any] = {
        "business_name": business_name,
        "biz_reg_no": biz_reg_no,
        "biz_status": biz_status,
        "count": len(items),
        "items": items,
        "note": (
            "결제 전에 항목을 하나씩 확인해 보세요. 판단은 직접 하고, 떼돈은 이상 징후만 알려요"
        ),
    }
    if biz_status and biz_status.get("ok") is True and biz_status.get("status"):
        status = str(biz_status["status"])
        demo = biz_status.get("source") == "fake"
        label = _BIZ_LABEL.get(status, status)
        if demo:  # 연습용 명부는 실제 조회가 아니다
            label = "확인하지 못했어요" if status == "unregistered" else f"연습용 조회 · {label}"
        out["biz_status_label"] = label
        if demo and status == "unregistered":
            out["warning"] = None
            return out
        out["warning"] = (
            f"조회상 '{out['biz_status_label']}' 상태예요 — 결제 전에 사업자에게 직접 확인해 주세요"
            if status != "active"
            else None
        )
        if status != "active":
            out["items"].insert(
                0,
                {
                    "id": "biz_status_warning",
                    "required": True,
                    "question": out["warning"],
                    "why": "사업자 상태 조회 결과가 정상 영업이 아니에요",
                    "risk": status,
                },
            )
            out["count"] = len(out["items"])
    return out
