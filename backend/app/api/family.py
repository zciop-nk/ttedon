"""가족 이용권 공유 · 권한 · 즉시 철회 API (`/api/family/...`).

- POST   /api/family/groups                         가족 그룹 생성(대표 = 요청 계정)
- GET    /api/family/groups                         내가 속한 가족 목록
- GET    /api/family/overview                       내 가족 요약 + 나에게 공유된 이용권(동의 항목만)
- GET    /api/family/groups/{family_id}             가족 개요(구성원·공유 목록)
- DELETE /api/family/groups/{family_id}             가족 그룹 해체(대표만, 계정 유지·공유/초대 정리)
- POST   /api/family/groups/{family_id}/invites     초대 토큰 발급(대표만, 1회용·기본 7일)
- POST   /api/family/invites                        초대 토큰 발급(같은 동작, family_id 본문)
- GET    /api/family/groups/{family_id}/invites     초대 목록(대표만)
- POST   /api/family/invites/{token}/accept         초대 수락(1회용·만료 검사)
- PATCH  /api/family/groups/{family_id}/members/{member_id}  별칭·관계 설정
- PUT    /api/family/groups/{family_id}/members/{member_id}/alias
- DELETE /api/family/groups/{family_id}/members/{member_id}  구성원 제거(+관련 공유 즉시 철회)
- DELETE /api/family/members/{member_id}            같은 동작(경로 축약)
- PUT    /api/family/members/{member_id}/consent    그 구성원의 공유 동의 항목·권한 변경
- POST   /api/family/groups/{family_id}/shares      이용권 공유(read_only | read_usage)
- GET    /api/family/groups/{family_id}/shares      공유 목록(권한 있는 것만)
- GET    /api/family/shares/{share_id}              공유 이용권 조회(동의 항목만, 철회 즉시 403)
- PATCH  /api/family/shares/{share_id}              권한·공유 항목 변경(즉시 적용)
- DELETE /api/family/shares/{share_id}              즉시 철회(같은 공유 접근 즉시 403)
- POST   /api/family/shares/{share_id}/revoke       즉시 철회(같은 동작, 멱등)
- POST   /api/family/shares/{share_id}/usage        '사용 기록 가능' 공유로 이용권 사용 기록
- GET    /api/family/groups/{family_id}/audit       가족 감사 로그(초대·수락·동의 변경·철회)

ACL: 다른 가족/타인 요청은 **403**이다. 응답에는 세션·계정 내부 ID를 넣지 않는다.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.billing.providers import provider_readiness
from app.config import get_settings
from app.family import extensions as family_ext
from app.family import service as family_service
from app.family.service import FamilyError
from app.family.store import FamilyRegistry
from app.session import COOKIE

router = APIRouter(prefix="/api", tags=["family"])

Permission = Literal["read_only", "read_usage"]


# ---------------------------------------------------------------- 요청 본문


class GroupCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    alias: str | None = Field(default=None, max_length=30)
    relationship: str | None = Field(default=None, max_length=20)
    birth_year: int | None = Field(default=None, ge=1900, le=2100)


class InviteCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expires_in_days: int = Field(
        default=family_service.INVITE_TTL_DAYS, ge=1, le=family_service.MAX_INVITE_TTL_DAYS
    )


class InviteFlatCreateIn(InviteCreateIn):
    family_id: str = Field(min_length=1, max_length=80)


class InviteAcceptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: str | None = Field(default=None, max_length=30)
    relationship: str | None = Field(default=None, max_length=20)
    birth_year: int | None = Field(default=None, ge=1900, le=2100)


class AliasIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: str = Field(min_length=1, max_length=30)
    relationship: str | None = Field(default=None, max_length=20)


class ShareCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pass_id: str = Field(min_length=1, max_length=80)
    member_id: str = Field(min_length=1, max_length=80)
    permission: Permission = family_service.READ_ONLY
    scopes: list[str] | None = None
    guardian_consent: bool = False


class MinorPolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    birth_year: int | None = Field(default=None, ge=1900, le=2100)
    is_minor: bool | None = None
    guardian_member_id: str | None = Field(default=None, max_length=80)


class FamilyBillingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subscription_id: str = Field(min_length=1, max_length=120)


class ShareUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    permission: Permission | None = None
    scopes: list[str] | None = None


class MemberConsentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    share_id: str = Field(min_length=1, max_length=120)
    permission: Permission | None = None
    scopes: list[str] | None = None


class ShareUsageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    used_sessions: int | None = None
    delta: int | None = None
    sessions: int | None = None
    last_used_on: date | None = None
    on: date | None = None
    expected_version: int | None = Field(default=None, ge=0)


# ---------------------------------------------------------------- 도우미


def _err(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, **extra}, status_code=status)


def _registry(request: Request) -> FamilyRegistry:
    reg = getattr(request.app.state, "family_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = FamilyRegistry(pool)
        request.app.state.family_registry = reg
    return reg


def _who(request: Request) -> tuple[str | None, str | None]:
    """(principal, 데이터 세션 ID). 로그인 계정 우선, 없으면 게스트 세션."""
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


def _fail(e: FamilyError) -> JSONResponse:
    return _err(e.status, e.code, e.detail, **e.extra)


NO_SESSION = "세션이 필요해요. POST /api/session으로 시작해 주세요"


# ---------------------------------------------------------------- 그룹·초대


@router.post("/family/groups", status_code=201)
def create_family_group(body: GroupCreateIn, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.create_group(
            _registry(request),
            principal=principal,
            name=body.name,
            alias=body.alias,
            relationship=body.relationship,
            birth_year=body.birth_year,
        )
    except FamilyError as e:
        return _fail(e)


@router.get("/family/groups")
def list_family_groups(request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    return family_service.list_groups(_registry(request), principal=principal)


@router.get("/family/overview")
def family_overview(request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    return family_service.family_overview(
        _registry(request), principal=principal, sessions=_sessions(request)
    )


@router.get("/family/groups/{family_id}")
def get_family_group(family_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.group_overview(_registry(request), family_id, principal=principal)
    except FamilyError as e:
        return _fail(e)


@router.delete("/family/groups/{family_id}")
@router.post("/family/groups/{family_id}/dissolve")
def dissolve_family_group(family_id: str, request: Request):
    """가족 대표가 계정은 유지한 채 가족 그룹만 해체한다 (S-11)."""
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.dissolve_group(_registry(request), family_id, principal=principal)
    except FamilyError as e:
        return _fail(e)


@router.post("/family/groups/{family_id}/invites", status_code=201)
def create_family_invite(family_id: str, request: Request, body: InviteCreateIn | None = None):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    req = body or InviteCreateIn()
    try:
        return family_service.create_invite(
            _registry(request),
            family_id,
            principal=principal,
            expires_in_days=req.expires_in_days,
        )
    except FamilyError as e:
        return _fail(e)


@router.post("/family/invites", status_code=201)
def create_family_invite_flat(body: InviteFlatCreateIn, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.create_invite(
            _registry(request),
            body.family_id,
            principal=principal,
            expires_in_days=body.expires_in_days,
        )
    except FamilyError as e:
        return _fail(e)


@router.get("/family/groups/{family_id}/invites")
def list_family_invites(family_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.list_invites(_registry(request), family_id, principal=principal)
    except FamilyError as e:
        return _fail(e)


@router.post("/family/invites/{token}/accept")
def accept_family_invite(token: str, request: Request, body: InviteAcceptIn | None = None):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    req = body or InviteAcceptIn()
    try:
        return family_service.accept_invite(
            _registry(request),
            token,
            principal=principal,
            alias=req.alias,
            relationship=req.relationship,
            birth_year=req.birth_year,
        )
    except FamilyError as e:
        return _fail(e)


# ---------------------------------------------------------------- 구성원·별칭


@router.patch("/family/groups/{family_id}/members/{member_id}")
@router.put("/family/groups/{family_id}/members/{member_id}/alias")
def update_family_alias(family_id: str, member_id: str, body: AliasIn, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.update_alias(
            _registry(request),
            family_id,
            member_id,
            principal=principal,
            alias=body.alias,
            relationship=body.relationship,
        )
    except FamilyError as e:
        return _fail(e)


@router.delete("/family/groups/{family_id}/members/{member_id}")
def remove_family_member(family_id: str, member_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.remove_member(
            _registry(request), family_id, member_id, principal=principal
        )
    except FamilyError as e:
        return _fail(e)


@router.delete("/family/members/{member_id}")
def remove_family_member_flat(member_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    reg = _registry(request)
    member = next((m for m in reg.list("member") if m.get("member_id") == member_id), None)
    if member is None:
        return _err(404, "member_not_found", "가족 구성원을 찾을 수 없어요")
    try:
        return family_service.remove_member(
            reg, member["family_id"], member_id, principal=principal
        )
    except FamilyError as e:
        return _fail(e)


@router.put("/family/members/{member_id}/consent")
def update_member_consent(member_id: str, body: MemberConsentIn, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.update_share(
            _registry(request),
            body.share_id,
            principal=principal,
            permission=body.permission,
            scopes=body.scopes,
            expected_member_id=member_id,
        )
    except FamilyError as e:
        return _fail(e)


# ---------------------------------------------------------------- 공유·권한·철회


@router.post("/family/groups/{family_id}/shares", status_code=201)
def create_family_share(family_id: str, body: ShareCreateIn, request: Request):
    principal, sid = _who(request)
    if principal is None or sid is None:
        return _err(401, "session_required", NO_SESSION)
    sessions = _sessions(request)
    store = sessions.store_for_session_id(sid) if sessions is not None else None
    if store is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.create_share(
            _registry(request),
            family_id,
            principal=principal,
            session_id=sid,
            store=store,
            pass_id=body.pass_id,
            member_id=body.member_id,
            permission=body.permission,
            scopes=body.scopes,
            guardian_consent=body.guardian_consent,
        )
    except FamilyError as e:
        return _fail(e)


@router.get("/family/groups/{family_id}/shares")
def list_family_shares(family_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.list_shares(_registry(request), family_id, principal=principal)
    except FamilyError as e:
        return _fail(e)


@router.get("/family/shares/{share_id}")
def get_family_share(share_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.get_shared_pass(
            _registry(request), share_id, principal=principal, sessions=_sessions(request)
        )
    except FamilyError as e:
        return _fail(e)


@router.patch("/family/shares/{share_id}")
@router.put("/family/shares/{share_id}")
def update_family_share(share_id: str, body: ShareUpdateIn, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.update_share(
            _registry(request),
            share_id,
            principal=principal,
            permission=body.permission,
            scopes=body.scopes,
        )
    except FamilyError as e:
        return _fail(e)


@router.delete("/family/shares/{share_id}")
@router.post("/family/shares/{share_id}/revoke")
def revoke_family_share(share_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.revoke_share(_registry(request), share_id, principal=principal)
    except FamilyError as e:
        return _fail(e)


@router.post("/family/shares/{share_id}/usage")
def record_family_share_usage(share_id: str, body: ShareUsageIn, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.record_usage_via_share(
            _registry(request),
            share_id,
            principal=principal,
            sessions=_sessions(request),
            usage=body.model_dump(),
        )
    except FamilyError as e:
        return _fail(e)


@router.get("/family/groups/{family_id}/audit")
def get_family_audit(family_id: str, request: Request, action: str | None = None):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_service.list_audit(
            _registry(request), family_id, principal=principal, action=action
        )
    except FamilyError as e:
        return _fail(e)


# ---------------------------------------------------------------- 미성년 정책 (F08-05)


@router.patch("/family/groups/{family_id}/members/{member_id}/minor-policy")
def set_family_minor_policy(family_id: str, member_id: str, body: MinorPolicyIn, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_ext.set_minor_policy(
            _registry(request),
            family_id,
            member_id,
            principal=principal,
            birth_year=body.birth_year,
            is_minor=body.is_minor,
            guardian_member_id=body.guardian_member_id,
        )
    except FamilyError as e:
        return _fail(e)


# ---------------------------------------------------------------- 일정·만료 통합 알림 (F08-03)


def _requester_store(request: Request, sid: str | None):
    sessions = _sessions(request)
    if sessions is None or not sid:
        return None
    return sessions.store_for_session_id(sid)


@router.get("/family/groups/{family_id}/alerts")
def get_family_alerts(family_id: str, request: Request, as_of: date | None = None):
    principal, sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_ext.refresh_family_alerts(
            _registry(request),
            family_id,
            principal=principal,
            sessions=_sessions(request),
            requester_store=_requester_store(request, sid),
            as_of=as_of,
        )
    except FamilyError as e:
        return _fail(e)


@router.post("/family/groups/{family_id}/alerts/refresh")
def refresh_family_alerts(family_id: str, request: Request, as_of: date | None = None):
    return get_family_alerts(family_id, request, as_of)


# ---------------------------------------------------------------- 가족 통합 최적화 (F08-07)


@router.get("/family/groups/{family_id}/optimization")
def get_family_optimization(family_id: str, request: Request, as_of: date | None = None):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    try:
        return family_ext.family_optimization(
            _registry(request),
            family_id,
            principal=principal,
            sessions=_sessions(request),
            as_of=as_of,
        )
    except FamilyError as e:
        return _fail(e)


# ---------------------------------------------------------------- 가족 결제·이용 귀속 (F08-02)


def _payment_gate() -> dict[str, Any]:
    """가족 구독 연결 버튼 게이트에 쓰는 결제 연결 상태(읽기 전용)."""
    settings = get_settings()
    readiness = provider_readiness(settings)
    return {
        "payment_connected": bool(readiness["provider_configured"]),
        "payment_test_mode": bool(getattr(settings, "payment_test_mode", False)),
        "billing_provider": str(readiness["billing_provider"]),
        "missing_env": list(readiness.get("missing_env") or []),
    }


@router.post("/family/groups/{family_id}/billing", status_code=201)
@router.post("/family/groups/{family_id}/subscription")
def attach_family_subscription(family_id: str, body: FamilyBillingIn, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    gate = _payment_gate()
    if not (gate["payment_connected"] or gate["payment_test_mode"]):
        return _err(
            503,
            "payment_provider_not_configured",
            "실제 결제(PG)가 연결되기 전에는 가족 구독을 연결할 수 없어요",
            payment_connected=False,
            billing_provider=gate["billing_provider"],
            missing_env=gate["missing_env"],
        )
    try:
        return family_ext.attach_family_billing(
            _registry(request),
            family_id,
            principal=principal,
            billing_reg=getattr(request.app.state, "billing_registry", None),
            subscription_id=body.subscription_id,
        )
    except FamilyError as e:
        return _fail(e)


@router.get("/family/groups/{family_id}/billing")
def get_family_billing(family_id: str, request: Request):
    principal, _sid = _who(request)
    if principal is None:
        return _err(401, "session_required", NO_SESSION)
    gate = _payment_gate()
    try:
        return family_ext.family_billing_summary(
            _registry(request),
            family_id,
            principal=principal,
            billing_reg=getattr(request.app.state, "billing_registry", None),
            payment_connected=gate["payment_connected"],
            payment_test_mode=gate["payment_test_mode"],
            billing_provider=gate["billing_provider"],
            missing_env=gate["missing_env"],
        )
    except FamilyError as e:
        return _fail(e)
