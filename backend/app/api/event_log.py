"""장기 업무 SSE 영속 이벤트 로그 API (UI-12 기반).

- POST /api/event-streams/{stream_id}/events       이벤트 추가(멱등 key 지원)
- GET  /api/event-streams/{stream_id}              after_event_id 이후 이벤트 목록
- GET  /api/event-streams/{stream_id}/stream       SSE 재연결(Last-Event-ID) + 선택적 follow

모든 경로는 현재 세션 저장소가 있어야 한다(401). 내부 scope는 데이터 세션 ID라
다른 세션의 스트림 이벤트는 보이지 않는다. 서버 재시작 뒤에도 이어 보려면 DATABASE_URL과
``EventLogRegistry(pool)``의 ``sse_streams``·``sse_events`` 테이블을 사용한다.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.events.event_log import TERMINAL_EVENTS, EventLogError, EventLogRegistry
from app.session import COOKIE, token_hash

from .deps import Store

router = APIRouter(prefix="/api", tags=["event-streams"])

POLL_S = 0.05
KEEPALIVE_S = 15.0


class EventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_type: str = Field(min_length=1, max_length=80)
    data: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=120)


def _registry(request: Request) -> EventLogRegistry:
    reg = getattr(request.app.state, "event_log_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = EventLogRegistry(pool)
        request.app.state.event_log_registry = reg
    return reg


def _scope_id(request: Request) -> str:
    sessions = getattr(request.app.state, "sessions", None)
    cookie = request.cookies.get(COOKIE)
    if sessions is not None and hasattr(sessions, "session_id_for_cookie"):
        sid = sessions.session_id_for_cookie(cookie)
        if sid:
            return sid
    if cookie:
        return f"cookie-{token_hash(cookie)[:16]}"
    return "default"


def _err(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status)


def _parse_last_event_id(request: Request, after: int) -> int:
    header = request.headers.get("last-event-id")
    if header is None:
        return int(after)
    try:
        value = int(header.strip())
    except ValueError as e:
        raise EventLogError(400, "invalid_last_event_id", "Last-Event-ID가 올바르지 않아요") from e
    if value < 0:
        raise EventLogError(400, "invalid_last_event_id", "Last-Event-ID가 올바르지 않아요")
    return value


def _sse_line(event: dict[str, Any]) -> str:
    payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event['event_id']}\nevent: {event['event_type']}\ndata: {payload}\n\n"


@router.post("/event-streams/{stream_id}/events")
def append_stream_event(stream_id: str, body: EventIn, request: Request, store: Store):
    try:
        event, created = _registry(request).append_event(
            scope_id=_scope_id(request),
            stream_id=stream_id,
            event_type=body.event_type,
            data=body.data,
            idempotency_key=body.idempotency_key,
        )
    except EventLogError as e:
        return _err(e.status, e.code, e.detail)
    return JSONResponse(
        {**event, "created": created, "duplicate": not created},
        status_code=201 if created else 200,
    )


@router.get("/event-streams/{stream_id}")
def list_stream_events(stream_id: str, request: Request, store: Store, after: int = 0):
    if after < 0:
        return _err(422, "invalid_after", "after는 0 이상이어야 해요")
    registry = _registry(request)
    scope = _scope_id(request)
    try:
        events = registry.list_events(scope, stream_id, after_event_id=after)
    except EventLogError as e:
        return _err(e.status, e.code, e.detail)
    last = events[-1]["event_id"] if events else registry.last_event_id(scope, stream_id)
    return {
        "stream_id": stream_id,
        "after_event_id": after,
        "last_event_id": last,
        "events": events,
        "count": len(events),
    }


@router.get("/event-streams/{stream_id}/stream")
async def stream_stream_events(
    stream_id: str,
    request: Request,
    store: Store,
    after: int = 0,
    follow: bool = True,
    timeout_s: float = 30.0,
):
    try:
        after_id = _parse_last_event_id(request, after)
    except EventLogError as e:
        return _err(e.status, e.code, e.detail)
    if timeout_s <= 0:
        return _err(422, "invalid_timeout", "timeout_s는 0보다 커야 해요")
    registry = _registry(request)
    scope = _scope_id(request)

    async def gen():
        yield "retry: 2000\n\n"
        sent = after_id
        waited, idle = 0.0, 0.0
        while True:
            events = registry.list_events(scope, stream_id, after_event_id=sent)
            for ev in events:
                yield _sse_line(ev)
                sent = int(ev["event_id"])
                idle = 0.0
                if ev.get("event_type") in TERMINAL_EVENTS:
                    return
            if not follow or waited >= timeout_s:
                return
            await asyncio.sleep(POLL_S)
            waited += POLL_S
            idle += POLL_S
            if idle >= KEEPALIVE_S:
                yield ": keep-alive\n\n"
                idle = 0.0

    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "X-Stream-Last-Event-Id": str(after_id),
    }
    return StreamingResponse(gen(), media_type="text/event-stream", headers=headers)
