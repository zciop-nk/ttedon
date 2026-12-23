"""자동 수집(수신) API — iOS 단축어 · Android 알림 리스너 공용 통로.

- POST   /api/ingest/tokens            수신 토큰 발급 (원문은 이 응답에서 한 번만)
- GET    /api/ingest/tokens            내 토큰 목록 (원문 없음 · 오늘 사용량 포함)
- DELETE /api/ingest/tokens/{token_id} 토큰 폐기 (즉시 거절)
- POST   /api/ingest/event             이벤트 받기 (Bearer 수신 토큰, 세션 쿠키 없이)
- GET    /api/ingest/events            최근 받은 이벤트 (마스킹된 근거만)
- GET    /api/ingest/timelines         사람별 누적 타임라인

계정 삭제는 DELETE /api/account, 게스트 데이터 삭제는 DELETE /api/session 이 이 저장소의
토큰·이벤트·타임라인도 함께 파기한다. 비공식 카카오톡 접근·외부 유료 API 호출은 없다.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.ingest import service
from app.ingest.service import IngestError
from app.session import COOKIE

from .deps import NO_SESSION, Store, ingest_registry

router = APIRouter(prefix="/api/ingest", tags=["ingest"])

IngestSource = Literal["ios_sms", "ios_email", "ios_share", "android_notification"]


class TokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str | None = Field(default=None, max_length=40)
    daily_limit: int | None = Field(default=None, ge=1, le=500)


class EventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: IngestSource
    sender_name: str | None = Field(default=None, max_length=80)
    text: str = Field(min_length=1, max_length=4000)
    occurred_at: AwareDatetime | None = None
    external_id: str | None = Field(default=None, max_length=200)


def _err(e: IngestError) -> JSONResponse:
    return JSONResponse({"error": e.code, "detail": e.detail, **e.extra}, status_code=e.status)


def _owner(request: Request) -> tuple[str | None, str]:
    """지금 세션의 (계정 user_id 또는 None, 데이터 세션 ID)."""
    cookie = request.cookies.get(COOKIE)
    sessions = request.app.state.sessions
    sid = sessions.session_id_for_cookie(cookie)
    if sid is None:
        raise HTTPException(401, NO_SESSION)
    user = sessions.user_for_session(cookie)
    return (user.user_id if user else None), sid


def _bearer(request: Request) -> str | None:
    """Authorization: Bearer <토큰> 또는 X-Ingest-Token 헤더."""
    auth = request.headers.get("authorization") or ""
    scheme, _, value = auth.partition(" ")
    token = value.strip() if scheme.lower() == "bearer" else ""
    if not token:
        token = (request.headers.get("x-ingest-token") or "").strip()
    return token or None


@router.post("/tokens", status_code=201)
def create_token(request: Request, body: TokenIn, store: Store):
    uid, sid = _owner(request)
    try:
        return service.issue_token(
            ingest_registry(request),
            user_id=uid,
            session_id=sid,
            label=body.label,
            daily_limit=body.daily_limit,
        )
    except IngestError as e:
        return _err(e)


@router.get("/tokens")
def get_tokens(request: Request, store: Store):
    uid, sid = _owner(request)
    return {
        "tokens": service.list_tokens(ingest_registry(request), user_id=uid, session_id=sid),
        "default_daily_limit": service.DEFAULT_DAILY_LIMIT,
        "max_daily_limit": service.MAX_DAILY_LIMIT,
    }


@router.delete("/tokens/{token_id}")
def delete_token(token_id: str, request: Request, store: Store):
    uid, sid = _owner(request)
    try:
        return service.revoke_token(
            ingest_registry(request), user_id=uid, session_id=sid, token_id=token_id
        )
    except IngestError as e:
        return _err(e)


@router.post("/event")
def post_event(request: Request, body: EventIn):
    """iOS 단축어 · Android 알림 리스너가 부르는 단일 수신 창구."""
    reg = ingest_registry(request)
    try:
        key, token = service.authenticate(reg, _bearer(request))
        status, result = service.ingest_event(
            reg,
            token_key=key,
            token=token,
            source=body.source,
            sender_name=body.sender_name,
            text=body.text,
            occurred_at=body.occurred_at,
            external_id=body.external_id,
        )
    except IngestError as e:
        return _err(e)
    return JSONResponse(result, status_code=status)


@router.get("/events")
def get_events(
    request: Request,
    store: Store,
    limit: int = Query(default=20, ge=1, le=50),
):
    uid, sid = _owner(request)
    events = service.list_events(ingest_registry(request), user_id=uid, session_id=sid, limit=limit)
    return {"events": events, "count": len(events)}


@router.get("/timelines")
def get_timelines(request: Request, store: Store):
    uid, sid = _owner(request)
    rows = service.list_timelines(ingest_registry(request), user_id=uid, session_id=sid)
    return {"timelines": rows, "count": len(rows)}
