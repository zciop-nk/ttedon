"""UI-06 상대방 공유 링크 API (`/api/share/loan/...`).

- POST   /api/share/loan                      소유자: 공유 링크 생성(만료시간·마스킹 문구)
- GET    /api/share/loan/links                소유자: 내 공유 링크 목록·응답·동기화 상태
- GET    /api/share/loan/{token}              상대방(계정 없음): 마스킹된 문구 조회
- POST   /api/share/loan/{token}/respond      상대방: 확인/수정요청 응답(멱등 key)
- POST   /api/share/loan/{token}/cancel       소유자: 취소
- DELETE /api/share/loan/{token}              소유자: 취소(같은 동작)

새 모듈로 분리해 기존 ``fix/p1-stabilization``(c242e98) 수정 파일과 충돌하지 않는다.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.events.event_log import EventLogRegistry
from app.session import COOKIE, token_hash
from app.share import loan as share_service
from app.share.store import LoanShareRegistry

from .deps import Store

router = APIRouter(prefix="/api", tags=["share-loan"])


class LoanShareCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    loan_id: str = Field(min_length=1, max_length=120)
    artifact_id: str | None = Field(default=None, max_length=120)
    expires_in_hours: int = Field(
        default=share_service.DEFAULT_TTL_HOURS, ge=1, le=share_service.MAX_TTL_HOURS
    )


class LoanShareCreateAliasIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artifact_id: str | None = Field(default=None, max_length=120)
    expires_in_hours: int = Field(
        default=share_service.DEFAULT_TTL_HOURS, ge=1, le=share_service.MAX_TTL_HOURS
    )


class LoanShareRespondIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["confirm", "request_change"] = Field(
        validation_alias=AliasChoices("action", "choice")
    )
    message: str | None = Field(default=None, max_length=500)
    proposed_due_on: date | None = Field(
        default=None,
        validation_alias=AliasChoices("proposed_due_on", "due_on", "proposed_date"),
    )
    idempotency_key: str | None = Field(default=None, max_length=120)


def _err(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


def _share_registry(request: Request) -> LoanShareRegistry:
    reg = getattr(request.app.state, "share_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = LoanShareRegistry(pool)
        request.app.state.share_registry = reg
    return reg


def _event_registry(request: Request) -> EventLogRegistry:
    reg = getattr(request.app.state, "event_log_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = EventLogRegistry(pool)
        request.app.state.event_log_registry = reg
    return reg


def _session_id(request: Request) -> str | None:
    reg = getattr(request.app.state, "sessions", None)
    cookie = request.cookies.get(COOKIE)
    if reg is not None and hasattr(reg, "session_id_for_cookie"):
        sid = reg.session_id_for_cookie(cookie)
        if sid:
            return sid
    if cookie:
        return f"cookie-{token_hash(cookie)[:16]}"
    return None


def _user_id(request: Request) -> str | None:
    reg = getattr(request.app.state, "sessions", None)
    cookie = request.cookies.get(COOKIE)
    if reg is not None and hasattr(reg, "user_for_session"):
        user = reg.user_for_session(cookie)
        return user.user_id if user is not None else None
    return None


def _create_share(
    loan_id: str, artifact_id: str | None, expires_in_hours: int, request: Request, store
):
    sid = _session_id(request)
    if not sid:
        return _err(401, "session_required", "공유 링크를 만들 세션이 필요해요")
    try:
        out = share_service.create_share_link(
            store,
            _share_registry(request),
            loan_id=loan_id,
            owner_session_id=sid,
            owner_user_id=_user_id(request),
            artifact_id=artifact_id,
            expires_in_hours=expires_in_hours,
        )
    except share_service.ShareError as e:
        return _err(e.status, e.code, e.detail, **e.extra)
    try:
        _event_registry(request).append_event(
            scope_id=sid,
            stream_id=f"loan:{loan_id}",
            event_type="share.loan.created",
            data={"token": out["token"], "loan_id": loan_id},
            idempotency_key=f"create:{out['token']}",
        )
    except Exception:  # noqa: BLE001 — 이벤트 기록 실패가 링크 생성을 막지 않는다
        pass
    return out


@router.post("/share/loan", status_code=201)
def create_loan_share(body: LoanShareCreateIn, request: Request, store: Store):
    return _create_share(body.loan_id, body.artifact_id, body.expires_in_hours, request, store)


@router.post("/loans/{loan_id}/share", status_code=201)
def create_loan_share_alias(
    loan_id: str, body: LoanShareCreateAliasIn, request: Request, store: Store
):
    return _create_share(loan_id, body.artifact_id, body.expires_in_hours, request, store)


@router.get("/share/loan/links")
def list_loan_shares(request: Request, store: Store, loan_id: str | None = None):
    sid = _session_id(request)
    if not sid:
        return _err(401, "session_required", "공유 링크 목록을 볼 세션이 필요해요")
    return share_service.list_owner_shares(
        _share_registry(request),
        current_session_id=sid,
        current_user_id=_user_id(request),
        loan_id=loan_id,
    )


@router.get("/share/loan/{token}")
def get_loan_share(token: str, request: Request):
    try:
        return share_service.get_public_share(_share_registry(request), token)
    except share_service.ShareError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


@router.post("/share/loan/{token}/respond")
@router.post("/share/loan/{token}/response")
@router.post("/share/loan/{token}")
def respond_loan_share(token: str, body: LoanShareRespondIn, request: Request):
    sessions = getattr(request.app.state, "sessions", None)
    if sessions is None:
        return _err(503, "sessions_unavailable", "세션 저장소를 사용할 수 없어요")
    try:
        return share_service.respond_share(
            _share_registry(request),
            sessions,
            token,
            body.model_dump(),
            event_log=_event_registry(request),
        )
    except share_service.ShareError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


def _cancel(token: str, request: Request):
    try:
        return share_service.cancel_share(
            _share_registry(request),
            token,
            current_session_id=_session_id(request),
            current_user_id=_user_id(request),
            event_log=_event_registry(request),
        )
    except share_service.ShareError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


@router.post("/share/loan/{token}/cancel")
def cancel_loan_share_post(token: str, request: Request, store: Store):
    return _cancel(token, request)


@router.delete("/share/loan/{token}")
def cancel_loan_share_delete(token: str, request: Request, store: Store):
    return _cancel(token, request)
