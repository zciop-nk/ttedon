"""고객 문의·신고 접수 API (`/api/support/tickets`, `/api/reports`).

- 문의·신고 접수는 세션(로그인 계정 또는 게스트 세션)이 있으면 항상 열려 있다(시간 제한 없음).
- 접수 건은 ``app.state.support_registry``(메모리/PG)에 저장하고,
  알림은 작성자 세션 저장소에 넣는다.
- 담당자(관리자) 처리 상태 변경은 ``x-admin-token`` 헤더(``USAGE_ADMIN_TOKEN``과 일치)로만 허용한다.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.session import COOKIE
from app.support import service as support_service
from app.support.service import SupportError
from app.support.store import SupportRegistry

router = APIRouter(prefix="/api", tags=["support"])

NO_SESSION = "세션이 필요해요. POST /api/session으로 시작해 주세요"


def _err(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


def _registry(request: Request) -> SupportRegistry:
    reg = getattr(request.app.state, "support_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = SupportRegistry(pool)
        request.app.state.support_registry = reg
    return reg


def _who(request: Request) -> tuple[str | None, str | None]:
    reg = getattr(request.app.state, "sessions", None)
    cookie = request.cookies.get(COOKIE)
    if reg is None or not cookie:
        return None, None
    sid = reg.session_id_for_cookie(cookie) if hasattr(reg, "session_id_for_cookie") else None
    user = reg.user_for_session(cookie) if hasattr(reg, "user_for_session") else None
    if sid is None and user is None:
        return None, None
    if user is not None:
        return f"user:{user.user_id}", sid
    return f"guest:{sid}", sid


def _sessions(request: Request):
    return getattr(request.app.state, "sessions", None)


def _owner_store(request: Request, sid: str | None):
    sessions = _sessions(request)
    if sessions is None or not sid:
        return None
    return sessions.store_for_session_id(sid)


def _is_admin(request: Request) -> bool:
    provided = request.headers.get("x-admin-token")
    configured = getattr(get_settings(), "usage_admin_token", "")
    return support_service.admin_token_matches(provided, configured)


def _forbidden() -> JSONResponse:
    return _err(403, "admin_required", "관리자 키를 다시 확인해 주세요")


# ---------------------------------------------------------------- 담당자 화면


@router.get("/admin/support")
def admin_support_inbox(request: Request):
    """담당자용 문의·신고 전체 목록.

    ``/support/tickets``는 키가 틀려도 내 문의를 돌려주므로, 여기서는 관리자 키가 없으면 막는다.
    """
    if not getattr(get_settings(), "usage_admin_token", ""):
        return _err(503, "admin_not_configured", "서버에 관리자 키가 설정되지 않았어요")
    if not _is_admin(request):
        return _forbidden()
    return JSONResponse(
        support_service.admin_inbox(_registry(request)), headers={"Cache-Control": "no-store"}
    )


# ---------------------------------------------------------------- 문의 티켓


@router.post("/support/tickets", status_code=201)
def create_support_ticket(body: dict, request: Request):
    principal, sid = _who(request)
    if principal is None or sid is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return support_service.create_ticket(
            _registry(request),
            principal=principal,
            session_id=sid,
            owner_store=_owner_store(request, sid),
            payload=body,
        )
    except SupportError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


@router.get("/support/tickets")
def list_support_tickets(request: Request):
    principal, _sid = _who(request)
    admin = _is_admin(request)
    if principal is None and not admin:
        return _err(401, "session_required", NO_SESSION)
    return support_service.list_tickets(_registry(request), principal=principal or "", admin=admin)


@router.get("/support/tickets/{ticket_id}")
def get_support_ticket(ticket_id: str, request: Request):
    principal, _sid = _who(request)
    admin = _is_admin(request)
    if principal is None and not admin:
        return _err(401, "session_required", NO_SESSION)
    try:
        return support_service.get_ticket(
            _registry(request), ticket_id, principal=principal or "", admin=admin
        )
    except SupportError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


@router.post("/support/tickets/{ticket_id}/status")
def update_support_ticket_status(ticket_id: str, body: dict, request: Request):
    if not _is_admin(request):
        return _forbidden()
    try:
        return support_service.update_ticket_status(
            _registry(request),
            ticket_id,
            payload=body,
            sessions=_sessions(request),
        )
    except SupportError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


# ---------------------------------------------------------------- 신고·분쟁


@router.post("/reports", status_code=201)
@router.post("/market/reports", status_code=201)
def create_abuse_report(body: dict, request: Request):
    principal, sid = _who(request)
    if principal is None or sid is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return support_service.create_report(
            _registry(request),
            principal=principal,
            session_id=sid,
            owner_store=_owner_store(request, sid),
            payload=body,
        )
    except SupportError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


@router.get("/reports")
def list_abuse_reports(request: Request):
    principal, _sid = _who(request)
    admin = _is_admin(request)
    if principal is None and not admin:
        return _err(401, "session_required", NO_SESSION)
    return support_service.list_reports(_registry(request), principal=principal or "", admin=admin)


@router.get("/reports/{report_id}")
def get_abuse_report(report_id: str, request: Request):
    principal, _sid = _who(request)
    admin = _is_admin(request)
    if principal is None and not admin:
        return _err(401, "session_required", NO_SESSION)
    try:
        return support_service.get_report(
            _registry(request), report_id, principal=principal or "", admin=admin
        )
    except SupportError as e:
        return _err(e.status, e.code, e.detail, **e.extra)


@router.post("/reports/{report_id}/status")
def update_abuse_report_status(report_id: str, body: dict, request: Request):
    if not _is_admin(request):
        return _forbidden()
    try:
        return support_service.update_report_status(
            _registry(request),
            report_id,
            payload=body,
            sessions=_sessions(request),
        )
    except SupportError as e:
        return _err(e.status, e.code, e.detail, **e.extra)
