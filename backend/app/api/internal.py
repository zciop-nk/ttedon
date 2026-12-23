"""내부 스케줄러 tick 엔드포인트 (Wave 2 / 03).

POST /api/internal/tick — Render Cron Job이나 외부 워커가 주기적으로 호출한다.
- 헤더 `X-Internal-Tick-Token`(또는 `INTERNAL_TICK_TOKEN`)을 `INTERNAL_TICK_TOKEN` 설정과 비교
  · 서버 토큰이 비어 있으면 로컬·테스트로 보고 허용한다 (헤더 없이도 200)
  · 토큰이 설정돼 있고 다르면 401
- 본문(선택): {"as_of": ISO8601(시간대 포함), "replay_id": "...", "session_ids": ["..."]}
- 응답: {"executed": true, "as_of", "sessions", "events_new", "notifications_new", "details": [...],
  "family_audits_purged": 보관 기간(1년)이 지나 지운 가족 감사 로그 수}
  이미 다른 tick이 돌고 있거나 Postgres advisory lock을 다른 인스턴스가 쥐고 있으면
  {"executed": false, "reason": "busy" | "locked_elsewhere"} (중복 실행 0건)
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.config import get_settings
from app.scheduler.runner import TickRunner, token_allowed

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/internal", tags=["internal"])


class TickIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: AwareDatetime | None = None
    replay_id: str | None = Field(default=None, max_length=40)
    session_ids: list[str] | None = None


@router.post("/tick")
def post_tick(
    request: Request,
    body: TickIn | None = None,
    x_internal_tick_token: Annotated[str | None, Header(alias="X-Internal-Tick-Token")] = None,
    internal_tick_token: Annotated[str | None, Header(alias="INTERNAL_TICK_TOKEN")] = None,
):
    settings = get_settings()
    expected = getattr(request.app.state, "internal_tick_token", settings.internal_tick_token)
    provided = x_internal_tick_token if x_internal_tick_token is not None else internal_tick_token
    if not expected and settings.session_cookie_secure:
        # https 배포(SESSION_COOKIE_SECURE=true)에서 토큰이 비어 있으면 모든 세션을 도는 tick을
        # 누구나 부를 수 있게 된다. 배포에서는 INTERNAL_TICK_TOKEN을 반드시 넣는다
        raise HTTPException(503, "INTERNAL_TICK_TOKEN is not configured")
    if not token_allowed(provided, expected):
        raise HTTPException(401, "invalid internal tick token")
    runner = getattr(request.app.state, "tick_runner", None)
    if runner is None:
        runner = TickRunner(request.app.state.sessions)
        request.app.state.tick_runner = runner
    req = body or TickIn()
    out = runner.run_once(as_of=req.as_of, replay_id=req.replay_id, session_ids=req.session_ids)
    if out.get("executed"):
        # 가족 감사 로그 보관 기간 정리(S-10). 실패해도 tick 결과는 돌려준다
        fam = getattr(request.app.state, "family_registry", None)
        if fam is not None:
            from app.family import service as family_service

            try:
                out["family_audits_purged"] = family_service.purge_expired_audits(fam)["purged"]
            except Exception:  # noqa: BLE001
                log.exception("가족 감사 로그 보관 기간 정리 실패")
                out["family_audits_purged"] = None
    return out
