"""P0-04 여러 이용권 통합 최적화 (#101 호환 어댑터).

판단(이용 속도·만료 위험·대안 가능성·환불 단순 환산액)은 v15.portfolio.analyze(단일 규칙)가
계산한다. 이 모듈은 그 결과를 #101 화면 계약으로 변환하고 #101 고유의 표현
(N05 우선순위 순위·만료일 충돌·ICS 초안·Calendar 실제/대역 구분)만 덧붙인다.

- 새 판단 엔진을 만들지 않는다: v15.portfolio.analyze + tasks.insights.cross_priorities
- Calendar는 실제 Google Calendar 연결과 시험용 대역(stub)·미연결을 구분한다. 일정 쓰기는 하지 않고
  필요하면 `.ics` 초안만 만든다(written_to_calendar=false).
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta
from typing import Any

from app.approval.store import KST
from app.approval.store import now as kst_now
from app.p0b.goal_tools import build_ics
from app.schemas import Decision, DraftStatus, NoticeType
from app.v15 import portfolio as v15_portfolio

_ALT_LABEL = {"pause": "휴회·연기", "extension": "기간 연장", "refund": "환불"}
_ALT_NOTE = {
    "pause": "휴회·연기로 만료를 미룰 수 있는지 계약서 조항을 확인했어요",
    "extension": "연장 조건이 계약서에 있는지 확인했어요",
    "refund": "남은 이용권을 환불받을 수 있는지 계약서 조항을 확인했어요",
}


_SENT = (DraftStatus.APPROVED, DraftStatus.MOCK_SENT)


def _closed_passes(store, today: date) -> set[str]:
    """문을 닫아 쓸 수 없는 이용권. 정정된 판단은 뺀다.

    종료일 전이면 아직 쓸 수 있다. 종료일을 모르면 단정하지 않고, 요청서를 승인한 뒤부터 뺀다.
    """
    out: set[str] = set()
    for c in store.list_cases():
        cls = c.classification
        if (
            cls is not None
            and cls.notice_type is NoticeType.CLOSURE
            and c.decision is Decision.ACTION
            and store.successor_case(c.case_id) is None
            and (
                cls.effective_on <= today
                if cls.effective_on is not None
                else any(d.status in _SENT for d in store.drafts_of(c))
            )
        ):
            out.add(c.pass_id)
    return out


def _unusable_reason(closed: bool, remaining: int | None, days_left: int | None) -> str | None:
    """지금 가서 쓸 수 없는 이유. 횟수나 만료일을 모르면 못 쓴다고 단정하지 않는다."""
    if closed:
        return "closed"
    if remaining is not None and remaining <= 0:
        return "all_used"
    if days_left is not None and days_left < 0:
        return "expired"
    return None


def _d_label(days_left: int) -> str:
    if days_left == 0:
        return "D-0"
    if days_left > 0:
        return f"D-{days_left}"
    return f"{abs(days_left)}일 지남"


def _alternatives(item: dict[str, Any]) -> list[dict[str, Any]]:
    """v15 대안 판단(조항 근거·환불 단순 환산)을 #101 응답 모양으로 변환한다."""
    rows: list[dict[str, Any]] = []
    for alt in item.get("alternatives") or []:
        topic = alt.get("option")
        if topic not in ("pause", "extension", "refund"):
            continue
        label = _ALT_LABEL[topic]
        has = bool(alt.get("contract_clause_found"))
        row: dict[str, Any] = {
            "kind": topic,
            "label": label,
            "contract_clause_found": has,
            "suggested": has,
            "note": _ALT_NOTE[topic]
            if has
            else f"계약서에서 {label} 조항을 찾지 못했어요 — 사업자에게 확인이 필요해요",
        }
        if topic == "refund" and has:
            row["estimated_value"] = alt.get("estimated_amount")
            row["estimate_note"] = (
                "단순 환산 금액이에요 — 실제 환불액은 사업자·분쟁 기준에 따라 달라요"
            )
        rows.append(row)
    return rows


def _calendar_conflicts(
    events: list[dict[str, Any]] | None, p, source: str
) -> list[dict[str, Any]]:
    """실제 Google Calendar 일정이 있을 때만 만료일·마감일 당일 일정을 대조한다."""
    if source != "google_calendar" or not events or p.contract.expires_on is None:
        return []
    day = p.contract.expires_on.isoformat()
    out: list[dict[str, Any]] = []
    for ev in events:
        start = str(ev.get("start") or "")[:10]
        if start == day:
            out.append(
                {
                    "type": "expiry_day_event",
                    "pass_id": p.pass_id,
                    "date": day,
                    "event_id": ev.get("event_id"),
                    "title": ev.get("title"),
                    "message": f"만료일({day})에 캘린더 일정이 있어요"
                    " — 그날 이용권을 쓰기 어려울 수 있어요",
                }
            )
    return out


def _pass_conflicts(
    item: dict[str, Any], p, calendar_events, calendar_source
) -> list[dict[str, Any]]:
    """#101 충돌 목록 — v15 위험·이용 속도 판단(usage_pace)을 그대로 쓴다."""
    pace = item.get("usage_pace") or {}
    remaining = item.get("remaining_sessions")
    days_left = item.get("days_left")
    out: list[dict[str, Any]] = []
    if remaining and remaining > 0:
        if pace.get("status") == "likely_unused":
            out.append(
                {
                    "type": "pace_shortfall",
                    "pass_id": p.pass_id,
                    "message": (
                        f"이 속도면 만료까지 {pace.get('projected_unused_sessions')}회가 남아 "
                        "소진하지 못할 수 있어요 "
                        f"(약 {pace.get('projected_unused_value') or 0:,}원어치)"
                    ),
                    "projected_unused_sessions": pace.get("projected_unused_sessions"),
                    "projected_unused_value": pace.get("projected_unused_value"),
                }
            )
        if pace.get("status") == "expired" or (days_left is not None and days_left < 0):
            out.append(
                {
                    "type": "expired_with_remaining",
                    "pass_id": p.pass_id,
                    "message": f"유효기간이 지났는데 남은 횟수가 {remaining}회 있어요",
                }
            )
    out.extend(_calendar_conflicts(calendar_events, p, calendar_source))
    return out


def optimize(
    store,
    *,
    as_of: date | None = None,
    now_dt: datetime | None = None,
    calendar_source: str = "not_connected",
    calendar_events: list[dict[str, Any]] | None = None,
    calendar_note: str | None = None,
) -> dict[str, Any]:
    """여러 이용권을 한 화면에서 비교한다. 저장·외부 쓰기 없음(읽기 전용)."""
    from app.tasks import lifecycle as lc
    from app.tasks.insights import cross_priorities

    moment = now_dt or kst_now()
    today = as_of or moment.astimezone(KST).date()

    # 판단은 v15.portfolio.analyze 단일 규칙이 한다 (저장 없음 · #101은 전체 이용권을 본다)
    canonical = v15_portfolio.analyze(
        store,
        as_of=today,
        calendar_events=calendar_events,
        availability=None,
        save=False,
        include_settled=True,
    )
    canonical_items = canonical.get("items") or []

    priorities = cross_priorities(store, today)
    goal_pass = {g["goal_id"]: g.get("pass_id") for g in lc.list_goals(store)}
    case_pass = {c.case_id: c.pass_id for c in store.list_cases()}
    pass_rank: dict[str, dict[str, Any]] = {}
    for item in priorities:
        pid = (
            goal_pass.get(item["id"])
            if item["kind"] == "pass_goal"
            else case_pass.get(item["id"])
            if item["kind"] == "case"
            else None
        )
        if pid and pid not in pass_rank:
            pass_rank[pid] = {
                "rank": item["rank"],
                "kind": item["kind"],
                "why": item.get("why", []),
            }

    closed = _closed_passes(store, today)
    rows: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for ci in canonical_items:
        p = store.get_pass(ci["pass_id"])
        if p is None:
            continue
        pace = ci.get("usage_pace") or {}
        remaining = ci.get("remaining_sessions")
        days_left = ci.get("days_left")
        pr = pass_rank.get(p.pass_id)
        pass_conflicts = _pass_conflicts(ci, p, calendar_events, calendar_source)

        why: list[str] = []
        if pr:
            why.extend(pr.get("why") or [])
        if days_left is not None:
            why.append(f"만료 {_d_label(days_left)}")
        if remaining is not None:
            why.append(f"남은 {remaining}회")
        if pace.get("message") and pace.get("status") in ("likely_unused", "likely_exhaust"):
            why.append(pace["message"])
        rows.append(
            {
                "pass_id": p.pass_id,
                "business": ci.get("business")
                or {"name": p.business.name, "branch": p.business.branch},
                "product_name": ci.get("product_name"),
                "price": ci.get("price"),
                "total_sessions": ci.get("total_sessions"),
                "used_sessions": ci.get("used_sessions"),
                "remaining_sessions": remaining,
                "expires_on": ci.get("expires_on"),
                "days_left": days_left,
                "unused_value": ci.get("unused_value"),
                "remaining_installment_principal": ci.get("remaining_installment_principal"),
                "next_billing_on": ci.get("next_billing_on"),
                "usage_pace": pace,
                "confirmed_goal": _confirmed_goal(store, p.pass_id),
                "priority": pr,
                "why": why,
                "conflicts": pass_conflicts,
                "alternatives": _alternatives(ci),
                "expiry_urgency": _urgency(days_left, remaining),
                "unusable_reason": _unusable_reason(p.pass_id in closed, remaining, days_left),
            }
        )
        conflicts.extend(pass_conflicts)

    # 만료일이 7일 안에 몰린 이용권끼리 충돌 표시
    dated = [
        r
        for r in rows
        if r["expires_on"]
        and (r["remaining_sessions"] or 0) > 0
        and r["unusable_reason"] != "closed"
    ]
    for i, a in enumerate(dated):
        for b in dated[i + 1 :]:
            gap = abs(
                (date.fromisoformat(a["expires_on"]) - date.fromisoformat(b["expires_on"])).days
            )
            if gap <= 7:
                item = {
                    "type": "expiry_collision",
                    "pass_ids": [a["pass_id"], b["pass_id"]],
                    "dates": [a["expires_on"], b["expires_on"]],
                    "message": (
                        f"두 이용권 만료일이 {gap}일 차이로 겹쳐요"
                        " — 같은 주에 몰아서 소진하기 어려울 수 있어요"
                    ),
                }
                conflicts.append(item)
                a["conflicts"].append(item)
                b["conflicts"].append(item)

    def key(r):
        pr = r.get("priority")
        rank = pr["rank"] if pr else 10_000
        exp = r["expires_on"] or "9999-12-31"
        # 쓸 수 없는 이용권(폐업·다 씀·만료)은 환불 순위가 높아도 뒤로 보낸다
        return (
            r["unusable_reason"] is not None,
            rank,
            exp,
            -(r["unused_value"] or 0),
            r["pass_id"],
        )

    rows.sort(key=key)
    for i, r in enumerate(rows, 1):
        r["recommended_order"] = i
        if i == 1 and r["remaining_sessions"] and r["unusable_reason"] is None:
            r["first_to_watch"] = True
        else:
            r["first_to_watch"] = False

    ics = _ics_drafts([r for r in rows if r["unusable_reason"] != "closed"], moment)
    return {
        "as_of": today.isoformat(),
        "pass_count": len(rows),
        "priority_engine": "tasks.insights.cross_priorities",
        "reused_priorities": priorities[:10],
        "passes": rows,
        "conflicts": conflicts,
        "calendar": {
            "source": calendar_source,
            "real_google_calendar": calendar_source == "google_calendar",
            "stub_is_not_real": calendar_source == "stub_not_real",
            "events_checked": len(calendar_events or [])
            if calendar_source == "google_calendar"
            else 0,
            "note": calendar_note
            or (
                "Google Calendar 실제 연결로 일정 충돌을 확인했어요"
                if calendar_source == "google_calendar"
                else "Google Calendar가 연결되지 않아 일정 충돌은 확인하지 못했어요"
                " — ICS 초안을 직접 저장해 확인해 주세요"
                if calendar_source == "not_connected"
                else "시험용 대역 일정은 실제 일정이 아니어서 충돌 판단에 쓰지 않았어요"
            ),
        },
        "ics_drafts": ics,
        "calendar_write": False,
        "note": (
            "우선순위는 기존 N05 우선순위 엔진 결과를 그대로 쓰고,"
            " 이용 속도·위험·대안 판단은 v15.portfolio 단일 규칙을 써요. "
            "ICS는 초안이며 캘린더에 자동으로 넣지 않아요."
        ),
    }


def _confirmed_goal(store, pass_id: str) -> dict[str, Any] | None:
    from app.personal import service as personal

    pref = personal.get_pass_preference(store, pass_id)
    if pref.get("confirmed_at") and pref.get("goal"):
        return {"goal": pref["goal"], "confirmed_at": pref["confirmed_at"]}
    return None


def _urgency(days_left: int | None, remaining: int | None) -> str:
    if days_left is None:
        return "unknown"
    if days_left < 0:
        return "expired"
    if remaining == 0:
        return "all_used"
    if days_left <= 7:
        return "urgent"
    if days_left <= 30:
        return "soon"
    return "later"


def _ics_drafts(rows: list[dict[str, Any]], moment: datetime) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in rows:
        candidates: list[tuple[str, date, str]] = []
        if r["expires_on"] and (r["remaining_sessions"] or 0) > 0:
            candidates.append(("pass_expiry", date.fromisoformat(r["expires_on"]), "이용권 만료일"))
        for c in r["conflicts"]:
            if c.get("type") in ("pace_shortfall",) and r["expires_on"]:
                due = date.fromisoformat(r["expires_on"]) - timedelta(days=7)
                if due >= moment.astimezone(KST).date():
                    candidates.append(
                        ("pace_check", due, "남은 이용권 소진 계획 점검 (만료 7일 전)")
                    )
                break
        for kind, day, label in candidates:
            where = " ".join(x for x in (r["business"]["name"], r["business"]["branch"]) if x)
            title = f"[떼돈] {where} {label}"
            desc = (
                f"{where} {r['product_name']} · {label} ({day.isoformat()})\n"
                "이 파일은 초안이에요 — 캘린더에 자동으로 넣지 않았어요. 직접 저장해 주세요."
            )
            uid = f"portfolio-{r['pass_id']}-{kind}-{day.isoformat()}@ttedon.local"
            ics = build_ics(uid=uid, day=day, title=title, description=desc, now_dt=moment)
            out.append(
                {
                    "pass_id": r["pass_id"],
                    "kind": kind,
                    "label": label,
                    "date": day.isoformat(),
                    "title": title,
                    "uid": uid,
                    "draft_only": True,
                    "written_to_calendar": False,
                    "ics": ics,
                    "ics_sha256": hashlib.sha256(ics.encode("utf-8")).hexdigest(),
                }
            )
    return out
