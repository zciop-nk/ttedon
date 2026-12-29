"""맡긴 일(목표) API — 작업 위임·지속 추적·재계획 (후속 고도화 04·05).

- POST /api/goals {case_id, idempotency_key?} → 201 새 목표 / 200 같은 사건의 진행 중 목표
- GET  /api/goals · GET /api/goals/{id}
- POST /api/goals/{id}/advance → 지금 다시 확인 (같은 관측이면 도구·모델을 다시 부르지 않음)
- POST /api/goals/{id}/pause · /resume · /cancel
세션(사용자) 저장소 안에서만 찾으므로 다른 사용자의 목표는 404.
승인·발송은 여기서 하지 않는다 (기존 /api/drafts/{id}/approve만).
"""

from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from app.approval.store import now
from app.config import get_settings
from app.tasks import lifecycle as lc
from app.tasks.insights import compare, priority

from .deps import Store

router = APIRouter(prefix="/api", tags=["goals"])


class GoalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str = Field(min_length=1, max_length=80)
    start_paused: StrictBool = False
    idempotency_key: str | None = Field(default=None, max_length=80)


def _err(e: lc.GoalError) -> JSONResponse:
    return JSONResponse({"error": e.code, "detail": e.detail}, status_code=e.status)


def _model(request: Request):
    """하위 에이전트 검토용 모델. 테스트는 app.state.goal_agent_model, 운영은 키가 있을 때만."""
    injected = getattr(request.app.state, "goal_agent_model", None)
    if injected is not None:
        return injected
    from app.agents.main_agent import make_main_model

    s = get_settings()
    return make_main_model(s.openai_api_key, s.openai_model, settings=s)


def _out(store, goal_id: str) -> dict:
    hit = lc.get_goal(store, goal_id)
    assert hit is not None
    return lc.view(hit[1], hit[0])


@router.post("/goals", status_code=201)
def create_goal(body: GoalIn, request: Request, store: Store):
    try:
        goal, created = lc.create_goal(
            store,
            body.case_id,
            now=now(),
            idempotency_key=body.idempotency_key,
            start_paused=body.start_paused,
        )
        if created and not body.start_paused:
            lc.advance(store, goal["goal_id"], now=now(), trigger="start", model=_model(request))
    except lc.GoalError as e:
        return _err(e)
    out = _out(store, goal["goal_id"])
    return out if created else JSONResponse(out, status_code=200)


@router.get("/goals")
def list_goals(store: Store):
    today = now().date()
    return sorted([lc.view(g) for g in lc.list_goals(store)], key=lambda g: priority(g, today))


@router.get("/goals/{goal_id}")
def get_goal(goal_id: str, store: Store):
    hit = lc.get_goal(store, goal_id)
    if hit is None:
        return JSONResponse(
            {"error": "goal_not_found", "detail": "맡긴 일을 찾지 못했어요"}, status_code=404
        )
    return lc.view(hit[1], hit[0])


@router.post("/goals/{goal_id}/advance")
def advance_goal(goal_id: str, request: Request, store: Store):
    try:
        hit = lc.get_goal(store, goal_id)
        needs_model = hit is not None and not hit[1]["steps"]
        lc.advance(
            store,
            goal_id,
            now=now(),
            model=_model(request) if needs_model else None,
            billing=request.app.state.billing_registry,
        )
    except lc.GoalError as e:
        return _err(e)
    return _out(store, goal_id)


@router.post("/goals/{goal_id}/pause")
def pause_goal(goal_id: str, store: Store):
    try:
        lc.set_paused(store, goal_id, True, now=now())
    except lc.GoalError as e:
        return _err(e)
    return _out(store, goal_id)


@router.post("/goals/{goal_id}/resume")
def resume_goal(goal_id: str, request: Request, store: Store):
    try:
        from app.billing.pilot import may_advance

        hit = lc.get_goal(store, goal_id)
        if hit and not may_advance(request.app.state.billing_registry, hit[1], now()):
            return JSONResponse({"error": "work_access_ended"}, status_code=403)
        lc.set_paused(store, goal_id, False, now=now())
        lc.advance(store, goal_id, now=now(), billing=request.app.state.billing_registry)
    except lc.GoalError as e:
        return _err(e)
    return _out(store, goal_id)


@router.post("/goals/{goal_id}/cancel")
def cancel_goal(goal_id: str, store: Store):
    try:
        lc.cancel(store, goal_id, now=now())
    except lc.GoalError as e:
        return _err(e)
    return _out(store, goal_id)


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: StrictInt
    confirmed: StrictBool
    read: StrictBool
    search: StrictBool
    prepare: StrictBool
    track: StrictBool
    notify: StrictBool
    retry: StrictBool
    until: date | None


@router.put("/goals/{goal_id}/limits")
def change_limits(goal_id: str, body: Limits, store: Store):
    if not body.confirmed:
        return JSONResponse({"error": "confirmation_required"}, status_code=422)
    try:
        lc.set_limits(
            store,
            goal_id,
            body.version,
            body.model_dump(mode="json", exclude={"version", "confirmed"}),
            now(),
        )
    except lc.GoalError as e:
        return _err(e)
    return _out(store, goal_id)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: StrictInt
    reply_days: int = Field(ge=1, le=30)  # 환불 예정일이 없을 때 답변 확인까지 기다릴 날
    max_follow_ups: int = Field(ge=0, le=3)  # 후속 요청 최대 횟수 (1~3차)
    follow_up_gap_days: int = Field(ge=3, le=30)  # 후속 요청 사이 간격


@router.put("/goals/{goal_id}/policy")
def change_policy(goal_id: str, body: Policy, store: Store):
    """답변 확인 기간·후속 요청 횟수·간격 (기본 7일·3회·7일)."""
    try:
        lc.set_policy(store, goal_id, body.version, body.model_dump(exclude={"version"}), now())
    except lc.GoalError as e:
        return _err(e)
    return _out(store, goal_id)


@router.get("/decision-lab")
def lab():
    return compare()


# ---------------- 차용 장기 목표 (05-07) ----------------


class LoanGoalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    loan_id: str


def _lg(fn, *a, **k):
    from app.tasks import loan_goal as lg

    try:
        return lg.view(fn(*a, **k))
    except lg.LoanGoalError as e:
        status, body = lg.as_api_error(e)
        return JSONResponse(body, status_code=status)


@router.post("/loan-goals", status_code=201)
def create_loan_goal(body: LoanGoalIn, store: Store):
    """빌려준 돈 끝까지 받기 — 같은 약속에 진행 중인 목표는 하나."""
    from app.tasks import loan_goal as lg

    return _lg(lg.create, store, body.loan_id, now=now())


@router.get("/loan-goals")
def list_loan_goals(store: Store):
    from app.tasks import loan_goal as lg

    return [lg.view(g) for g in lg.list_all(store)]


@router.post("/loan-goals/{goal_id}/advance")
def advance_loan_goal(goal_id: str, store: Store):
    from app.tasks import loan_goal as lg

    return _lg(lg.advance, store, goal_id, now=now())


@router.post("/loan-goals/{goal_id}/cancel")
def cancel_loan_goal(goal_id: str, store: Store):
    from app.tasks import loan_goal as lg

    return _lg(lg.cancel, store, goal_id, now=now())


@router.get("/priorities")
def priorities(store: Store):
    """N05: 이용권·차용·열린 사건을 기한·승인·금액·확인된 선호로 한 줄 정렬 (숨김 없음)."""
    from app.tasks.insights import cross_priorities

    return cross_priorities(store, now().date())


class WorkGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_id: str = Field(min_length=1, max_length=128)


@router.post("/goals/{goal_id}/work-grant")
def grant_work(goal_id: str, body: WorkGrant, request: Request, store: Store):
    from app.api.billing import _registry, _who
    from app.billing.pilot import eligible

    owner, _ = _who(request)
    reg = _registry(request)
    key = body.payment_id
    with store.lock:
        hit = lc.get_goal(store, goal_id)
        if not hit:
            return JSONResponse({"error": "goal_not_found"}, status_code=404)
        version, goal = hit
        if not owner or not eligible(reg, owner, key, now()):
            return JSONResponse({"error": "work_access_required"}, status_code=403)
        if goal.get("work_revoked") or goal.get("work_payment_id") not in (None, key):
            return JSONResponse({"error": "grant_conflict"}, status_code=409)
        binding = {
            "owner_principal": owner,
            "goal_id": goal_id,
            "case_id": goal["case_ids"][0],
        }
        if goal["status"] != "paused":
            return JSONResponse({"error": "pause_before_binding"}, status_code=409)
        if not reg.claim_once("work_grant", key, binding):
            if reg.get("work_grant", key) != binding:
                return JSONResponse({"error": "already_bound"}, status_code=409)
        if not goal.get("work_payment_id"):
            goal["work_payment_id"] = key
            lc._save(store, goal, version)
    return {"bound": True, "paused": True}


@router.delete("/goals/{goal_id}/work-grant")
def revoke_work(goal_id: str, store: Store):
    with store.lock:
        hit = lc.get_goal(store, goal_id)
        if not hit or not hit[1].get("work_payment_id"):
            return JSONResponse({"error": "grant_not_found"}, status_code=404)
        version, goal = hit
        if not goal.get("work_revoked"):
            goal["work_revoked"] = True
            if goal["status"] not in lc.FINAL:
                goal["status"] = "paused"
            lc._save(store, goal, version)
    return {"revoked": True}
