"""#20 Personal 판단을 공지 그래프에 판단 보조로 연결한다 (나경 QA 12/18 P0, 사용자 결정 12/18).

Wave 2 / 02b (12/21):
- Wave 1의 PersonalProfile·pass_pref 선호·확인된 기억(active_memories)을 구조화된 사실로
  판단 노드에 전달한다 (`load_context` → `build_input` → `PersonalNoticeInput` → 그래프 state)
- 모델 키가 없으면(또는 모델이 없으면) 결정형 정책(`personal_policy.py`/`personal_notice.py`)으로
  안전하게 폴백한다. 폴백은 공지 종류(서버 분류)로 후보를 만들어 같은 정책 함수를 통과시킨다
- 실행 실패(execution_failed) · 예산 초과(TimeoutError)는 기록만 하지 않고 HOLD로 승격한다.
  실패한 판단 위에서 ACTION 요청서가 나가지 않게 하기 위함이다. 판단 이유는 note로 기록한다
- 결정형 폴백과 모델 판단 모두 같은 `to_verdict`를 통과한다. Personal이 SILENT·HOLD로 낮추면
  따르고, ACTION을 새로 만들지는 않는다 (우리 그래프가 ACTION을 만들고 Personal은 검증·하향만)
- LangSmith 트레이스 메타데이터는 personal_entry가 붙인다 (키가 있을 때만 model 정보 추가)
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from app.agents.personal_entry import PersonalNoticeInput, decide_notice
from app.agents.personal_reason import ReasonContractPending, resolve_case_reason
from app.rag.search import today_kst
from app.schemas import Decision, NoticeType, Pass, ReasonCode

log = logging.getLogger(__name__)

# Personal이 이 이유로 낮추면 따르지 않고 기록만 (근거 검증은 우리 그래프가 맡는다)
ADVISORY_ONLY = frozenset({"citation_not_verified"})
FAILURE_MESSAGE = "판단을 끝까지 확인하지 못했어요. 다시 시도해 주세요"

# 서버 공지 분류 → 결정형 후보 분류 (모델 없이 폴백할 때)
_FALLBACK_CATEGORY = {
    "closure": "closure",
    "suspension": "temporary_closure",
    "transfer": "succession",
    "other": "unrelated",
    "rumor": "uncertain",
    # 이용 기한 단축(그래프가 영향을 확인한 경우만): 이용 조건이 바뀌는 공지로 본다 (12/21 정책 2)
    "expiry": "temporary_closure",
}


@dataclass
class PersonalVerdict:
    """Personal 결과를 우리 판정으로 옮긴 것. follow=False면 기록만."""

    follow: bool
    decision: Decision | None = None
    reasons: tuple[ReasonCode, ...] = ()
    checklist: tuple[str, ...] = ()
    recommendation: str | None = None
    note: str = ""
    source: str = "model"  # model | deterministic_fallback | guard
    facts: dict[str, Any] = field(default_factory=dict)


def load_context(store, pass_id: str) -> dict[str, Any]:
    """Wave 1 PersonalProfile·pass_pref 선호·확인된 기억만 구조화된 사실로 만든다."""
    from app.personal import service as personal

    with store.lock:
        profile = personal.get_profile(store)
        pref = personal.get_pass_preference(store, pass_id)
        memories = personal.active_memories(store, pass_id)
    confirmed = pref.get("confirmed_at") is not None
    return {
        "profile": {
            "profile_version": int(profile.get("profile_version") or 0),
            "default_tone": profile.get("default_tone"),
            "quiet_hours": profile.get("quiet_hours"),
            "daily_notification_limit": profile.get("daily_notification_limit", 1),
        },
        "preference": {
            "version": int(pref.get("version") or 0),
            "confirmed": confirmed,
            "goal": pref.get("goal") if confirmed else None,
            "tone": pref.get("tone") if confirmed else None,
            "reminder_enabled": pref.get("reminder_enabled") if confirmed else None,
            "reminder_days": pref.get("reminder_days") if confirmed else None,
        },
        # active_memories는 이미 확인된 것만 돌려주지만 한 번 더 확인한다
        "memories": [
            {
                "memory_id": m.memory_id,
                "tier": m.tier.value,
                "scope": m.scope.value,
                "kind": m.kind,
                "content": m.content,
                "confirmed_at": m.confirmed_at.isoformat() if m.confirmed_at else None,
            }
            for m in memories
            if m.confirmed_at is not None
        ],
    }


def _context_summary(context: dict[str, Any] | None) -> str:
    ctx = context or {}
    profile = ctx.get("profile") or {}
    pref = ctx.get("preference") or {}
    memories = ctx.get("memories") or []
    return (
        f"프로필 v{profile.get('profile_version', 0)}, 선호 v{pref.get('version', 0)}"
        f"({'확인' if pref.get('confirmed') else '미확인'}), 확인된 기억 {len(memories)}개"
    )


def build_input(
    *,
    p: Pass,
    notice_body: str,
    notice_type: NoticeType,
    remaining_sessions: int,
    impact_confirmed: bool,
    correction: bool,
    previous_artifact: bool,
    context: dict[str, Any] | None = None,
    verified_source: bool = False,
) -> PersonalNoticeInput:
    """서버가 확인한 값만 넣는다. 원문(text)은 신뢰하지 않는 입력."""
    owner = f"owner:{p.pass_id}"
    ctx = context or {}
    pref = ctx.get("preference") or {}
    confirmed = pref.get("confirmed") is True and pref.get("goal")
    return PersonalNoticeInput(
        owner_id=owner,
        authorized_owner_id=owner,
        agreement_id=p.pass_id,
        agreement_type="pass",
        text=notice_body[:16000],
        as_of=today_kst().isoformat(),
        verified_related=True,  # 지점·관련 공지 확인을 통과한 뒤에만 부른다
        verified_impact=impact_confirmed,
        remaining_sessions=remaining_sessions,
        verified_source=verified_source,
        correction_verified=correction,  # 정정 대상 원 공지가 이 이용권에 있음 (#39 404 검사)
        previous_artifact=previous_artifact,
        evidence_gate="inform",  # 근거는 우리 검증이 맡는다. Personal은 판단만
        host_ordered_correction=correction,
        unresolved_legal_question=notice_type == NoticeType.CLOSURE,
        goal=pref.get("goal") if confirmed else None,
        goal_confirmed=bool(confirmed),
        profile=dict(ctx.get("profile")) if ctx.get("profile") is not None else None,
        preference=dict(pref) if pref else None,
        memories=[dict(m) for m in (ctx.get("memories") or [])],
    )


def _hold_failure(note: str, source: str = "guard") -> PersonalVerdict:
    """실행 실패·예산 초과는 HOLD로 승격한다 (절대 ACTION으로 두지 않는다)."""
    return PersonalVerdict(
        follow=True,
        decision=Decision.HOLD,
        reasons=(ReasonCode.EXECUTION_FAILED,),
        checklist=(FAILURE_MESSAGE,),
        note=f"{note} → HOLD 승격",
        source=source,
    )


def to_verdict(result: dict[str, Any]) -> PersonalVerdict:
    plan, failure = result.get("plan") or {}, result.get("failure")
    decision, reason = plan.get("decision"), plan.get("reason") or ""
    recommendation = plan.get("recommendation")
    recommendation = recommendation if isinstance(recommendation, str) else None
    facts = result.get("facts") or {}
    note = f"Personal: {decision} {reason}" + (f" (실패: {failure})" if failure else "")
    if failure or reason == "execution_failed":
        # 예산 초과·모델 오류·그래프 실패 → HOLD 승격 (기록만 하지 않는다)
        return _hold_failure(note)
    if decision == "ACTION" or reason in ADVISORY_ONLY:
        return PersonalVerdict(follow=False, recommendation=recommendation, note=note, facts=facts)
    try:
        code = resolve_case_reason(reason, ReasonCode, kind="notice")
    except (ReasonContractPending, ValueError):
        # 공용 이유가 아니면 HOLD로 (SILENT로 두지 않는다)
        return PersonalVerdict(
            True,
            Decision.HOLD,
            (ReasonCode.CLASSIFICATION_UNCERTAIN,),
            ("Personal 판단이 확인을 요청했어요. 공지 내용을 확인해 주세요",),
            None,
            note + " → HOLD (공용 이유 아님)",
            facts=facts,
        )
    return PersonalVerdict(
        True,
        Decision(decision),
        (code,),
        tuple(plan.get("checklist") or ()),
        recommendation,
        note,
        facts=facts,
    )


def deterministic_plan(inp: PersonalNoticeInput, notice_type: NoticeType | str | None) -> dict:
    """모델이 없을 때: 서버 공지 분류로 후보를 만들고 결정형 정책을 그대로 통과시킨다."""
    from app.agents.personal_classifier import Candidate, negates_event
    from app.agents.personal_notice import evaluate_notice_candidate

    key = getattr(notice_type, "value", notice_type)
    category = _FALLBACK_CATEGORY.get(str(key), "uncertain")
    candidate = Candidate(
        category=category, rationale="deterministic fallback", evidence_excerpt=""
    )
    pref = inp.preference if isinstance(inp.preference, dict) else {}
    if pref:
        pref_confirmed = pref.get("confirmed") is True
        goal = pref.get("goal") if pref_confirmed else None
        goal_confirmed = pref_confirmed and bool(goal)
    else:
        goal, goal_confirmed = inp.goal, inp.goal_confirmed
    plan = evaluate_notice_candidate(
        candidate,
        goal=goal,
        goal_confirmed=goal_confirmed,
        event_in_doubt=negates_event(inp.text),
        previous_artifact=inp.previous_artifact,
        owner_id=inp.owner_id,
        authorized_owner_id=inp.authorized_owner_id,
        agreement_id=inp.agreement_id,
        verified_related=inp.verified_related,
        verified_impact=inp.verified_impact,
        remaining_sessions=inp.remaining_sessions,
        verified_source=inp.verified_source,
        all_routes_resolved=inp.all_routes_resolved,
        exact_duplicate=inp.exact_duplicate,
        semantic_duplicate=inp.semantic_duplicate,
        correction_verified=inp.correction_verified,
    ).as_dict()
    return plan


def deterministic_fallback(
    inp: PersonalNoticeInput, notice_type: NoticeType | str | None
) -> PersonalVerdict:
    """모델이 없을 때: 서버 공지 분류로 후보를 만들고 결정형 정책을 그대로 통과시킨다."""
    plan = deterministic_plan(inp, notice_type)
    verdict = to_verdict({"plan": plan, "failure": None})
    note = f"Personal 결정형 폴백: {verdict.note.removeprefix('Personal: ')}"
    verdict.note = note
    if verdict.source == "model":
        verdict.source = "deterministic_fallback"
    return verdict


async def consult(
    model: Any,
    inp: PersonalNoticeInput,
    *,
    notice_type: NoticeType | str | None = None,
    context: dict[str, Any] | None = None,
) -> PersonalVerdict:
    """Personal을 부르고 우리 판정으로 옮긴다. 실패·예산 초과는 HOLD 승격."""
    summary = _context_summary(context)
    if model is None:
        v = deterministic_fallback(inp, notice_type)
        v.note = f"{v.note} ({summary})"
        return v
    selected = model
    route_info = None
    if hasattr(model, "for_text"):
        # E03: 공지 본문의 난도에 맞는 모델을 고른다(설정이 없으면 기존 모델 그대로).
        selected, route_info = model.for_text(inp.text)
        if route_info is not None:
            summary = f"{summary}, 모델 {route_info.model} ({route_info.difficulty})"
    try:
        res = await asyncio.to_thread(decide_notice, inp, selected)
    except PermissionError:
        raise
    except Exception as e:  # 모델 오류·예산 초과(TimeoutError) → HOLD 승격
        log.exception("Personal 실패")
        v = _hold_failure(f"Personal 실패 ({type(e).__name__}) ({summary})")
        return v
    v = to_verdict(res.model_dump())
    v.note = f"{v.note} ({summary})"
    return v


def make_personal_model(api_key: str, model: str, *, settings: Any = None) -> Any:
    """키가 있으면 Personal 분류에 쓸 모델. 없으면 None (결정형 폴백).

    ``settings``를 주면 E03 난도별 라우팅 선택기(RoutedModel)를 돌려준다. 난도별 모델이
    비어 있으면 기존 ``model`` 하나로 폴백한다.
    """
    if not api_key:
        return None
    from langchain_openai import ChatOpenAI

    from app.usage.service_budget import service_callbacks

    def build(name: str) -> Any:
        return ChatOpenAI(
            model=name,
            api_key=api_key,
            timeout=20,
            max_retries=1,
            callbacks=service_callbacks(),
        )

    if settings is None:
        return build(model)
    from app.llm_routing import RoutedModel

    return RoutedModel(settings, task="personal_verdict", factory=build, base_model=model)
