"""가족 이용권 공유 — 그룹·초대·별칭·동의 공유·권한 변경·즉시 철회 (F08).

ACL 원칙
- 모든 가족 동작은 ``family_id + 활성 구성원 + 공유 동의 범위(scope)`` 3중 검증을 한다.
- 다른 가족 그룹·타인의 공유 자원에 접근하면 **403**, 아예 없는 자원만 404.
- 공유 scope는 화이트리스트만 허용하며 결제·카드·계좌·증빙·차용·요청서·조항은
  scope로 넣을 수 없고 응답에도 나가지 않는다(미동의 항목 0건).
- 공유 철회와 구성원 제거는 **즉시** 적용된다. 철회 직후 같은 공유의 조회·사용 기록은 403.
- 초대 토큰은 추측 불가(``secrets.token_urlsafe``)·1회용·만료(기본 7일)다.

저장
- 가족 레코드는 ``FamilyRegistry``(메모리 또는 PG ``family_store``)에만 둔다.
- 이용권 원본은 소유자 세션 저장소에 있고, 공유 조회 때마다 소유자 세션에서 살아 있는
  이용권을 읽어 동의한 항목만 투영한다(원본 복제 저장 안 함).
- 응답에는 ``principal``·세션 ID 같은 내부 식별자를 넣지 않는다(구성원 ID·별칭만).
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any

from app.approval.store import now
from app.p0b import prevention
from app.passes import registration as pass_registration
from app.schemas import UsageRecordIn
from app.v15.common import KST

# ---------------------------------------------------------------- 상수

INVITE_TTL_DAYS = 7
MAX_INVITE_TTL_DAYS = 30

READ_ONLY = "read_only"
READ_USAGE = "read_usage"
PERMISSIONS = (READ_ONLY, READ_USAGE)

# 공유할 수 있는 항목(화이트리스트). scope 이름 → 이용권에서 투영할 필드.
SCOPE_FIELDS: dict[str, tuple[str, ...]] = {
    "business_name": ("business_name", "branch"),
    "product_name": ("product_name",),
    "expires_on": ("expires_on",),
    "remaining_sessions": ("remaining_sessions",),
    "used_sessions": ("used_sessions",),
    "last_used_on": ("last_used_on",),
}
ALLOWED_SCOPES = tuple(SCOPE_FIELDS)
DEFAULT_SCOPES = ("business_name", "product_name", "expires_on", "remaining_sessions")

# 절대 공유하지 않는 항목(안내용). scope로 보내면 422.
NEVER_SHARED = (
    "price",
    "payment",
    "card",
    "account",
    "bank",
    "evidence",
    "clause",
    "clauses",
    "loan",
    "draft",
    "resolution",
    "member",
)

COLLECTION_GROUP = "group"
COLLECTION_MEMBER = "member"
COLLECTION_INVITE = "invite"
COLLECTION_SHARE = "share"
COLLECTION_AUDIT = "audit"
COLLECTION_BILLING = "billing"

# 가족 구성원 나이 구분(성인 19세 이상). 생일 전체가 아닌 출생연도만 저장한다.
MINOR_AGE_LIMIT = 19
ACTION_MINOR_POLICY_SET = "family_minor_policy_set"

ACTION_CREATED = "family_created"
ACTION_INVITE_CREATED = "family_invite_created"
ACTION_INVITED_ACCEPTED = "family_invite_accepted"
ACTION_ALIAS_UPDATED = "family_alias_updated"
ACTION_MEMBER_REMOVED = "family_member_removed"
ACTION_SHARE_CREATED = "family_share_created"
ACTION_SHARE_UPDATED = "family_share_updated"
ACTION_USAGE_RECORDED = "family_usage_recorded"
ACTION_ACCESS_REVOKED = "family_access_revoked"
ACTION_GROUP_DISSOLVED = "family_group_dissolved"

STATUS_ACTIVE = "active"
STATUS_REMOVED = "removed"
STATUS_REVOKED = "revoked"
STATUS_ACCEPTED = "accepted"
STATUS_EXPIRED = "expired"

# 계정 삭제 시 남기는 값. 원래 principal(user:<id>)과 연결을 끊는다.
ANONYMIZED_PRINCIPAL = "deleted:account"
REVOKE_REASON_ACCOUNT_DELETED = "account_deleted"
REVOKE_REASON_GROUP_DISSOLVED = "group_dissolved"
# 가족 감사 로그 보관 기간(02 초안 §6 제안, 법무 검토 전). 지나면 지운다 (S-10).
AUDIT_RETENTION_DAYS = 365
STATUS_REVOKED_INVITE = "revoked"


class FamilyError(Exception):
    """의도한 거절 (HTTP 상태 + 화면 분기용 code + detail + extra)."""

    def __init__(
        self, status: int, code: str, detail: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


# ---------------------------------------------------------------- 도우미


def _iso(moment: datetime | None = None) -> str:
    return (moment or now()).astimezone(KST).isoformat()


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=KST)
    return parsed.astimezone(KST)


def _new_id(prefix: str, nbytes: int = 9) -> str:
    """추측할 수 없는 ID (family/share/member/invite/audit)."""
    return f"{prefix}-{secrets.token_urlsafe(nbytes)}"


def _normalize_scopes(scopes: list[str] | None) -> list[str]:
    if scopes is None:
        return list(DEFAULT_SCOPES)
    if not isinstance(scopes, list):
        raise FamilyError(422, "invalid_scope", "공유 항목(scopes)은 목록이어야 해요")
    cleaned: list[str] = []
    for raw in scopes:
        scope = str(raw).strip()
        if scope in cleaned:
            continue
        if scope not in SCOPE_FIELDS:
            lowered = scope.lower()
            hint = next((w for w in NEVER_SHARED if w in lowered), None)
            allowed_text = ", ".join(ALLOWED_SCOPES)
            detail = (
                f"'{scope}' 항목은 가족에게 공유할 수 없어요. 공유 가능: {allowed_text}"
                if hint
                else f"알 수 없는 공유 항목이에요: {scope}. 공유 가능: {allowed_text}"
            )
            raise FamilyError(
                422,
                "invalid_scope",
                detail,
                {"allowed_scopes": list(ALLOWED_SCOPES), "never_shared": list(NEVER_SHARED)},
            )
        cleaned.append(scope)
    if not cleaned:
        raise FamilyError(
            422,
            "invalid_scope",
            "최소 1개 이상의 공유 항목을 골라 주세요",
            {"allowed_scopes": list(ALLOWED_SCOPES)},
        )
    return cleaned


def _normalize_permission(permission: str | None) -> str:
    value = (permission or READ_ONLY).strip()
    if value not in PERMISSIONS:
        raise FamilyError(
            422,
            "invalid_permission",
            f"권한은 {READ_ONLY}(읽기 전용) 또는 {READ_USAGE}(사용 기록 가능)만 가능해요",
            {"allowed": list(PERMISSIONS)},
        )
    return value


def _clean_text(value: str | None, *, field: str, max_len: int, required: bool) -> str | None:
    if value is None:
        if required:
            raise FamilyError(422, "invalid_input", f"{field}은(는) 비울 수 없어요")
        return None
    text = str(value).strip()
    if not text:
        if required:
            raise FamilyError(422, "invalid_input", f"{field}은(는) 비울 수 없어요")
        return None
    if len(text) > max_len:
        raise FamilyError(422, "invalid_input", f"{field}은(는) {max_len}자 이하여야 해요")
    return text


def _audit(
    reg,
    family_id: str,
    *,
    actor: str,
    action: str,
    target_type: str | None = None,
    target_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body = {
        "audit_id": _new_id("aud"),
        "family_id": family_id,
        "actor": actor,
        "action": action,
        "target_type": target_type,
        "target_id": target_id,
        "detail": detail or {},
        "at": _iso(),
    }
    reg.put(COLLECTION_AUDIT, body["audit_id"], body)
    return body


def _active_members(reg, family_id: str) -> list[dict[str, Any]]:
    return [
        m
        for m in reg.list_where(COLLECTION_MEMBER, family_id=family_id)
        if m.get("status") == STATUS_ACTIVE
    ]


def _member_for_principal(reg, family_id: str, principal: str) -> dict[str, Any] | None:
    for m in _active_members(reg, family_id):
        if m.get("principal") == principal:
            return m
    return None


def _require_group(reg, family_id: str) -> dict[str, Any]:
    group = reg.get(COLLECTION_GROUP, family_id)
    if group is None:
        raise FamilyError(404, "family_not_found", "가족 그룹을 찾을 수 없어요")
    return group


def _require_member(reg, family_id: str, principal: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """가족 그룹과 요청자의 활성 구성원 자격. 구성원이 아니면 403 (격리)."""
    group = _require_group(reg, family_id)
    member = _member_for_principal(reg, family_id, principal)
    if member is None:
        raise FamilyError(403, "forbidden", "이 가족 그룹에 접근할 권한이 없어요")
    return group, member


def _member_in_family(reg, family_id: str, member_id: str) -> dict[str, Any] | None:
    """같은 가족의 구성원(비활성 포함)만 돌려준다. 다른 가족의 구성원이면 403."""
    hit = None
    for m in reg.list_where(COLLECTION_MEMBER, family_id=family_id):
        if m.get("member_id") == member_id:
            hit = m
            break
    if hit is not None:
        return hit
    # 다른 가족에 존재하는 member_id → 격리를 위해 403
    for m in reg.list(COLLECTION_MEMBER):
        if m.get("member_id") == member_id:
            raise FamilyError(403, "forbidden", "다른 가족의 구성원에는 접근할 수 없어요")
    raise FamilyError(404, "member_not_found", "가족 구성원을 찾을 수 없어요")


def _member_view(member: dict[str, Any]) -> dict[str, Any]:
    return {
        "member_id": member["member_id"],
        "family_id": member["family_id"],
        "alias": member.get("alias"),
        "relationship": member.get("relationship"),
        "role": member.get("role"),
        "status": member.get("status"),
        "joined_at": member.get("joined_at"),
        "updated_at": member.get("updated_at"),
        "removed_at": member.get("removed_at"),
        "is_minor": bool(member.get("is_minor")),
        "birth_year": member.get("birth_year"),
        "guardian_member_id": member.get("guardian_member_id"),
        "guardian_consent": bool(member.get("guardian_consent")),
        "guardian_consent_at": member.get("guardian_consent_at"),
    }


def compute_is_minor(birth_year: int | None, *, today_year: int | None = None) -> bool:
    """출생연도만으로 미성년 여부를 판정한다(19세 미만). 값이 없으면 성인으로 본다."""
    if birth_year is None:
        return False
    year = today_year or now().astimezone(KST).year
    if birth_year < 1900 or birth_year > year:
        raise FamilyError(422, "invalid_birth_year", "출생연도를 확인해 주세요")
    return (year - int(birth_year)) < MINOR_AGE_LIMIT


def _share_summary(share: dict[str, Any]) -> dict[str, Any]:
    return {
        "share_id": share["share_id"],
        "family_id": share["family_id"],
        "pass_id": share["pass_id"],
        "owner_member_id": share.get("owner_member_id"),
        "member_id": share["member_id"],
        "permission": share["permission"],
        "scopes": list(share.get("scopes") or []),
        "status": share["status"],
        "version": int(share.get("version") or 1),
        "created_at": share.get("created_at"),
        "updated_at": share.get("updated_at"),
        "revoked_at": share.get("revoked_at"),
        "can_record_usage": share["permission"] == READ_USAGE and share["status"] == STATUS_ACTIVE,
        "guardian_consent": bool(share.get("guardian_consent")),
        "guardian_consent_at": share.get("guardian_consent_at"),
    }


def _group_view(reg, group: dict[str, Any], me: dict[str, Any]) -> dict[str, Any]:
    members = sorted(
        _active_members(reg, group["family_id"]), key=lambda m: m.get("joined_at") or ""
    )
    return {
        "family_id": group["family_id"],
        "name": group.get("name"),
        "role": me.get("role"),
        "my_member_id": me["member_id"],
        "my_alias": me.get("alias"),
        "owner_member_id": group.get("owner_member_id"),
        "created_at": group.get("created_at"),
        "updated_at": group.get("updated_at"),
        "member_count": len(members),
        "members": [_member_view(m) for m in members],
    }


def _project_pass(p, scopes: list[str]) -> dict[str, Any]:
    """이용권에서 동의한 scope 항목만 투영한다. 동의 안 한 필드는 key 자체가 없다."""
    out: dict[str, Any] = {}
    for scope in scopes:
        if scope == "business_name":
            out["business_name"] = p.business.name
            out["branch"] = p.business.branch
        elif scope == "product_name":
            out["product_name"] = p.contract.product_name
        elif scope == "expires_on":
            out["expires_on"] = p.contract.expires_on.isoformat() if p.contract.expires_on else None
        elif scope == "remaining_sessions":
            out["remaining_sessions"] = pass_registration.remaining_sessions(p)
        elif scope == "used_sessions":
            out["used_sessions"] = p.usage.used_sessions
        elif scope == "last_used_on":
            out["last_used_on"] = p.usage.last_used_on.isoformat() if p.usage.last_used_on else None
    return out


# ---------------------------------------------------------------- 그룹·구성원


def create_group(
    reg,
    *,
    principal: str,
    name: str,
    alias: str | None = None,
    relationship: str | None = None,
    birth_year: int | None = None,
) -> dict[str, Any]:
    clean_name = _clean_text(name, field="가족 이름", max_len=60, required=True)
    clean_alias = _clean_text(alias, field="별칭", max_len=30, required=False)
    clean_rel = _clean_text(relationship, field="관계", max_len=20, required=False)
    is_minor = compute_is_minor(birth_year)
    if is_minor:
        raise FamilyError(
            403,
            "minor_cannot_own_family",
            "미성년 구성원은 가족 대표가 될 수 없어요. 성인 법정대리인이 대표로 만들어 주세요",
        )
    family_id = _new_id("fam")
    member_id = _new_id("mem")
    at = _iso()
    group = {
        "family_id": family_id,
        "name": clean_name,
        "owner_principal": principal,
        "owner_member_id": member_id,
        "created_at": at,
        "updated_at": at,
    }
    owner = {
        "member_id": member_id,
        "family_id": family_id,
        "principal": principal,
        "role": "owner",
        "alias": clean_alias,
        "relationship": clean_rel,
        "status": STATUS_ACTIVE,
        "joined_at": at,
        "updated_at": at,
        "removed_at": None,
        "is_minor": False,
        "birth_year": birth_year,
        "guardian_member_id": None,
        "guardian_consent": False,
        "guardian_consent_at": None,
    }
    reg.put(COLLECTION_GROUP, family_id, group)
    reg.put(COLLECTION_MEMBER, member_id, owner)
    _audit(
        reg,
        family_id,
        actor=principal,
        action=ACTION_CREATED,
        target_type="family",
        target_id=family_id,
        detail={"name": clean_name},
    )
    return _group_view(reg, group, owner)


def list_groups(reg, *, principal: str) -> dict[str, Any]:
    groups: list[dict[str, Any]] = []
    for group in reg.list(COLLECTION_GROUP):
        me = _member_for_principal(reg, group["family_id"], principal)
        if me is not None:
            groups.append(_group_view(reg, group, me))
    return {"count": len(groups), "groups": groups}


def group_overview(reg, family_id: str, *, principal: str) -> dict[str, Any]:
    group, me = _require_member(reg, family_id, principal)
    view = _group_view(reg, group, me)
    view["shares"] = _visible_shares(reg, family_id, me, principal)
    return view


def create_invite(
    reg, family_id: str, *, principal: str, expires_in_days: int = INVITE_TTL_DAYS
) -> dict[str, Any]:
    _group, me = _require_member(reg, family_id, principal)
    if me.get("role") != "owner":
        raise FamilyError(403, "forbidden", "가족 대표만 초대할 수 있어요")
    days = int(expires_in_days)
    if days < 1 or days > MAX_INVITE_TTL_DAYS:
        raise FamilyError(
            422, "invalid_expiry", f"초대 유효기간은 1~{MAX_INVITE_TTL_DAYS}일이어야 해요"
        )
    token = secrets.token_urlsafe(24)
    invite_id = _new_id("inv")
    created = now().astimezone(KST)
    expires = created + timedelta(days=days)
    body = {
        "invite_id": invite_id,
        "token": token,
        "family_id": family_id,
        "created_by": principal,
        "created_at": created.isoformat(),
        "expires_at": expires.isoformat(),
        "ttl_days": days,
        "max_uses": 1,
        "used_count": 0,
        "status": STATUS_ACTIVE,
        "accepted_by": None,
        "accepted_at": None,
    }
    reg.put(COLLECTION_INVITE, token, body)
    _audit(
        reg,
        family_id,
        actor=principal,
        action=ACTION_INVITE_CREATED,
        target_type="invite",
        target_id=invite_id,
        detail={"expires_at": body["expires_at"], "ttl_days": days},
    )
    return {
        "invite_id": invite_id,
        "token": token,
        "family_id": family_id,
        "created_at": body["created_at"],
        "expires_at": body["expires_at"],
        "ttl_days": days,
        "one_time": True,
        "max_uses": 1,
        "status": STATUS_ACTIVE,
        "path": f"/api/family/invites/{token}/accept",
    }


def list_invites(reg, family_id: str, *, principal: str) -> dict[str, Any]:
    _group, me = _require_member(reg, family_id, principal)
    if me.get("role") != "owner":
        raise FamilyError(403, "forbidden", "가족 대표만 초대 목록을 볼 수 있어요")
    rows = sorted(
        reg.list_where(COLLECTION_INVITE, family_id=family_id),
        key=lambda r: r.get("created_at") or "",
    )
    out = []
    for inv in rows:
        status = _invite_status(inv)
        out.append(
            {
                "invite_id": inv["invite_id"],
                "token": inv["token"],
                "status": status,
                "created_at": inv.get("created_at"),
                "expires_at": inv.get("expires_at"),
                "ttl_days": inv.get("ttl_days"),
                "used_count": int(inv.get("used_count") or 0),
                "accepted_at": inv.get("accepted_at"),
            }
        )
    return {"family_id": family_id, "count": len(out), "invites": out}


def _invite_status(invite: dict[str, Any]) -> str:
    if invite.get("status") == STATUS_ACTIVE:
        expires = _parse_dt(invite.get("expires_at"))
        if expires is not None and now() >= expires:
            return STATUS_EXPIRED
    return str(invite.get("status") or STATUS_ACTIVE)


def accept_invite(
    reg,
    token: str,
    *,
    principal: str,
    alias: str | None = None,
    relationship: str | None = None,
    birth_year: int | None = None,
) -> dict[str, Any]:
    invite = reg.get(COLLECTION_INVITE, token)
    if invite is None:
        raise FamilyError(404, "invite_not_found", "초대를 찾을 수 없어요")
    if invite.get("status") == STATUS_ACCEPTED:
        raise FamilyError(409, "invite_already_used", "이미 사용한 초대예요")
    expires = _parse_dt(invite.get("expires_at"))
    if invite.get("status") == STATUS_EXPIRED or (expires is not None and now() >= expires):
        if invite.get("status") == STATUS_ACTIVE:
            invite["status"] = STATUS_EXPIRED
            reg.put(COLLECTION_INVITE, token, invite)
        raise FamilyError(410, "invite_expired", "초대 링크가 만료됐어요. 새 초대를 받아 주세요")
    if invite.get("status") != STATUS_ACTIVE:
        raise FamilyError(410, "invite_expired", "더 이상 쓸 수 없는 초대예요")
    family_id = invite["family_id"]
    group = reg.get(COLLECTION_GROUP, family_id)
    if group is None:
        raise FamilyError(404, "family_not_found", "가족 그룹을 찾을 수 없어요")
    if _member_for_principal(reg, family_id, principal) is not None:
        raise FamilyError(409, "already_member", "이미 이 가족의 구성원이에요")
    clean_alias = _clean_text(alias, field="별칭", max_len=30, required=False)
    clean_rel = _clean_text(relationship, field="관계", max_len=20, required=False)
    is_minor = compute_is_minor(birth_year)
    at = _iso()
    member = {
        "member_id": _new_id("mem"),
        "family_id": family_id,
        "principal": principal,
        "role": "member",
        "alias": clean_alias,
        "relationship": clean_rel,
        "status": STATUS_ACTIVE,
        "joined_at": at,
        "updated_at": at,
        "removed_at": None,
        "is_minor": is_minor,
        "birth_year": birth_year,
        # 미성년 구성원의 법정대리인 동의는 가족 대표(성인)가 한다
        "guardian_member_id": group.get("owner_member_id") if is_minor else None,
        "guardian_consent": False,
        "guardian_consent_at": None,
    }
    reg.put(COLLECTION_MEMBER, member["member_id"], member)
    invite.update(
        status=STATUS_ACCEPTED,
        used_count=1,
        accepted_by=principal,
        accepted_at=at,
    )
    reg.put(COLLECTION_INVITE, token, invite)
    _audit(
        reg,
        family_id,
        actor=principal,
        action=ACTION_INVITED_ACCEPTED,
        target_type="member",
        target_id=member["member_id"],
        detail={"invite_id": invite.get("invite_id")},
    )
    return {
        "family_id": family_id,
        "member_id": member["member_id"],
        "alias": member["alias"],
        "role": member["role"],
        "joined_at": at,
        "is_minor": is_minor,
        "birth_year": birth_year,
        "guardian_member_id": member.get("guardian_member_id"),
        "guardian_consent_required": is_minor,
        "family": _group_view(reg, group, member),
    }


def update_alias(
    reg,
    family_id: str,
    member_id: str,
    *,
    principal: str,
    alias: str,
    relationship: str | None = None,
) -> dict[str, Any]:
    _group, me = _require_member(reg, family_id, principal)
    target = _member_in_family(reg, family_id, member_id)
    if target.get("status") != STATUS_ACTIVE:
        raise FamilyError(409, "member_removed", "이미 제거된 구성원이에요")
    is_self = target.get("principal") == principal and me["member_id"] == target["member_id"]
    if not is_self and me.get("role") != "owner":
        raise FamilyError(403, "forbidden", "본인 별칭이나 가족 대표만 별칭을 바꿀 수 있어요")
    clean_alias = _clean_text(alias, field="별칭", max_len=30, required=True)
    clean_rel = _clean_text(relationship, field="관계", max_len=20, required=False)
    before = {"alias": target.get("alias"), "relationship": target.get("relationship")}
    target["alias"] = clean_alias
    if clean_rel is not None:
        target["relationship"] = clean_rel
    target["updated_at"] = _iso()
    reg.put(COLLECTION_MEMBER, member_id, target)
    _audit(
        reg,
        family_id,
        actor=principal,
        action=ACTION_ALIAS_UPDATED,
        target_type="member",
        target_id=member_id,
        detail={
            "before": before,
            "after": {"alias": clean_alias, "relationship": target.get("relationship")},
        },
    )
    return _member_view(target)


def _revoke_share_record(reg, share: dict[str, Any], *, actor: str, reason: str) -> dict[str, Any]:
    """활성 공유 1건을 즉시 철회하고 감사 로그를 정확히 1건 남긴다."""
    share["status"] = STATUS_REVOKED
    share["revoked_at"] = _iso()
    share["revoked_by"] = actor
    share["revoked_reason"] = reason
    share["version"] = int(share.get("version") or 1) + 1
    share["updated_at"] = share["revoked_at"]
    reg.put(COLLECTION_SHARE, share["share_id"], share)
    _audit(
        reg,
        share["family_id"],
        actor=actor,
        action=ACTION_ACCESS_REVOKED,
        target_type="share",
        target_id=share["share_id"],
        detail={
            "pass_id": share["pass_id"],
            "member_id": share["member_id"],
            "reason": reason,
            "effective": "immediate",
        },
    )
    return share


def remove_member(reg, family_id: str, member_id: str, *, principal: str) -> dict[str, Any]:
    _group, me = _require_member(reg, family_id, principal)
    target = _member_in_family(reg, family_id, member_id)
    if target.get("status") != STATUS_ACTIVE:
        raise FamilyError(409, "member_removed", "이미 제거된 구성원이에요")
    if target.get("role") == "owner":
        raise FamilyError(409, "owner_cannot_be_removed", "가족 대표는 제거할 수 없어요")
    is_self = target.get("principal") == principal and me["member_id"] == target["member_id"]
    if not is_self and me.get("role") != "owner":
        raise FamilyError(403, "forbidden", "본인 또는 가족 대표만 구성원을 제거할 수 있어요")
    at = _iso()
    target["status"] = STATUS_REMOVED
    target["removed_at"] = at
    target["updated_at"] = at
    reg.put(COLLECTION_MEMBER, member_id, target)
    revoked_ids: list[str] = []
    for share in reg.list_where(COLLECTION_SHARE, family_id=family_id):
        if share.get("status") != STATUS_ACTIVE:
            continue
        involves = share.get("member_id") == member_id or share.get(
            "owner_principal"
        ) == target.get("principal")
        if involves:
            _revoke_share_record(reg, share, actor=principal, reason="member_removed")
            revoked_ids.append(share["share_id"])
    _audit(
        reg,
        family_id,
        actor=principal,
        action=ACTION_MEMBER_REMOVED,
        target_type="member",
        target_id=member_id,
        detail={"revoked_share_ids": revoked_ids},
    )
    return {
        "member_id": member_id,
        "removed": True,
        "removed_at": at,
        "revoked_share_ids": revoked_ids,
        "effective": "immediate",
    }


def dissolve_group(reg, family_id: str, *, principal: str) -> dict[str, Any]:
    """가족 대표가 계정은 유지한 채 가족 그룹만 해체한다 (S-11).

    - 대표만 할 수 있다(그 밖은 403). 계정·다른 가족 그룹은 건드리지 않는다.
    - 진행 중 공유는 모두 즉시 철회하고, 초대 토큰은 지운다.
    - 구성원 레코드는 제거 상태로 바꾸고 별칭·관계·principal 연결을 지운다.
    - 감사 로그는 지우지 않고 자유 입력(가족 이름·별칭·관계)과 actor만 익명화한다.
      보관 기간(AUDIT_RETENTION_DAYS)이 지나면 purge_expired_audits가 지운다.
    """
    group, me = _require_member(reg, family_id, principal)
    if me.get("role") != "owner":
        raise FamilyError(403, "forbidden", "가족 대표만 가족 그룹을 해체할 수 있어요")
    at = _iso()
    revoked_ids: list[str] = []
    for share in reg.list_where(COLLECTION_SHARE, family_id=family_id):
        if share.get("status") == STATUS_ACTIVE:
            _revoke_share_record(reg, share, actor=principal, reason=REVOKE_REASON_GROUP_DISSOLVED)
            revoked_ids.append(share["share_id"])
        current = reg.get(COLLECTION_SHARE, share["share_id"]) or share
        current["owner_principal"] = None
        current["member_principal"] = None
        current["owner_session_id"] = None
        current["anonymized_at"] = at
        reg.put(COLLECTION_SHARE, current["share_id"], current)

    invites_removed = 0
    for invite in reg.list_where(COLLECTION_INVITE, family_id=family_id):
        token = str(invite.get("token") or "")
        if token and reg.delete(COLLECTION_INVITE, token):
            invites_removed += 1

    members_removed = 0
    for member in reg.list_where(COLLECTION_MEMBER, family_id=family_id):
        if member.get("status") in (STATUS_ACTIVE, None):
            members_removed += 1
        member["status"] = STATUS_REMOVED
        member["removed_at"] = member.get("removed_at") or at
        member["updated_at"] = at
        member["principal"] = ANONYMIZED_PRINCIPAL
        member["alias"] = None
        member["relationship"] = None
        member["guardian_consent"] = False
        member["guardian_consent_at"] = None
        member["anonymized_at"] = at
        reg.put(COLLECTION_MEMBER, member["member_id"], member)

    _audit(
        reg,
        family_id,
        actor=principal,
        action=ACTION_GROUP_DISSOLVED,
        target_type="family",
        target_id=family_id,
        detail={
            "revoked_share_ids": revoked_ids,
            "invites_removed": invites_removed,
            "members_removed": members_removed,
        },
    )

    audits_scrubbed = 0
    for audit in reg.list_where(COLLECTION_AUDIT, family_id=family_id):
        detail = audit.get("detail") if isinstance(audit.get("detail"), dict) else {}
        cleaned = _scrub_audit_detail(detail)
        changed = False
        if audit.get("actor") != ANONYMIZED_PRINCIPAL:
            audit["actor"] = ANONYMIZED_PRINCIPAL
            changed = True
        if cleaned != detail:
            audit["detail"] = cleaned
            changed = True
        if changed:
            reg.put(COLLECTION_AUDIT, audit["audit_id"], audit)
            audits_scrubbed += 1

    dissolved = reg.delete(COLLECTION_GROUP, family_id)
    return {
        "family_id": family_id,
        "name": group.get("name"),
        "dissolved": bool(dissolved),
        "dissolved_at": at,
        "revoked_share_ids": revoked_ids,
        "invites_removed": invites_removed,
        "members_removed": members_removed,
        "audits_scrubbed": audits_scrubbed,
        "account_deleted": False,
        "effective": "immediate",
        "note": (
            "가족 그룹을 해체했어요. 공유와 초대 링크는 바로 닫혔고, 계정은 그대로 남아요. "
            "이미 본 내용은 되돌릴 수 없어요."
        ),
    }


# ---------------------------------------------------------------- 공유


def create_share(
    reg,
    family_id: str,
    *,
    principal: str,
    session_id: str,
    store,
    pass_id: str,
    member_id: str,
    permission: str | None = READ_ONLY,
    scopes: list[str] | None = None,
    guardian_consent: bool = False,
) -> dict[str, Any]:
    _group, me = _require_member(reg, family_id, principal)
    target = _member_in_family(reg, family_id, member_id)
    if target.get("status") != STATUS_ACTIVE:
        raise FamilyError(409, "member_removed", "이미 제거된 구성원에게는 공유할 수 없어요")
    if target.get("principal") == principal:
        raise FamilyError(422, "cannot_share_to_self", "본인에게는 공유할 수 없어요")
    perm = _normalize_permission(permission)
    scope_list = _normalize_scopes(scopes)
    is_minor = bool(target.get("is_minor"))
    if is_minor:
        if me.get("role") != "owner" or me.get("member_id") != target.get("guardian_member_id"):
            raise FamilyError(
                403,
                "guardian_only",
                "미성년 구성원의 이용권 공유는 법정대리인(가족 대표)만 할 수 있어요",
            )
        if guardian_consent is not True:
            raise FamilyError(
                422,
                "guardian_consent_required",
                "미성년 구성원과 공유하려면 법정대리인 동의(guardian_consent=true)가 필요해요",
            )
        if perm != READ_ONLY:
            raise FamilyError(
                422,
                "minor_usage_not_allowed",
                "미성년 구성원에게는 읽기 전용 공유만 열어 줄 수 있어요",
            )
    # 소유자 세션 저장소에 있는 이용권만 공유할 수 있다(타인의 이용권은 여기 없다 → 404).
    p = store.get_pass(pass_id)
    if p is None:
        raise FamilyError(404, "pass_not_found", f"공유할 이용권을 찾을 수 없어요: {pass_id}")
    for existing in reg.list_where(COLLECTION_SHARE, family_id=family_id):
        if (
            existing.get("status") == STATUS_ACTIVE
            and existing.get("pass_id") == pass_id
            and existing.get("member_id") == member_id
        ):
            raise FamilyError(
                409,
                "share_already_exists",
                "이미 같은 이용권을 이 구성원에게 공유하고 있어요. 권한은 PATCH로 바꿔 주세요",
                {"share_id": existing["share_id"]},
            )
    at = _iso()
    share = {
        "share_id": _new_id("shr", 12),
        "family_id": family_id,
        "pass_id": pass_id,
        "owner_principal": principal,
        "owner_session_id": session_id,
        "owner_member_id": me["member_id"],
        "member_id": member_id,
        "member_principal": target.get("principal"),
        "permission": perm,
        "scopes": scope_list,
        "status": STATUS_ACTIVE,
        "version": 1,
        "created_at": at,
        "updated_at": at,
        "revoked_at": None,
        "guardian_consent": bool(guardian_consent) if is_minor else False,
        "guardian_consent_at": at if is_minor else None,
    }
    reg.put(COLLECTION_SHARE, share["share_id"], share)
    if is_minor:
        target["guardian_consent"] = True
        target["guardian_consent_at"] = at
        target["updated_at"] = at
        reg.put(COLLECTION_MEMBER, member_id, target)
    _audit(
        reg,
        family_id,
        actor=principal,
        action=ACTION_SHARE_CREATED,
        target_type="share",
        target_id=share["share_id"],
        detail={
            "pass_id": pass_id,
            "member_id": member_id,
            "permission": perm,
            "scopes": scope_list,
        },
    )
    return {
        **_share_summary(share),
        "read_only": perm == READ_ONLY,
        "note": "동의한 항목만 공유돼요. 결제·카드·계좌·증빙·차용·요청서는 공유하지 않아요.",
    }


def _visible_shares(
    reg, family_id: str, me: dict[str, Any], principal: str
) -> list[dict[str, Any]]:
    rows = sorted(
        reg.list_where(COLLECTION_SHARE, family_id=family_id),
        key=lambda s: s.get("created_at") or "",
    )
    out: list[dict[str, Any]] = []
    for share in rows:
        if me.get("role") == "owner" or share.get("owner_principal") == principal:
            out.append(_share_summary(share))
        elif share.get("member_principal") == principal and share.get("member_id") == me.get(
            "member_id"
        ):
            out.append(_share_summary(share))
    return out


def list_shares(reg, family_id: str, *, principal: str) -> dict[str, Any]:
    _group, me = _require_member(reg, family_id, principal)
    shares = _visible_shares(reg, family_id, me, principal)
    return {"family_id": family_id, "count": len(shares), "shares": shares}


def _require_share(reg, share_id: str) -> dict[str, Any]:
    share = reg.get(COLLECTION_SHARE, share_id)
    if share is None:
        raise FamilyError(404, "share_not_found", "공유를 찾을 수 없어요")
    return share


def get_shared_pass(reg, share_id: str, *, principal: str, sessions) -> dict[str, Any]:
    """동의한 항목만 투영한 공유 이용권. 철회·구성원 제거 직후에는 403."""
    share = _require_share(reg, share_id)
    if share.get("status") != STATUS_ACTIVE:
        raise FamilyError(403, "share_revoked", "철회된 공유는 볼 수 없어요")
    me = _member_for_principal(reg, share["family_id"], principal)
    if me is None:
        raise FamilyError(403, "forbidden", "이 가족 그룹에 접근할 권한이 없어요")
    is_owner = share.get("owner_principal") == principal and me["member_id"] == share.get(
        "owner_member_id"
    )
    is_recipient = share.get("member_principal") == principal and me["member_id"] == share.get(
        "member_id"
    )
    if not (is_owner or is_recipient):
        raise FamilyError(403, "forbidden", "이 공유에 접근할 권한이 없어요")
    owner_store = sessions.store_for_session_id(share.get("owner_session_id"))
    if owner_store is None:
        raise FamilyError(410, "share_unavailable", "공유한 사람의 세션을 찾을 수 없어요")
    p = owner_store.get_pass(share["pass_id"])
    if p is None:
        raise FamilyError(
            404, "pass_not_found", f"공유된 이용권을 찾을 수 없어요: {share['pass_id']}"
        )
    scopes = list(share.get("scopes") or [])
    projected = _project_pass(p, scopes)
    return {
        "share_id": share["share_id"],
        "family_id": share["family_id"],
        "pass_id": share["pass_id"],
        "permission": share["permission"],
        "scopes": scopes,
        "version": int(share.get("version") or 1),
        "status": share["status"],
        "updated_at": share.get("updated_at"),
        "read_only": share["permission"] == READ_ONLY,
        "can_record_usage": share["permission"] == READ_USAGE,
        "included_scopes": scopes,
        "excluded_note": (
            "결제 금액·카드·계좌·증빙 원문·차용·요청서·조항은 공유하지 않아요. "
            "동의하지 않은 항목은 응답에 없어요."
        ),
        "pass": projected,
        "viewer_role": "owner" if is_owner else "member",
        "as_of": _iso(),
    }


def _require_share_owner(reg, share: dict[str, Any], principal: str) -> dict[str, Any]:
    me = _member_for_principal(reg, share["family_id"], principal)
    if me is None:
        raise FamilyError(403, "forbidden", "이 가족 그룹에 접근할 권한이 없어요")
    if share.get("owner_principal") != principal or me["member_id"] != share.get("owner_member_id"):
        raise FamilyError(403, "forbidden", "공유한 사람만 이 공유를 바꿀 수 있어요")
    return me


def update_share(
    reg,
    share_id: str,
    *,
    principal: str,
    permission: str | None = None,
    scopes: list[str] | None = None,
    expected_member_id: str | None = None,
) -> dict[str, Any]:
    share = _require_share(reg, share_id)
    if share.get("status") != STATUS_ACTIVE:
        raise FamilyError(403, "share_revoked", "철회된 공유는 바꿀 수 없어요")
    _require_share_owner(reg, share, principal)
    if expected_member_id is not None and share.get("member_id") != expected_member_id:
        raise FamilyError(422, "member_share_mismatch", "그 구성원에게 공유된 항목이 아니에요")
    if permission is None and scopes is None:
        raise FamilyError(
            422, "empty_update", "바꿀 권한(permission)이나 공유 항목(scopes)을 보내 주세요"
        )
    perm = _normalize_permission(permission) if permission is not None else share["permission"]
    scope_list = (
        _normalize_scopes(scopes) if scopes is not None else list(share.get("scopes") or [])
    )
    before = {"permission": share["permission"], "scopes": list(share.get("scopes") or [])}
    share["permission"] = perm
    share["scopes"] = scope_list
    share["version"] = int(share.get("version") or 1) + 1
    share["updated_at"] = _iso()
    reg.put(COLLECTION_SHARE, share_id, share)
    _audit(
        reg,
        share["family_id"],
        actor=principal,
        action=ACTION_SHARE_UPDATED,
        target_type="share",
        target_id=share_id,
        detail={
            "before": before,
            "after": {"permission": perm, "scopes": scope_list},
        },
    )
    return {
        **_share_summary(share),
        "read_only": perm == READ_ONLY,
        "effective": "immediate",
        "note": "바뀐 권한은 다음 요청부터 바로 적용돼요.",
    }


def revoke_share(reg, share_id: str, *, principal: str) -> dict[str, Any]:
    """즉시 공유 철회. 공유한 사람 또는 받은 구성원(동의 철회)이 할 수 있다."""
    share = _require_share(reg, share_id)
    me = _member_for_principal(reg, share["family_id"], principal)
    if me is None:
        raise FamilyError(403, "forbidden", "이 가족 그룹에 접근할 권한이 없어요")
    is_owner = share.get("owner_principal") == principal and me["member_id"] == share.get(
        "owner_member_id"
    )
    is_recipient = share.get("member_principal") == principal and me["member_id"] == share.get(
        "member_id"
    )
    if not (is_owner or is_recipient):
        raise FamilyError(403, "forbidden", "이 공유를 철회할 권한이 없어요")
    if share.get("status") == STATUS_REVOKED:
        return {
            **_share_summary(share),
            "already_revoked": True,
            "effective": "immediate",
        }
    _revoke_share_record(
        reg,
        share,
        actor=principal,
        reason="owner_revoked" if is_owner else "member_consent_withdrawn",
    )
    return {
        **_share_summary(share),
        "already_revoked": False,
        "effective": "immediate",
        "note": "철회는 즉시 적용돼요. 같은 공유로 다시 접근하면 403이에요.",
    }


def record_usage_via_share(
    reg,
    share_id: str,
    *,
    principal: str,
    sessions,
    usage: dict[str, Any],
) -> dict[str, Any]:
    """'사용 기록 가능' 권한(READ_USAGE)으로 받은 구성원만 소유자 이용권 사용량을 기록한다."""
    share = _require_share(reg, share_id)
    if share.get("status") != STATUS_ACTIVE:
        raise FamilyError(403, "share_revoked", "철회된 공유로는 기록할 수 없어요")
    me = _member_for_principal(reg, share["family_id"], principal)
    if me is None:
        raise FamilyError(403, "forbidden", "이 가족 그룹에 접근할 권한이 없어요")
    is_recipient = share.get("member_principal") == principal and me["member_id"] == share.get(
        "member_id"
    )
    if not is_recipient:
        raise FamilyError(403, "forbidden", "이 공유에 사용을 기록할 권한이 없어요")
    if share.get("permission") != READ_USAGE:
        raise FamilyError(
            403,
            "read_only_share",
            "읽기 전용 공유는 사용 기록을 바꿀 수 없어요. 권한을 '사용 기록 가능'으로 바꿔야 해요",
        )
    owner_store = sessions.store_for_session_id(share.get("owner_session_id"))
    if owner_store is None:
        raise FamilyError(410, "share_unavailable", "공유한 사람의 세션을 찾을 수 없어요")
    try:
        body = UsageRecordIn.model_validate(usage or {})
    except Exception as e:  # noqa: BLE001
        raise FamilyError(422, "invalid_usage", f"사용 기록 값이 올바르지 않아요: {e}") from e
    if owner_store.get_pass(share["pass_id"]) is None:
        raise FamilyError(404, "pass_not_found", "공유된 이용권을 찾을 수 없어요")
    try:
        updated = pass_registration.record_usage(owner_store, share["pass_id"], body)
    except pass_registration.RegistrationError as e:
        raise FamilyError(e.status, e.code, e.detail, e.extra) from e
    on = body.last_used_on or body.on or now().date()
    prevention.log_usage(
        owner_store,
        share["pass_id"],
        updated.usage.used_sessions,
        on,
        via="family_share",
        share_id=share_id,
        member_id=share["member_id"],
    )
    _audit(
        reg,
        share["family_id"],
        actor=principal,
        action=ACTION_USAGE_RECORDED,
        target_type="share",
        target_id=share_id,
        detail={
            "pass_id": share["pass_id"],
            "used_sessions": updated.usage.used_sessions,
            "on": on.isoformat(),
        },
    )
    active_billing = next(
        (
            b
            for b in reg.list_where(COLLECTION_BILLING, family_id=share["family_id"])
            if b.get("status") == STATUS_ACTIVE
        ),
        None,
    )
    return {
        "share_id": share_id,
        "pass_id": share["pass_id"],
        "updated": True,
        "permission": READ_USAGE,
        "recorded_via": "family_share",
        "family_id": share["family_id"],
        "billing_attribution": (
            {
                "attributed_to": "family_subscription",
                "subscription_id": active_billing.get("subscription_id"),
                "payer_member_id": active_billing.get("payer_member_id"),
                "used_by_member_id": share["member_id"],
            }
            if active_billing
            else {
                "attributed_to": "owner_pass",
                "subscription_id": None,
                "payer_member_id": share.get("owner_member_id"),
                "used_by_member_id": share["member_id"],
            }
        ),
        "used_sessions": updated.usage.used_sessions,
        "remaining_sessions": pass_registration.remaining_sessions(updated),
        "last_used_on": (
            updated.usage.last_used_on.isoformat() if updated.usage.last_used_on else None
        ),
        "on": on.isoformat(),
    }


# ---------------------------------------------------------------- 감사·통합


def _actor_label(reg, family_id: str, principal: str | None) -> tuple[str | None, str | None]:
    if not principal:
        return None, "알 수 없음"
    for m in reg.list_where(COLLECTION_MEMBER, family_id=family_id):
        if m.get("principal") == principal:
            label = m.get("alias") or ("가족 대표" if m.get("role") == "owner" else "구성원")
            return m.get("member_id"), str(label)
    return None, "구성원"


def purge_expired_audits(
    reg, *, as_of: datetime | None = None, retention_days: int = AUDIT_RETENTION_DAYS
) -> dict[str, Any]:
    """보관 기간이 지난 가족 감사 로그를 지운다 (S-10).

    - 기준 시각에서 ``retention_days``(기본 1년)보다 오래된 ``at`` 기록을 저장소에서 삭제한다.
    - ``at``을 읽을 수 없는 기록은 지우지 않고 ``undated``로 센다(근거 없이 지우지 않음).
    """
    days = int(retention_days)
    if days < 1:
        raise ValueError("retention_days는 1 이상이어야 해요")
    reference = (as_of or now()).astimezone(KST)
    cutoff = reference - timedelta(days=days)
    examined = 0
    purged = 0
    undated = 0
    for audit in reg.list(COLLECTION_AUDIT):
        examined += 1
        at = _parse_dt(audit.get("at"))
        if at is None:
            undated += 1
            continue
        if at >= cutoff:
            continue
        audit_id = str(audit.get("audit_id") or "")
        if audit_id and reg.delete(COLLECTION_AUDIT, audit_id):
            purged += 1
    return {
        "examined": examined,
        "purged": purged,
        "undated": undated,
        "retention_days": days,
        "cutoff": cutoff.isoformat(),
        "as_of": reference.isoformat(),
    }


def list_audit(reg, family_id: str, *, principal: str, action: str | None = None) -> dict[str, Any]:
    _group, me = _require_member(reg, family_id, principal)
    rows = sorted(
        reg.list_where(COLLECTION_AUDIT, family_id=family_id), key=lambda r: r.get("at") or ""
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        if action is not None and row.get("action") != action:
            continue
        if me.get("role") != "owner" and row.get("actor") != principal:
            continue  # 구성원은 자기 행동만 본다
        member_id, label = _actor_label(reg, family_id, row.get("actor"))
        out.append(
            {
                "audit_id": row["audit_id"],
                "family_id": family_id,
                "action": row["action"],
                "actor_member_id": member_id,
                "actor_label": label,
                "target_type": row.get("target_type"),
                "target_id": row.get("target_id"),
                "detail": row.get("detail") or {},
                "at": row.get("at"),
            }
        )
    return {"family_id": family_id, "count": len(out), "entries": out}


def family_overview(reg, *, principal: str, sessions) -> dict[str, Any]:
    """내가 속한 모든 가족의 요약 + 나에게 공유된 이용권(동의 항목만)."""
    groups: list[dict[str, Any]] = []
    for group in reg.list(COLLECTION_GROUP):
        family_id = group["family_id"]
        me = _member_for_principal(reg, family_id, principal)
        if me is None:
            continue
        view = _group_view(reg, group, me)
        view["shares"] = _visible_shares(reg, family_id, me, principal)
        shared_with_me: list[dict[str, Any]] = []
        for share in reg.list_where(COLLECTION_SHARE, family_id=family_id):
            if share.get("status") != STATUS_ACTIVE:
                continue
            if (
                share.get("member_principal") != principal
                or share.get("member_id") != me["member_id"]
            ):
                continue
            try:
                shared_with_me.append(
                    get_shared_pass(reg, share["share_id"], principal=principal, sessions=sessions)
                )
            except FamilyError as e:
                shared_with_me.append(
                    {
                        "share_id": share["share_id"],
                        "pass_id": share["pass_id"],
                        "status": "unavailable",
                        "error": e.code,
                    }
                )
        view["shared_with_me"] = shared_with_me
        groups.append(view)
    return {"count": len(groups), "groups": groups, "as_of": _iso()}


def _scrub_audit_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """감사 로그 detail에서 자유 입력 개인정보(가족 이름·별칭·관계)만 지운다.

    다른 필드(pass_id·member_id·reason·scope 등)는 그대로 둔다.
    """
    out = dict(detail or {})
    out.pop("name", None)
    for key in ("before", "after"):
        value = out.get(key)
        if isinstance(value, dict):
            cleaned = {k: v for k, v in value.items() if k not in ("alias", "relationship")}
            out[key] = cleaned
    return out


def purge_principal(reg, *, principal: str) -> dict[str, Any]:
    """계정 삭제(DELETE /api/account) 때 이 principal의 가족 데이터를 정리한다.

    02_FAMILY_PRIVACY_POLICY_DRAFT.md §5.2 제안을 코드로 옮긴 것:
    - (a) 이 principal이 대표인 그룹은 해체한다(그룹 레코드 삭제 + 초대 토큰 삭제)
    - (b) 그룹 구성원 레코드는 status=removed, principal 익명화, 별칭·관계 삭제
    - (c) 연관 공유는 전부 즉시 철회하고 owner/member principal·owner_session_id를 지운다
    - 감사 로그는 지우지 않고(보존 1년 제안, 법무 검토 전) actor와 자유 입력 detail만 익명화한다
    - 다른 가족(다른 principal 데이터)은 건드리지 않는다
    """
    if not principal:
        return {
            "groups_dissolved": 0,
            "members_anonymized": 0,
            "shares_revoked": 0,
            "invites_removed": 0,
            "invites_scrubbed": 0,
            "audits_scrubbed": 0,
        }
    at = _iso()
    owned_ids = {
        g["family_id"] for g in reg.list(COLLECTION_GROUP) if g.get("owner_principal") == principal
    }
    member_rows = [m for m in reg.list(COLLECTION_MEMBER) if m.get("principal") == principal]
    affected_ids = owned_ids | {m["family_id"] for m in member_rows}
    summary = {
        "groups_dissolved": 0,
        "members_anonymized": 0,
        "shares_revoked": 0,
        "invites_removed": 0,
        "invites_scrubbed": 0,
        "audits_scrubbed": 0,
    }

    # (c) 공유 — 이 principal이 소유자이거나 수신자인 것, 그리고 해체되는 그룹의 모든 공유
    for share in reg.list(COLLECTION_SHARE):
        dissolved = share.get("family_id") in owned_ids
        involved = (
            dissolved
            or share.get("owner_principal") == principal
            or share.get("member_principal") == principal
        )
        if not involved:
            continue
        changed = False
        if share.get("status") == STATUS_ACTIVE:
            share["status"] = STATUS_REVOKED
            share["revoked_at"] = at
            share["revoked_by"] = principal
            share["revoked_reason"] = REVOKE_REASON_ACCOUNT_DELETED
            share["version"] = int(share.get("version") or 1) + 1
            share["updated_at"] = at
            summary["shares_revoked"] += 1
            changed = True
        if share.get("owner_principal") == principal:
            share["owner_principal"] = None
            share["owner_session_id"] = None
            changed = True
        if share.get("member_principal") == principal:
            share["member_principal"] = None
            changed = True
        if dissolved:
            share["owner_principal"] = None
            share["member_principal"] = None
            share["owner_session_id"] = None
            changed = True
        if changed:
            share["anonymized_at"] = at
            reg.put(COLLECTION_SHARE, share["share_id"], share)

    # (b) 구성원 — 이 principal이거나 해체되는 그룹의 구성원
    for member in reg.list(COLLECTION_MEMBER):
        dissolved = member.get("family_id") in owned_ids
        mine = member.get("principal") == principal
        if not (dissolved or mine):
            continue
        if member.get("status") == STATUS_ACTIVE or member.get("status") is None:
            member["status"] = STATUS_REMOVED
            member["removed_at"] = at
        member["principal"] = ANONYMIZED_PRINCIPAL
        member["alias"] = None
        member["relationship"] = None
        member["updated_at"] = at
        member["anonymized_at"] = at
        reg.put(COLLECTION_MEMBER, member["member_id"], member)
        summary["members_anonymized"] += 1

    # 초대 — 해체되는 그룹의 초대는 토큰째 삭제, 다른 가족의 초대는 만든/수락한 사람만 익명화
    for invite in reg.list(COLLECTION_INVITE):
        if invite.get("family_id") in owned_ids:
            token = str(invite.get("token") or "")
            if token and reg.delete(COLLECTION_INVITE, token):
                summary["invites_removed"] += 1
            continue
        changed = False
        if invite.get("created_by") == principal:
            invite["created_by"] = None
            if invite.get("status") == STATUS_ACTIVE:
                invite["status"] = STATUS_REVOKED_INVITE
            changed = True
        if invite.get("accepted_by") == principal:
            invite["accepted_by"] = None
            changed = True
        if changed:
            reg.put(COLLECTION_INVITE, str(invite.get("token") or ""), invite)
            summary["invites_scrubbed"] += 1

    # 감사 로그 — 지우지 않고 actor·자유 입력만 익명화한다
    for audit in reg.list(COLLECTION_AUDIT):
        if audit.get("family_id") not in affected_ids:
            continue
        changed = False
        if audit.get("actor") == principal or audit.get("family_id") in owned_ids:
            audit["actor"] = ANONYMIZED_PRINCIPAL
            changed = True
        detail = audit.get("detail") if isinstance(audit.get("detail"), dict) else {}
        cleaned = _scrub_audit_detail(detail)
        if cleaned != detail:
            audit["detail"] = cleaned
            changed = True
        if changed:
            reg.put(COLLECTION_AUDIT, audit["audit_id"], audit)
            summary["audits_scrubbed"] += 1

    # (a) 대표인 그룹 해체 — 그룹 레코드(가족 이름 포함)를 삭제한다
    for family_id in sorted(owned_ids):
        if reg.delete(COLLECTION_GROUP, family_id):
            summary["groups_dissolved"] += 1

    return summary


__all__ = [
    "ACTION_ACCESS_REVOKED",
    "ACTION_GROUP_DISSOLVED",
    "ALLOWED_SCOPES",
    "ANONYMIZED_PRINCIPAL",
    "AUDIT_RETENTION_DAYS",
    "DEFAULT_SCOPES",
    "FamilyError",
    "INVITE_TTL_DAYS",
    "PERMISSIONS",
    "READ_ONLY",
    "READ_USAGE",
    "accept_invite",
    "create_group",
    "create_invite",
    "create_share",
    "dissolve_group",
    "family_overview",
    "get_shared_pass",
    "group_overview",
    "list_audit",
    "list_groups",
    "list_invites",
    "list_shares",
    "purge_expired_audits",
    "purge_principal",
    "record_usage_via_share",
    "remove_member",
    "revoke_share",
    "update_alias",
    "update_share",
]
