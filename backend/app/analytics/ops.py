"""운영 분석 집계 (B18 · B09 · B10) — 저장소 문서를 날짜별로 세는 순수 함수.

외부 호출·유료 API 0건. 관리자 화면이 보는 값은 모두 저장소에 이미 쌓인 기록을 KST 날짜로
묶어 센 것이다(지어내는 값 없음).

- B18 일별 운영 지표: 결제 시도·결제 승인·환불, 공유 링크·유입 단계, 실험 배정·노출·전환,
  문의·신고 접수·종결, 제휴 클릭·예약.
- B09 공유 유입 집계: 토큰·점검별 click → free → paid 건수와 전환율.
- B10 전환 실험: 실험별 군(A/B) 배정·노출·전환과 전환율.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from app.support.service import OPEN_STATUSES
from app.v15.common import KST, now_kst

METRIC_ORDER = (
    "payments_created",
    "payments_paid_count",
    "payments_paid_krw",
    "refunds_count",
    "refunds_krw",
    "share_links_created",
    "funnel_click",
    "funnel_free",
    "funnel_paid",
    "experiment_assigned",
    "experiment_exposed",
    "experiment_converted",
    "support_opened",
    "support_closed",
    "partner_clicks",
    "partner_bookings",
)

METRIC_LABEL = {
    "payments_created": "결제 시도",
    "payments_paid_count": "결제 승인 건",
    "payments_paid_krw": "결제 승인액(원)",
    "refunds_count": "환불 건",
    "refunds_krw": "환불액(원)",
    "share_links_created": "공유 링크 생성",
    "funnel_click": "공유 유입 클릭",
    "funnel_free": "무료 미리보기 확인",
    "funnel_paid": "유료 잠금해제",
    "experiment_assigned": "실험 배정",
    "experiment_exposed": "실험 노출",
    "experiment_converted": "실험 전환",
    "support_opened": "문의·신고 접수",
    "support_closed": "문의·신고 종결",
    "partner_clicks": "제휴 클릭",
    "partner_bookings": "제휴 예약",
}

FUNNEL_STAGES = ("click", "free", "paid")
EXPERIMENT_VARIANTS = ("A", "B")


def _empty_bucket() -> dict[str, int]:
    return {key: 0 for key in METRIC_ORDER}


def _day_of(value: Any) -> str | None:
    """ISO 문자열·datetime을 KST 날짜(YYYY-MM-DD)로. 해석 못 하면 None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=KST)
        return dt.astimezone(KST).date().isoformat()
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).date().isoformat()


def _date_range(days: int, today: date) -> list[str]:
    return [(today - timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1)]


def daily_metrics(
    *,
    payments: list[dict[str, Any]],
    shares: list[dict[str, Any]],
    funnel_events: list[dict[str, Any]],
    experiment_docs: list[dict[str, Any]],
    support_docs: list[dict[str, Any]],
    partner_days: list[dict[str, Any]],
    days: int = 14,
    today: date | None = None,
) -> dict[str, Any]:
    """최근 N일(오늘 포함) KST 날짜별 운영 지표를 센다."""
    days = max(1, min(int(days), 90))
    today = today or now_kst().date()
    dates = _date_range(days, today)
    buckets: dict[str, dict[str, int]] = {d: _empty_bucket() for d in dates}

    def add(day: str | None, key: str, amount: int = 1) -> None:
        if day is not None and day in buckets:
            buckets[day][key] += int(amount)

    for payment in payments:
        add(_day_of(payment.get("created_at")), "payments_created")
        if payment.get("paid_at"):
            add(_day_of(payment.get("paid_at")), "payments_paid_count")
            add(
                _day_of(payment.get("paid_at")),
                "payments_paid_krw",
                int(payment.get("amount_krw") or 0),
            )
        for refund in payment.get("refunds") or []:
            add(_day_of(refund.get("at")), "refunds_count")
            add(_day_of(refund.get("at")), "refunds_krw", int(refund.get("amount_krw") or 0))

    for share in shares:
        add(_day_of(share.get("created_at")), "share_links_created")

    for event in funnel_events:
        stage = str(event.get("stage") or "")
        if stage in FUNNEL_STAGES:
            add(_day_of(event.get("at")), f"funnel_{stage}")

    for doc in experiment_docs:
        if doc.get("kind") != "assignment":
            continue
        add(_day_of(doc.get("assigned_at")), "experiment_assigned")
        for exposure in doc.get("exposures_list") or []:
            add(_day_of(exposure.get("at")), "experiment_exposed")
        if doc.get("converted"):
            add(_day_of(doc.get("converted_at")), "experiment_converted")

    for doc in support_docs:
        add(_day_of(doc.get("created_at")), "support_opened")
        if doc.get("status") not in OPEN_STATUSES and not doc.get("anonymized"):
            add(_day_of(doc.get("updated_at")), "support_closed")

    for row in partner_days:
        day = str(row.get("day") or "")
        add(day, "partner_clicks", int(row.get("clicks") or 0))
        add(day, "partner_bookings", int(row.get("bookings") or 0))

    rows = [{"date": d, **buckets[d]} for d in dates]
    totals = {key: sum(row[key] for row in rows) for key in METRIC_ORDER}
    return {
        "days": days,
        "from": dates[0],
        "to": dates[-1],
        "timezone": "Asia/Seoul",
        "metrics": [{"key": k, "label": METRIC_LABEL[k]} for k in METRIC_ORDER],
        "daily": rows,
        "totals": totals,
        "note": (
            "저장된 결제·공유 유입·실험·문의·제휴 기록을 KST 날짜로 묶어 센 값이에요. "
            "추정·가짜 값은 넣지 않아요"
        ),
    }


def _rate(a: int, b: int) -> float | None:
    return round(a / b, 4) if b else None


def share_funnel_overview(
    *,
    shares: list[dict[str, Any]],
    funnel_events: list[dict[str, Any]],
    today: date | None = None,
) -> dict[str, Any]:
    """B09 관리자 집계 — 모든 공유 링크·점검의 유입 퍼널(click → free → paid)."""
    today_iso = (today or now_kst().date()).isoformat()

    def bucket(events: list[dict[str, Any]]) -> dict[str, int]:
        return {s: sum(1 for e in events if e.get("stage") == s) for s in FUNNEL_STAGES}

    totals = bucket(funnel_events)
    by_token: dict[str, list[dict[str, Any]]] = {}
    by_check: dict[str, list[dict[str, Any]]] = {}
    for event in funnel_events:
        by_token.setdefault(str(event.get("token") or ""), []).append(event)
        by_check.setdefault(str(event.get("check_id") or ""), []).append(event)

    share_rows: list[dict[str, Any]] = []
    for share in shares:
        token = str(share.get("token") or "")
        counts = bucket(by_token.get(token, []))
        expired = bool(share.get("expires_at") and str(share.get("expires_at"))[:10] < today_iso)
        share_rows.append(
            {
                "token": token,
                "token_suffix": token[-6:] if token else "",
                "check_id": share.get("check_id"),
                "created_at": share.get("created_at"),
                "expires_at": share.get("expires_at"),
                "revoked": bool(share.get("revoked_at")),
                "revoked_at": share.get("revoked_at"),
                "expired": expired,
                "active": not share.get("revoked_at") and not expired,
                "views": int(share.get("views") or 0),
                "counts": counts,
                "conversion": {
                    "click_to_free": _rate(counts["free"], counts["click"]),
                    "free_to_paid": _rate(counts["paid"], counts["free"]),
                    "click_to_paid": _rate(counts["paid"], counts["click"]),
                },
            }
        )
    share_rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)

    check_rows = []
    for check_id, events in by_check.items():
        counts = bucket(events)
        check_rows.append(
            {
                "check_id": check_id or None,
                "share_count": sum(1 for s in shares if str(s.get("check_id") or "") == check_id),
                "counts": counts,
                "conversion": {
                    "click_to_free": _rate(counts["free"], counts["click"]),
                    "free_to_paid": _rate(counts["paid"], counts["free"]),
                    "click_to_paid": _rate(counts["paid"], counts["click"]),
                },
            }
        )
    check_rows.sort(
        key=lambda r: (r["counts"]["click"], r["counts"]["paid"], str(r["check_id"])),
        reverse=True,
    )

    return {
        "share_count": len(shares),
        "active_share_count": sum(1 for r in share_rows if r["active"]),
        "event_count": len(funnel_events),
        "stages": [{"stage": s, "count": totals[s]} for s in FUNNEL_STAGES],
        "counts": totals,
        "conversion": {
            "click_to_free": _rate(totals["free"], totals["click"]),
            "free_to_paid": _rate(totals["paid"], totals["free"]),
            "click_to_paid": _rate(totals["paid"], totals["click"]),
        },
        "shares": share_rows[:50],
        "checks": check_rows[:50],
        "note": (
            "같은 토큰·단계·방문자의 중복 이벤트는 1건으로 합쳐요. "
            "토큰은 관리자 화면에서만 보고, 링크를 밖에 공유하지 않아요"
        ),
    }


def experiments_overview(experiment_docs: list[dict[str, Any]]) -> dict[str, Any]:
    """B10 관리자 집계 — 실험별 군(A/B) 배정·노출·전환과 전환율."""
    names = sorted(
        {
            str(d.get("experiment"))
            for d in experiment_docs
            if d.get("kind") == "assignment" and d.get("experiment")
        }
    )
    experiments = []
    for name in names:
        docs = [
            d
            for d in experiment_docs
            if d.get("kind") == "assignment" and d.get("experiment") == name
        ]
        groups = []
        for variant in EXPERIMENT_VARIANTS:
            group = [d for d in docs if d.get("variant") == variant]
            assigned = len(group)
            exposed = sum(1 for d in group if int(d.get("exposures") or 0) > 0)
            converted = sum(1 for d in group if d.get("converted"))
            groups.append(
                {
                    "variant": variant,
                    "assigned": assigned,
                    "exposed": exposed,
                    "converted": converted,
                    "conversion_rate": _rate(converted, assigned),
                    "exposed_conversion_rate": _rate(converted, exposed),
                }
            )
        experiments.append(
            {
                "experiment": name,
                "groups": groups,
                "total_assigned": sum(g["assigned"] for g in groups),
                "total_exposed": sum(g["exposed"] for g in groups),
                "total_converted": sum(g["converted"] for g in groups),
            }
        )
    return {
        "experiment_count": len(experiments),
        "experiments": experiments,
        "note": "배정은 sha256(실험+대상) 결정형 고정 배정이라 재요청에도 군이 바뀌지 않아요",
    }


__all__ = [
    "METRIC_LABEL",
    "METRIC_ORDER",
    "daily_metrics",
    "experiments_overview",
    "share_funnel_overview",
]
