"""돈의 디지털 트윈 API.

- GET  /api/twin/summary   분야별 분리 집계(합산 금지·근거 레코드 ID 포함)
- POST /api/twin/simulate  이용권별 미래 30/90일 손실 시뮬레이션·본전 주당 횟수·대안 비교
- GET  /api/twin/usage-pattern        요일·시간대 이용 패턴 (14일 미만이면 모름)
- POST /api/twin/life-scenarios       생활 변화 N종 동시 입력 → 30/60/90일 손실 재계산
- POST /api/twin/prepurchase-warning  구매 전 과다 지출 경고 (과거 속도 대비)
- GET  /api/twin/spend-warnings       가진 이용권 과다 지출 경고 규칙
- POST /api/twin/predictions           예측 스냅샷 저장
- GET  /api/twin/predictions/match     예측 스냅샷 ↔ 실제 결과 매칭 집계
- POST /api/twin/schedule              통합 일정 최적화 초안 + .ics (승인 전 쓰기 없음)
- GET  /api/twin/schedule/{plan_id}    일정 초안 조회
- GET  /api/twin/schedule/{plan_id}.ics .ics 파일
- POST /api/twin/schedule/{plan_id}/approve 승인 후 앱 내 달력 장부에 기록(승인 2회 → 1건)
- GET  /api/twin/calendar-writes       기록된 달력 일정 목록
- POST /api/twin/goal-from-voice       음성 문장에서 목표 금액·기간 읽어 계산
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from app.twin import extensions as twin_ext
from app.twin import service as twin_service

from .deps import Store

router = APIRouter(prefix="/api", tags=["twin"])


class TwinSimulateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pass_id: str | None = None
    as_of: date | None = None
    current_weekly_uses: float | None = Field(default=None, ge=0)


class LifeChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(min_length=1, max_length=40)
    weekly_factor: float | None = Field(default=None, ge=0, le=3)


class LifeScenariosIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pass_id: str | None = None
    as_of: date | None = None
    current_weekly_uses: float | None = Field(default=None, ge=0)
    changes: list[LifeChangeIn] = Field(min_length=1, max_length=5)
    horizons: list[int] | None = None


class PrepurchaseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    price: int = Field(ge=0)
    total_sessions: int = Field(ge=1)
    expires_on: date
    as_of: date | None = None
    weekly_uses: float | None = Field(default=None, ge=0)
    reference_pass_id: str | None = None


class PredictionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pass_id: str = Field(min_length=1, max_length=80)
    as_of: date | None = None
    horizon_days: int = Field(default=30, ge=1, le=365)
    current_weekly_uses: float | None = Field(default=None, ge=0)


class ScheduleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pass_id: str | None = None
    as_of: date | None = None
    horizon_days: int = Field(default=30, ge=1, le=180)
    current_weekly_uses: float | None = Field(default=None, ge=0)


class ApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool = True


class GoalVoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=500)
    current_weekly_uses: float | None = Field(default=None, ge=0)


def _twin_error(e: twin_service.TwinError) -> JSONResponse:
    return JSONResponse({"error": e.code, "detail": e.detail}, status_code=e.status)


@router.get("/twin/summary")
def twin_summary(store: Store, as_of: date | None = None):
    return twin_service.build_summary(store, as_of=as_of)


@router.post("/twin/simulate")
def twin_simulate(store: Store, body: TwinSimulateIn | None = None):
    req = body or TwinSimulateIn()
    try:
        return twin_service.simulate(
            store,
            pass_id=req.pass_id,
            as_of=req.as_of,
            current_weekly_uses=req.current_weekly_uses,
        )
    except twin_service.TwinError as e:
        return _twin_error(e)


@router.get("/twin/usage-pattern")
def twin_usage_pattern(store: Store, pass_id: str | None = None, as_of: date | None = None):
    """요일·시간대 이용 패턴. 기록 기간이 14일 미만이면 status=unknown(모름)."""
    try:
        return twin_ext.usage_pattern(store, pass_id=pass_id, as_of=as_of)
    except twin_service.TwinError as e:
        return _twin_error(e)


@router.post("/twin/life-scenarios")
def twin_life_scenarios(store: Store, body: LifeScenariosIn):
    """생활 변화(1~5종)를 동시에 넣고 30/60/90일 손실을 기준선과 비교한다."""
    try:
        return twin_ext.life_scenarios(
            store,
            pass_id=body.pass_id,
            as_of=body.as_of,
            current_weekly_uses=body.current_weekly_uses,
            changes=[c.model_dump() for c in body.changes],
            horizons=body.horizons,
        )
    except twin_service.TwinError as e:
        return _twin_error(e)


@router.post("/twin/prepurchase-warning")
def twin_prepurchase_warning(store: Store, body: PrepurchaseIn):
    """구매 전 과다 지출 경고 — 과거 실측 속도와 비교(속도 모르면 unknown)."""
    try:
        return twin_ext.prepurchase_warning(
            store,
            price=body.price,
            total_sessions=body.total_sessions,
            expires_on=body.expires_on,
            as_of=body.as_of,
            weekly_uses=body.weekly_uses,
            reference_pass_id=body.reference_pass_id,
        )
    except twin_service.TwinError as e:
        return _twin_error(e)


@router.get("/twin/spend-warnings")
def twin_spend_warnings(store: Store, as_of: date | None = None):
    """가진 이용권 중 이 속도로는 만료 전에 다 못 쓸 것으로 보이는 것들."""
    return twin_ext.spend_warnings(store, as_of=as_of)


@router.post("/twin/predictions", status_code=201)
def twin_save_prediction(store: Store, body: PredictionIn):
    """지금 시점의 예측(사용/미사용/소멸 예상액)을 스냅샷으로 저장한다."""
    try:
        return twin_ext.save_prediction(
            store,
            pass_id=body.pass_id,
            as_of=body.as_of,
            horizon_days=body.horizon_days,
            current_weekly_uses=body.current_weekly_uses,
        )
    except twin_service.TwinError as e:
        return _twin_error(e)


@router.get("/twin/predictions/match")
def twin_match_predictions(store: Store, as_of: date | None = None, pass_id: str | None = None):
    """기간이 끝난 예측 스냅샷과 실제 사용을 맞춰 오차·적중률을 집계한다."""
    return twin_ext.match_predictions(store, as_of=as_of, pass_id=pass_id)


@router.post("/twin/schedule")
def twin_schedule(store: Store, body: ScheduleIn | None = None):
    """통합 일정 최적화 초안 + .ics. 승인 전에는 아무것도 쓰지 않는다."""
    req = body or ScheduleIn()
    try:
        return twin_ext.schedule_plan(
            store,
            as_of=req.as_of,
            pass_id=req.pass_id,
            horizon_days=req.horizon_days,
            current_weekly_uses=req.current_weekly_uses,
        )
    except twin_service.TwinError as e:
        return _twin_error(e)


@router.get("/twin/schedule/{plan_id}.ics")
def twin_schedule_ics(plan_id: str, store: Store):
    try:
        plan = twin_ext.get_schedule_plan(store, plan_id)
    except twin_service.TwinError as e:
        return _twin_error(e)
    return Response(
        content=plan["ics"],
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="ttedon-schedule-{plan_id}.ics"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/twin/schedule/{plan_id}")
def twin_get_schedule(plan_id: str, store: Store):
    try:
        return twin_ext.get_schedule_plan(store, plan_id)
    except twin_service.TwinError as e:
        return _twin_error(e)


@router.post("/twin/schedule/{plan_id}/approve")
def twin_approve_schedule(plan_id: str, store: Store, body: ApproveIn | None = None):
    """승인해야만 달력 장부에 기록한다. 같은 승인을 두 번 눌러도 기록은 1건."""
    req = body or ApproveIn()
    try:
        out = twin_ext.approve_schedule(store, plan_id, approved=req.approved)
    except twin_service.TwinError as e:
        return _twin_error(e)
    return JSONResponse(out, status_code=201 if out.get("duplicate") is False else 200)


@router.get("/twin/calendar-writes")
def twin_calendar_writes(store: Store):
    return twin_ext.list_calendar_writes(store)


@router.post("/twin/goal-from-voice")
def twin_goal_from_voice(body: GoalVoiceIn):
    """음성 문장('3개월 동안 50만원', '30회 180만원')에서 금액·기간·횟수를 읽어 계산."""
    return twin_ext.parse_goal_utterance(body.text, current_weekly_uses=body.current_weekly_uses)
