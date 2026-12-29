"""비회원 안심 점검·공유 확장 — B09 퍼널 · B10 A/B · B11 비회원 제한 · B12 목표 초안 · 질문 5개.

모든 계산은 결정형(무작위·외부 호출 없음)이고, 저장은 ``CheckRegistry``의 확장 컬렉션
(``funnel_event`` · ``experiment_doc`` · ``check_goal_draft``)에만 한다. 공유 철회는 기존 공유
레코드에 ``revoked_at``을 남기므로 재시작 뒤에도 유지된다.

- B09 공유 유입 퍼널: 클릭 → 무료 미리보기 → 유료 잠금해제. 이벤트 ID를
  ``token|stage|visitor`` 해시로 고정해 같은 유입의 중복 집계가 0이 된다.
- B10 A/B: 실험 이름+대상(subject) 해시로 군을 고정 배정(재요청에도 같은 군)하고
  노출·전환을 기록해 군별 전환율을 낸다.
- B12 점검 결과 → 맡길 일(목표) 초안·요청서 초안. 점검 항목을 그대로 근거로 쓴다.
- 유료 리포트 질문 5개: 점검 항목에서 결정형으로 만든다.
  항목이 5개 미만이면 표준 점검 질문으로 채운다.
"""

from __future__ import annotations

import copy
import hashlib
from datetime import datetime
from typing import Any

from app.v15.common import now_kst

from .store import (
    COLLECTION_EXPERIMENT,
    COLLECTION_FUNNEL,
    COLLECTION_GOAL_DRAFT,
)

FUNNEL_STAGES = ("click", "free", "paid")
PAID_SOURCE = "unlock"  # paid는 서버가 결제·잠금 해제를 확인하고 남긴 것만 센다
STAGE_LABEL = {"click": "공유 링크 유입", "free": "무료 미리보기 확인", "paid": "유료 잠금해제"}
EXPERIMENT_VARIANTS = ("A", "B")
LOCKED_NOTE = "잠금 해제 후 확인할 수 있어요"

# 항목이 5개보다 적을 때 채우는 표준 점검 질문 (점검 항목과 겹치지 않는 것만 쓴다)
_STANDARD_QUESTIONS = (
    {
        "id": "q_refund",
        "question": "해지할 때 환불 기준(위약금·공제)이 계약서에 숫자로 적혀 있나요?",
        "why": "숫자가 없으면 돌려받을 금액을 나중에 협의해야 해요",
    },
    {
        "id": "q_notice",
        "question": "휴업·폐업·양도 사실을 미리 알려 주는 조항이 있나요?",
        "why": "미리 알려야 하는 기간을 알면 대응할 시간을 확보할 수 있어요",
    },
    {
        "id": "q_evidence",
        "question": "결제 증빙(카드 전표·계좌이체 내역)과 계약서 사본을 받아 두었나요?",
        "why": "분쟁 때 결제 사실과 약속 내용을 증명하는 자료예요",
    },
    {
        "id": "q_pause",
        "question": "휴회·연기·양도가 가능한지와 수수료를 서면으로 확인했나요?",
        "why": "구두 약속은 나중에 확인이 안 돼요",
    },
    {
        "id": "q_expiry",
        "question": "유효기간이 지나면 남은 횟수가 어떻게 되는지 적혀 있나요?",
        "why": "기간이 지나면 남은 횟수가 소멸될 수 있어요",
    },
)


# 점검 항목마다 업체에 그대로 물어볼 질문.
# 조항이 있든 없든 말이 되고, 잠긴 항목의 결론은 드러내지 않는 문장만 쓴다.
_ITEM_QUESTIONS = {
    "penalty": "중간에 해지하면 위약금과 공제액이 얼마이고, 어떻게 계산하나요?",
    "transfer": "다른 사람에게 양도할 수 있나요? 동의 절차와 수수료도 알려 주세요.",
    "pause": "휴회는 몇 번, 얼마나 할 수 있고 그만큼 만료일이 늘어나나요?",
    "expiry": "이용 기간은 언제 끝나고, 그때까지 못 쓴 횟수는 어떻게 되나요?",
    "auto_renewal": "기간이 끝나면 자동으로 다시 결제되나요? 막으려면 언제까지 알려야 하나요?",
}


def _h(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 유료 리포트 질문 5개


def report_questions(record: dict[str, Any], *, paid: bool) -> list[dict[str, Any]]:
    """점검 결과에서 결정형 질문 5개. 항목 순서를 따르고, 모자라면 표준 질문으로 채운다.

    미결제·환불이면 첫 항목만 이유(점검 요약)를 싣고, 잠긴 항목은 질문과 라벨만 준다.
    """
    items = record.get("items") or []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, it in enumerate(items):
        if len(out) >= 5:
            break
        label = str(it.get("label") or "").strip()
        if not label or label in seen:
            continue
        seen.add(label)
        out.append(
            {
                "id": f"q_{it.get('id') or len(out) + 1}",
                "question": _ITEM_QUESTIONS.get(
                    str(it.get("id") or ""),
                    f"'{label}' 조건을 계약서에 어떻게 적어 주시나요?",
                ),
                "why": (
                    str(it.get("summary") or it.get("headline") or "점검에서 확인한 항목이에요")
                    if paid or i == 0
                    else LOCKED_NOTE
                ),
                "related_item_id": it.get("id"),
                "source": "check_item",
            }
        )
    for std in _STANDARD_QUESTIONS:
        if len(out) >= 5:
            break
        if std["question"] in seen:
            continue
        seen.add(std["question"])
        out.append({**std, "related_item_id": None, "source": "standard"})
    return out[:5]


# ---------------------------------------------------------------- 공유 철회


def revoke_share(
    registry,
    check_id: str,
    *,
    token: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """점검의 공유 링크를 철회한다(revoked_at 기록). 두 번 불러도 같은 결과(멱등)."""
    moment = (now or now_kst()).isoformat()
    revoked: list[str] = []
    already: list[str] = []
    for share in registry.list_shares():
        if str(share.get("check_id") or "") != check_id:
            continue
        if token is not None and share.get("token") != token:
            continue
        if share.get("revoked_at"):
            already.append(str(share.get("token")))
            continue
        share["revoked_at"] = moment
        share["revoked_reason"] = "owner_revoked"
        registry.save_share(share)
        revoked.append(str(share.get("token")))
    return {
        "check_id": check_id,
        "revoked": True,
        "revoked_count": len(revoked),
        "already_revoked_count": len(already),
        "revoked_at": moment if revoked else None,
    }


def revoke_share_by_token(
    registry, token: str, *, now: datetime | None = None
) -> dict[str, Any] | None:
    """공유 토큰 하나를 철회한다(링크를 가진 사람이 링크를 거둘 때). 없으면 None."""
    share = registry.get_share(token)
    if share is None:
        return None
    if share.get("revoked_at"):
        return {
            "token": token,
            "revoked": True,
            "already_revoked": True,
            "revoked_at": share["revoked_at"],
        }
    moment = (now or now_kst()).isoformat()
    share["revoked_at"] = moment
    share["revoked_reason"] = "token_revoked"
    registry.save_share(share)
    return {"token": token, "revoked": True, "already_revoked": False, "revoked_at": moment}


# ---------------------------------------------------------------- B09 퍼널


def record_funnel_event(
    registry,
    token: str,
    stage: str,
    *,
    visitor_id: str | None = None,
    check_id: str | None = None,
    now: datetime | None = None,
    source: str = "visitor",
) -> dict[str, Any]:
    """공유 유입 퍼널 이벤트 1건. 같은 (토큰·단계·방문자)는 1건으로 합친다(중복 0)."""
    if stage not in FUNNEL_STAGES:
        raise ValueError(f"stage는 {FUNNEL_STAGES} 중 하나여야 해요: {stage!r}")
    share = registry.get_share(token)
    if share is None:
        raise LookupError("share_not_found")
    visitor = (visitor_id or "").strip()[:120] or "anonymous"
    event_id = "fun-" + _h(token, stage, visitor)[:24]
    existing = registry.get_kv(COLLECTION_FUNNEL, event_id)
    # 예전에 '유료 공유본을 봤다'는 뜻으로 남은 paid는 실제 결제가 오면 덮어쓴다
    if existing is not None and (counts_in_funnel(existing) or source != PAID_SOURCE):
        return {**existing, "created": False, "duplicate": True}
    event = {
        "event_id": event_id,
        "token": token,
        "check_id": check_id or share.get("check_id"),
        "stage": stage,
        "stage_label": STAGE_LABEL[stage],
        "visitor_id": visitor,
        "source": source,
        "at": (now or now_kst()).isoformat(),
    }
    registry.put_kv(COLLECTION_FUNNEL, event_id, event)
    return {**event, "created": True, "duplicate": False}


def counts_in_funnel(event: dict[str, Any]) -> bool:
    """집계에 넣을 이벤트인가. paid는 결제로 잠금을 푼 것을 서버가 확인한 기록만 센다."""
    return event.get("stage") != "paid" or event.get("source") == PAID_SOURCE


def record_paid_conversion(
    registry,
    token: str,
    *,
    visitor_id: str | None,
    unlocked_check_id: str,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """공유 링크로 들어온 방문자가 자기 점검을 결제로 열었을 때 paid 1건을 남긴다.

    링크를 연 기록(click)이 있는 방문자만 센다. 공유한 사람이 그 점검을 결제한 것은 유입이 아니다.
    """
    share = registry.get_share(token)
    visitor = (visitor_id or "").strip()[:120]
    if share is None or not visitor or str(share.get("check_id") or "") == unlocked_check_id:
        return None
    if registry.get_kv(COLLECTION_FUNNEL, "fun-" + _h(token, "click", visitor)[:24]) is None:
        return None
    return record_funnel_event(
        registry, token, "paid", visitor_id=visitor, now=now, source=PAID_SOURCE
    )


def funnel_summary(registry, check_id: str) -> dict[str, Any]:
    """점검 1건의 퍼널: 링크 유입(click) → 무료(free) → 유료(paid) 건수와 전환율."""
    events = [
        e
        for e in registry.list_kv(COLLECTION_FUNNEL)
        if str(e.get("check_id") or "") == check_id and counts_in_funnel(e)
    ]
    counts = {s: sum(1 for e in events if e.get("stage") == s) for s in FUNNEL_STAGES}

    def rate(a: int, b: int) -> float | None:
        return round(a / b, 4) if b else None

    return {
        "check_id": check_id,
        "stages": [
            {"stage": s, "label": STAGE_LABEL[s], "count": counts[s]} for s in FUNNEL_STAGES
        ],
        "counts": counts,
        "unique_visitors": counts,
        "conversion": {
            "click_to_free": rate(counts["free"], counts["click"]),
            "free_to_paid": rate(counts["paid"], counts["free"]),
            "click_to_paid": rate(counts["paid"], counts["click"]),
        },
        "event_count": len(events),
        "events": sorted(events, key=lambda e: (str(e.get("at") or ""), e["event_id"])),
        "note": "같은 토큰·단계·방문자의 중복 이벤트는 1건으로 합쳐요",
    }


# ---------------------------------------------------------------- B10 A/B 실험


def _key(experiment: str, subject_id: str) -> str:
    return "exp-" + _h(experiment, subject_id)[:24]


def assign_variant(experiment: str, subject_id: str) -> str:
    """실험 이름+대상 해시로 A/B 고정 배정. 외부 난수 없이 결정적이다."""
    digest = _h("variant", experiment, subject_id)
    return EXPERIMENT_VARIANTS[int(digest[:8], 16) % len(EXPERIMENT_VARIANTS)]


def get_or_assign(
    registry, experiment: str, subject_id: str, *, now: datetime | None = None
) -> dict[str, Any]:
    """고정 배정: 이미 배정된 대상은 몇 번 물어도 같은 군."""
    key = _key(experiment, subject_id)
    doc = registry.get_kv(COLLECTION_EXPERIMENT, key)
    if doc is None:
        doc = {
            "kind": "assignment",
            "experiment": experiment,
            "subject_id": subject_id,
            "variant": assign_variant(experiment, subject_id),
            "assigned_at": (now or now_kst()).isoformat(),
            "exposures": 0,
            "converted": False,
            "converted_at": None,
        }
        registry.put_kv(COLLECTION_EXPERIMENT, key, doc)
        return {**doc, "created": True, "sticky": True}
    return {
        "kind": "assignment",
        "experiment": doc["experiment"],
        "subject_id": doc["subject_id"],
        "variant": doc["variant"],
        "assigned_at": doc["assigned_at"],
        "exposures": int(doc.get("exposures") or 0),
        "converted": bool(doc.get("converted")),
        "converted_at": doc.get("converted_at"),
        "created": False,
        "sticky": True,
    }


def record_exposure(
    registry,
    experiment: str,
    subject_id: str,
    *,
    context: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """실험군 노출 기록. 같은 대상의 같은 노출은 한 번만 센다(노출 수=1)."""
    moment = (now or now_kst()).isoformat()
    assignment = get_or_assign(registry, experiment, subject_id, now=now)
    key = _key(experiment, subject_id)
    doc = registry.get_kv(COLLECTION_EXPERIMENT, key)
    assert doc is not None
    ctx = (context or "default")[:80]
    exposures = doc.get("exposures_list") or []
    if not any(e.get("context") == ctx for e in exposures):
        exposures.append({"context": ctx, "at": moment})
        doc["exposures_list"] = exposures
        doc["exposures"] = len(exposures)
        if not doc.get("first_exposed_at"):
            doc["first_exposed_at"] = moment
        registry.put_kv(COLLECTION_EXPERIMENT, key, doc)
        created = True
    else:
        created = False
    return {
        "experiment": experiment,
        "subject_id": subject_id,
        "variant": assignment["variant"],
        "exposure_count": int(doc.get("exposures") or 0),
        "created": created,
        "duplicate": not created,
        "first_exposed_at": doc.get("first_exposed_at"),
    }


def record_conversion(
    registry,
    experiment: str,
    subject_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """전환 기록(예: 유료 잠금해제). 대상당 1회만 센다."""
    moment = (now or now_kst()).isoformat()
    assignment = get_or_assign(registry, experiment, subject_id, now=now)
    key = _key(experiment, subject_id)
    doc = registry.get_kv(COLLECTION_EXPERIMENT, key)
    assert doc is not None
    created = False
    if not doc.get("converted"):
        doc["converted"] = True
        doc["converted_at"] = moment
        registry.put_kv(COLLECTION_EXPERIMENT, key, doc)
        created = True
    return {
        "experiment": experiment,
        "subject_id": subject_id,
        "variant": assignment["variant"],
        "converted": True,
        "created": created,
        "converted_at": doc.get("converted_at"),
    }


def experiment_metrics(registry, experiment: str) -> dict[str, Any]:
    """군별 배정·노출·전환 건수와 전환율."""
    docs = [
        d
        for d in registry.list_kv(COLLECTION_EXPERIMENT)
        if d.get("kind") == "assignment" and d.get("experiment") == experiment
    ]
    rows = []
    for variant in EXPERIMENT_VARIANTS:
        group = [d for d in docs if d.get("variant") == variant]
        assigned = len(group)
        exposed = sum(1 for d in group if int(d.get("exposures") or 0) > 0)
        converted = sum(1 for d in group if d.get("converted"))
        rows.append(
            {
                "variant": variant,
                "assigned": assigned,
                "exposed": exposed,
                "converted": converted,
                "conversion_rate": round(converted / assigned, 4) if assigned else None,
                "exposed_conversion_rate": round(converted / exposed, 4) if exposed else None,
            }
        )
    return {
        "experiment": experiment,
        "groups": rows,
        "total_assigned": sum(r["assigned"] for r in rows),
        "total_exposed": sum(r["exposed"] for r in rows),
        "total_converted": sum(r["converted"] for r in rows),
        "assignment": "sha256(실험+대상) 결정형 고정 배정 — 재요청에도 군이 바뀌지 않아요",
    }


# ---------------------------------------------------------------- B12 점검 → 목표·요청서 초안


def build_goal_draft(record: dict[str, Any]) -> dict[str, Any]:
    """점검 결과를 '맡길 일(목표)'과 요청서 초안으로 바꾼다. 결정형·원문 없음.

    모든 항목의 결론을 담은 저장용 전체본이다. 응답에는 ``goal_draft_view``를 거쳐 내보낸다.
    """
    check_id = record["check_id"]
    items = record.get("items") or []
    summary = record.get("summary") or {}
    risky = [it for it in items if it.get("level") in ("red", "amber")]
    headline = summary.get("headline") or "계약서 안심 점검 결과"
    steps = []
    for it in items:
        steps.append(
            {
                "step_id": f"step-{it.get('id')}",
                "title": f"{it.get('label')} 확인",
                "detail": it.get("headline") or it.get("label"),
                "level": it.get("level"),
                "status": it.get("status"),
                "verification": it.get("verification"),
            }
        )
    focus = risky[0].get("label") if risky else (items[0].get("label") if items else "계약 점검")
    lines = ["안녕하세요. 계약서 점검에서 확인된 내용을 바탕으로 문의드립니다."]
    if risky:
        lines.append("확인이 필요한 항목: " + ", ".join(str(it.get("label")) for it in risky[:3]))
    lines.append("계약서에 적힌 기준으로 환불·위약금·양도 조건을 서면으로 확인해 주세요.")
    lines.append(f"(떼돈 안심 점검 {check_id} 기준 · 개인정보는 마스킹된 요약만 사용)")
    draft_id = "gdr-" + _h(check_id, "goal_draft")[:16]
    return {
        "draft_id": draft_id,
        "check_id": check_id,
        "created_from": {
            "source": "check",
            "check_id": check_id,
            "summary_overall": summary.get("overall"),
            "caution_count": summary.get("caution_count"),
            "item_ids": [it.get("id") for it in items],
        },
        "goal": {
            "kind": "check_followup",
            "title": f"{headline} — {focus} 확인",
            "summary": f"점검 항목 {len(items)}개 중 확인 필요 {len(risky)}개",
            "steps": steps,
            "action_label": "이 일 맡기기",
            "candidate_endpoint": "/api/goals",
        },
        "request_draft": {
            "title": f"[{focus}] 계약 조건 확인 요청",
            "body": "\n".join(lines),
            "citations": [],
            "note": "초안이에요 — 발송은 승인 · 요청서 절차를 거쳐요",
        },
        "requires_confirmation": True,
        "note": "점검 요약만으로 만든 초안이며, 원문·개인정보는 담지 않아요",
    }


def goal_draft_view(draft: dict[str, Any], *, paid: bool) -> dict[str, Any]:
    """저장된 초안을 지금 권한에 맞춰 보여 준다. 저장본은 바꾸지 않는다.

    미결제·환불이면 ``public_view``와 같게 첫 항목만 설명을 주고, 나머지는 라벨(제목)만 남긴다.
    """
    view = copy.deepcopy(draft)
    for i, step in enumerate(view["goal"]["steps"]):
        locked = not paid and i > 0
        step["locked"] = locked
        if locked:
            step["detail"] = None
    return view


def save_goal_draft(registry, record: dict[str, Any], *, paid: bool) -> dict[str, Any]:
    """점검 1건당 초안 1개(멱등). 이미 있으면 같은 초안을 돌려준다.

    저장은 전체본으로 하고 응답만 ``paid``(지금 유효한 유료 권한)로 가린다. 그래서 결제 전에
    만든 초안도 결제 뒤에는 열리고, 환불되면 다시 잠긴다.
    """
    existing = registry.get_kv(COLLECTION_GOAL_DRAFT, record["check_id"])
    if existing is not None:
        return {**goal_draft_view(existing, paid=paid), "created": False, "duplicate": True}
    draft = build_goal_draft(record)
    registry.put_kv(COLLECTION_GOAL_DRAFT, record["check_id"], draft)
    return {**goal_draft_view(draft, paid=paid), "created": True, "duplicate": False}


__all__ = [
    "EXPERIMENT_VARIANTS",
    "FUNNEL_STAGES",
    "STAGE_LABEL",
    "assign_variant",
    "build_goal_draft",
    "experiment_metrics",
    "funnel_summary",
    "get_or_assign",
    "goal_draft_view",
    "record_conversion",
    "record_exposure",
    "record_funnel_event",
    "record_paid_conversion",
    "counts_in_funnel",
    "report_questions",
    "revoke_share",
    "revoke_share_by_token",
    "save_goal_draft",
]
