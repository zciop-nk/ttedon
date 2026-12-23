"""가족 확장 기능 — 미성년 정책(F08-05) · 일정·만료 통합 알림(F08-03) ·
가족 통합 최적화(F08-07) · 가족 결제·이용 귀속(F08-02).

모든 동작은 기존 가족 ACL(가족 그룹 + 활성 구성원 + 동의 scope)을 그대로 따른다.
- 동의하지 않은 항목은 응답에 없다(가격·카드·계좌·증빙 등은 절대 공유하지 않는다).
- 공유가 철회되거나 구성원이 제거되면 다음 조회부터 즉시 빠진다.
- 미성년 구성원은 법정대리인(가족 대표) 동의 없이 공유받을 수 없고 읽기 전용만 가능하다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.approval.store import new_id
from app.v15.common import as_date, now_kst

from .service import (
    ACTION_USAGE_RECORDED,
    COLLECTION_AUDIT,
    COLLECTION_BILLING,
    COLLECTION_MEMBER,
    COLLECTION_SHARE,
    READ_ONLY,
    STATUS_ACTIVE,
    FamilyError,
    _active_members,
    _audit,
    _iso,
    _member_in_family,
    _member_view,
    _require_member,
    _revoke_share_record,
    compute_is_minor,
    get_shared_pass,
)

FAMILY_EXPIRY_CODE = "FAMILY_EXPIRY"
ACTION_MINOR_POLICY_SET = "family_minor_policy_set"
ACTION_BILLING_ATTACHED = "family_billing_attached"
ACTION_BILLING_DETACHED = "family_billing_detached"

EXPIRING_SOON_DAYS = 30
LOW_SESSIONS = 2


# ---------------------------------------------------------------- 미성년 정책 (F08-05)


def set_minor_policy(
    reg,
    family_id: str,
    member_id: str,
    *,
    principal: str,
    birth_year: int | None = None,
    is_minor: bool | None = None,
    guardian_member_id: str | None = None,
) -> dict[str, Any]:
    """구성원의 미성년 여부·법정대리인을 설정한다. 미성년으로 바뀌면 정책에 어긋나는 공유는 철회."""
    group, me = _require_member(reg, family_id, principal)
    target = _member_in_family(reg, family_id, member_id)
    if target.get("status") != STATUS_ACTIVE:
        raise FamilyError(409, "member_removed", "이미 제거된 구성원이에요")
    is_self = target.get("principal") == principal and target["member_id"] == me["member_id"]
    if not is_self and me.get("role") != "owner":
        raise FamilyError(403, "forbidden", "본인 또는 가족 대표만 나이 정책을 설정할 수 있어요")
    if birth_year is None and is_minor is None:
        raise FamilyError(
            422, "invalid_minor_policy", "출생연도(birth_year)나 미성년 여부를 보내 주세요"
        )
    if birth_year is not None:
        minor = compute_is_minor(int(birth_year))
    else:
        minor = bool(is_minor)
    if minor and target.get("role") == "owner":
        raise FamilyError(
            403,
            "owner_cannot_be_minor",
            "가족 대표는 미성년으로 설정할 수 없어요. 성인 법정대리인이 대표여야 해요",
        )
    guardian: str | None = None
    if minor:
        guardian = guardian_member_id or group.get("owner_member_id")
        g = next((m for m in _active_members(reg, family_id) if m["member_id"] == guardian), None)
        if g is None:
            raise FamilyError(
                422, "guardian_required", "미성년 구성원에게는 활성 법정대리인이 필요해요"
            )
        if g.get("is_minor"):
            raise FamilyError(422, "guardian_must_be_adult", "법정대리인은 성인이어야 해요")
    now_iso = _iso()
    target["is_minor"] = minor
    if birth_year is not None:
        target["birth_year"] = int(birth_year)
    target["guardian_member_id"] = guardian
    target["guardian_consent"] = False
    target["guardian_consent_at"] = None
    target["updated_at"] = now_iso
    reg.put(COLLECTION_MEMBER, member_id, target)

    revoked: list[str] = []
    if minor:
        # 미성년 정책에 어긋나는 활성 공유(사용 기록 허용 또는 법정대리인 동의 없음)는 즉시 철회
        for share in reg.list_where(COLLECTION_SHARE, family_id=family_id):
            if share.get("member_id") != member_id or share.get("status") != STATUS_ACTIVE:
                continue
            if share.get("permission") != READ_ONLY or not share.get("guardian_consent"):
                _revoke_share_record(reg, share, actor=principal, reason="minor_policy")
                revoked.append(share["share_id"])
    _audit(
        reg,
        family_id,
        actor=principal,
        action=ACTION_MINOR_POLICY_SET,
        target_type="member",
        target_id=member_id,
        detail={"is_minor": minor, "guardian_member_id": guardian, "revoked_shares": revoked},
    )
    view = _member_view(target)
    view["revoked_shares"] = revoked
    view["policy"] = {
        "minor": minor,
        "guardian_required": minor,
        "allowed_permission": READ_ONLY if minor else "read_only|read_usage",
        "guardian_consent_required": minor,
        "note": (
            "미성년 구성원은 법정대리인 동의가 있어야 공유받고, 읽기 전용만 가능해요"
            if minor
            else "성인 구성원은 동의한 항목을 읽기 또는 사용 기록 권한으로 공유받을 수 있어요"
        ),
    }
    return view


# ---------------------------------------------------------------- 일정·만료 통합 알림 (F08-03)


def _visible_active_shares(
    reg, family_id: str, me: dict[str, Any], principal: str
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for share in reg.list_where(COLLECTION_SHARE, family_id=family_id):
        if share.get("status") != STATUS_ACTIVE:
            continue
        if (
            me.get("role") == "owner"
            or share.get("owner_principal") == principal
            or (
                share.get("member_principal") == principal
                and share.get("member_id") == me.get("member_id")
            )
        ):
            out.append(share)
    return out


def _days_left(expires_on: Any, today: date) -> int | None:
    d = as_date(expires_on)
    if d is None:
        return None
    return (d - today).days


def refresh_family_alerts(
    reg,
    family_id: str,
    *,
    principal: str,
    sessions: Any,
    requester_store: Any = None,
    as_of: date | None = None,
    emit_notifications: bool = True,
) -> dict[str, Any]:
    """가족 이용권의 일정·만료를 한데 묶어 알린다(동의 항목만, 중복 알림 0건)."""
    _group, me = _require_member(reg, family_id, principal)
    today = as_date(as_of) or now_kst().date()
    members_by_id = {m["member_id"]: m for m in _active_members(reg, family_id)}
    items: list[dict[str, Any]] = []
    notified_new = 0
    notified_existing = 0

    for share in _visible_active_shares(reg, family_id, me, principal):
        try:
            shared = get_shared_pass(reg, share["share_id"], principal=principal, sessions=sessions)
        except FamilyError:
            continue  # 철회·세션 없음 → 즉시 제외
        p = shared.get("pass") or {}
        recipient = members_by_id.get(share.get("member_id")) or {}
        alias = recipient.get("alias") or "구성원"
        exp = p.get("expires_on")
        remaining = p.get("remaining_sessions")
        days = _days_left(exp, today) if exp else None
        base = {
            "share_id": share["share_id"],
            "pass_id": share["pass_id"],
            "member_id": share.get("member_id"),
            "alias": alias,
            "business_name": p.get("business_name"),
            "branch": p.get("branch"),
            "product_name": p.get("product_name"),
            "expires_on": exp,
            "days_left": days,
            "remaining_sessions": remaining,
            "last_used_on": p.get("last_used_on"),
        }
        if exp is not None:
            if days is not None and days < 0:
                items.append(
                    {
                        **base,
                        "type": "expired",
                        "severity": "high",
                        "message": f"{alias}의 {p.get('business_name') or '이용권'}: "
                        f"{abs(days)}일 전 만료됐어요",
                    }
                )
            elif days is not None and days <= EXPIRING_SOON_DAYS:
                items.append(
                    {
                        **base,
                        "type": "expiring_soon",
                        "severity": "high" if days <= 7 else "medium",
                        "message": f"{alias}의 {p.get('business_name') or '이용권'}: "
                        f"{days}일 뒤 만료돼요",
                    }
                )
            else:
                items.append(
                    {
                        **base,
                        "type": "scheduled",
                        "severity": "info",
                        "message": f"{alias}의 이용권 만료일은 {exp}이에요",
                    }
                )
        if remaining is not None and int(remaining) <= LOW_SESSIONS and int(remaining) >= 0:
            items.append(
                {
                    **base,
                    "type": "sessions_low",
                    "severity": "medium",
                    "message": f"{alias}의 남은 횟수가 {remaining}회예요",
                }
            )

    items.sort(
        key=lambda i: (
            i.get("expires_on") or "9999-12-31",
            0 if i.get("type") != "scheduled" else 1,
            str(i.get("share_id")),
        )
    )
    agenda = [i for i in items if i.get("type") in ("expired", "expiring_soon", "scheduled")]
    if emit_notifications and requester_store is not None:
        from app.notifications import store as nstore

        for item in items:
            if item.get("type") not in ("expired", "expiring_soon", "sessions_low"):
                continue
            nid = (
                f"ntf-family-expiry-{family_id}-{item['share_id']}-"
                f"{item.get('expires_on') or 'none'}-"
                f"{item.get('type')}"
            )
            record = {
                "notification_id": nid,
                "code": FAMILY_EXPIRY_CODE,
                "kind": "info",
                "title": "가족 이용권 만료·일정 알림",
                "body": str(item.get("message") or ""),
                "target": {
                    "type": "family_alert",
                    "family_id": family_id,
                    "share_id": item["share_id"],
                    "alert_type": item.get("type"),
                },
                "created_at": now_kst().isoformat(),
                "meta": {
                    "idempotency_key": nid,
                    "expires_on": item.get("expires_on"),
                    "days_left": item.get("days_left"),
                    "remaining_sessions": item.get("remaining_sessions"),
                },
            }
            if nstore.put_notification(requester_store, record):
                notified_new += 1
            else:
                notified_existing += 1

    return {
        "family_id": family_id,
        "as_of": today.isoformat(),
        "count": len(items),
        "items": items,
        "agenda": agenda,
        "notifications_created": notified_new,
        "notifications_existing": notified_existing,
        "consent_only": True,
        "note": (
            "동의한 항목(만료일·남은 횟수 등)만 모아 알려요. 철회된 공유는 즉시 빠져요. "
            "같은 알림은 한 번만 만들어요"
        ),
    }


# ---------------------------------------------------------------- 가족 통합 최적화 (F08-07)


def family_optimization(
    reg,
    family_id: str,
    *,
    principal: str,
    sessions: Any,
    as_of: date | None = None,
) -> dict[str, Any]:
    """가족 전체 이용권을 동의 범위 안에서 모아 사용 우선순위를 제안한다(결정형, LLM 없음)."""
    _group, me = _require_member(reg, family_id, principal)
    today = as_date(as_of) or now_kst().date()
    members = _active_members(reg, family_id)
    members_by_id = {m["member_id"]: m for m in members}
    member_rows: dict[str, dict[str, Any]] = {
        m["member_id"]: {
            "member_id": m["member_id"],
            "alias": m.get("alias") or ("가족 대표" if m.get("role") == "owner" else "구성원"),
            "role": m.get("role"),
            "is_minor": bool(m.get("is_minor")),
            "shared_pass_count": 0,
            "remaining_sessions_total": 0,
            "passes": [],
        }
        for m in members
    }
    included_scopes: set[str] = set()
    priority: list[dict[str, Any]] = []
    suggestions: list[str] = []
    shared_count = 0
    total_remaining = 0

    for share in _visible_active_shares(reg, family_id, me, principal):
        try:
            shared = get_shared_pass(reg, share["share_id"], principal=principal, sessions=sessions)
        except FamilyError:
            continue
        p = shared.get("pass") or {}
        included_scopes.update(shared.get("included_scopes") or [])
        recipient = members_by_id.get(share.get("member_id")) or {}
        alias = recipient.get("alias") or "구성원"
        exp = p.get("expires_on")
        days = _days_left(exp, today) if exp else None
        remaining = p.get("remaining_sessions")
        entry = {
            "share_id": share["share_id"],
            "pass_id": share["pass_id"],
            "member_id": share.get("member_id"),
            "alias": alias,
            "permission": shared.get("permission"),
            "business_name": p.get("business_name"),
            "branch": p.get("branch"),
            "product_name": p.get("product_name"),
            "expires_on": exp,
            "days_left": days,
            "remaining_sessions": remaining,
            "used_sessions": p.get("used_sessions"),
            "last_used_on": p.get("last_used_on"),
        }
        shared_count += 1
        row = member_rows.setdefault(
            str(share.get("member_id")),
            {
                "member_id": share.get("member_id"),
                "alias": alias,
                "role": recipient.get("role"),
                "is_minor": bool(recipient.get("is_minor")),
                "shared_pass_count": 0,
                "remaining_sessions_total": 0,
                "passes": [],
            },
        )
        row["shared_pass_count"] += 1
        row["passes"].append(entry)
        if remaining is not None:
            row["remaining_sessions_total"] += int(remaining)
            total_remaining += int(remaining)
        priority.append(entry)
        if remaining is not None and int(remaining) > 0:
            name = p.get("business_name") or p.get("product_name") or "이용권"
            if days is not None and days < 0:
                suggestions.append(
                    f"{alias}의 {name}: 이미 만료됐는데 남은 {remaining}회가 있어요 — "
                    "센터에 환불·연장을 문의하세요"
                )
            elif days is not None and days <= EXPIRING_SOON_DAYS:
                suggestions.append(
                    f"{alias}의 {name}(남은 {remaining}회): {days}일 뒤 만료돼요 — 먼저 사용하세요"
                )
        if recipient.get("is_minor") and not any(
            s.startswith(f"미성년 구성원 {alias}") for s in suggestions
        ):
            suggestions.append(f"미성년 구성원 {alias}의 이용권은 법정대리인이 관리해요")

    priority.sort(
        key=lambda e: (
            e.get("days_left") if e.get("days_left") is not None else 10**6,
            -(int(e.get("remaining_sessions") or 0)),
            str(e.get("share_id")),
        )
    )
    if shared_count == 0:
        suggestions.append(
            "공유 동의된 이용권이 없어요. 가족 대표가 이용권을 공유하면 여기에 모여요"
        )
    elif not suggestions:
        suggestions.append(
            "만료가 임박한 이용권은 없어요. 남은 횟수를 확인하고 사용 계획을 세워 보세요"
        )

    members_out = [member_rows[m["member_id"]] for m in members]
    return {
        "family_id": family_id,
        "as_of": today.isoformat(),
        "consent_only": True,
        "included_scopes": sorted(included_scopes),
        "excluded_note": (
            "결제 금액·카드·계좌·증빙·차용·요청서는 공유하지 않아요. 동의한 항목만 계산에 써요."
        ),
        "member_count": len(members),
        "total_shared_passes": shared_count,
        "total_remaining_sessions": total_remaining,
        "members": members_out,
        "priority_order": priority,
        "suggestions": suggestions,
        "revoked_excluded": True,
        "cost_note": "가격·결제 정보는 공유 범위에 없어 비용 절감액은 계산하지 않아요",
        "as_of_policy": "동의 범위 안에서만 동작하고 철회 후 즉시 빠져요",
    }


# ---------------------------------------------------------------- 가족 결제·이용 귀속 (F08-02)


def _billing_view(billing: dict[str, Any]) -> dict[str, Any]:
    return {
        "billing_id": billing.get("billing_id"),
        "family_id": billing.get("family_id"),
        "subscription_id": billing.get("subscription_id"),
        "plan_id": billing.get("plan_id"),
        "plan_name": billing.get("plan_name"),
        "payer_member_id": billing.get("payer_member_id"),
        "payer_alias": billing.get("payer_alias"),
        "monthly_price_krw": billing.get("monthly_price_krw"),
        "hypothesis": True,
        "status": billing.get("status"),
        "attached_at": billing.get("attached_at"),
        "updated_at": billing.get("updated_at"),
        "note": "가족 구독 가격은 가설이며 테스트 모드 결제만 연결돼요",
    }


def attach_family_billing(
    reg,
    family_id: str,
    *,
    principal: str,
    billing_reg: Any,
    subscription_id: str,
) -> dict[str, Any]:
    """가족 구독(subscription_family)을 가족 그룹에 연결해 결제·이용 귀속을 붙인다."""
    _group, me = _require_member(reg, family_id, principal)
    if me.get("role") != "owner":
        raise FamilyError(403, "owner_only", "가족 구독 결제는 가족 대표만 연결할 수 있어요")
    sub = billing_reg.get("subscription", subscription_id) if billing_reg is not None else None
    if sub is None:
        raise FamilyError(
            404, "subscription_not_found", f"구독을 찾을 수 없어요: {subscription_id}"
        )
    if sub.get("owner_principal") != principal:
        raise FamilyError(
            403, "forbidden_subscription", "본인 명의의 구독만 가족에 연결할 수 있어요"
        )
    if sub.get("plan_id") != "subscription_family":
        raise FamilyError(
            422,
            "family_plan_required",
            "가족 구독 플랜(subscription_family)만 가족에 연결할 수 있어요",
            {"plan_id": sub.get("plan_id")},
        )
    if sub.get("status") != STATUS_ACTIVE:
        raise FamilyError(409, "subscription_not_active", "활성 구독만 가족에 연결할 수 있어요")
    existing = reg.get(COLLECTION_BILLING, family_id)
    now_iso = _iso()
    if (
        existing is not None
        and existing.get("subscription_id") == subscription_id
        and existing.get("status") == STATUS_ACTIVE
    ):
        view = _billing_view(existing)
        view["idempotent"] = True
        return view
    payer_alias = me.get("alias") or "가족 대표"
    record = {
        "billing_id": existing.get("billing_id") if existing else new_id("fbl"),
        "family_id": family_id,
        "subscription_id": subscription_id,
        "plan_id": sub.get("plan_id"),
        "plan_name": sub.get("plan_name"),
        "monthly_price_krw": sub.get("monthly_price_krw"),
        "payer_principal": principal,
        "payer_member_id": me["member_id"],
        "payer_alias": payer_alias,
        "status": STATUS_ACTIVE,
        "attached_at": now_iso,
        "updated_at": now_iso,
    }
    reg.put(COLLECTION_BILLING, family_id, record)
    _audit(
        reg,
        family_id,
        actor=principal,
        action=ACTION_BILLING_ATTACHED,
        target_type="billing",
        target_id=record["billing_id"],
        detail={
            "subscription_id": subscription_id,
            "plan_id": sub.get("plan_id"),
            "payer_member_id": me["member_id"],
        },
    )
    view = _billing_view(record)
    view["idempotent"] = False
    view["attribution"] = {
        "paid_by": {"member_id": me["member_id"], "alias": payer_alias},
        "covers_members": [m["member_id"] for m in _active_members(reg, family_id)],
        "family_subscription": True,
    }
    return view


def _connect_gate(
    *,
    me: dict[str, Any],
    family_id: str,
    sub_view: dict[str, Any] | None,
    payment_connected: bool,
    payment_test_mode: bool,
    billing_provider: str,
    missing_env: list[str],
) -> dict[str, Any]:
    """F08-02 가족 구독 연결 버튼 게이트 — PG 미연결이면 잠그고 사유를 내려 준다."""
    connected = bool(payment_connected)
    test_mode = bool(payment_test_mode)
    can_connect_now = connected or test_mode
    if sub_view is not None:
        code = "already_connected"
        reason = "이미 가족 구독이 연결돼 있어요"
        allowed = False
    elif me.get("role") != "owner":
        code = "owner_only"
        reason = "가족 구독 연결은 가족 대표만 할 수 있어요"
        allowed = False
    elif not can_connect_now:
        code = "payment_provider_not_configured"
        reason = (
            "실제 결제(PG)가 연결되기 전에는 가족 구독을 연결할 수 없어요. "
            "지금은 연결해도 청구가 일어나지 않아요"
        )
        allowed = False
    else:
        code = "ready"
        reason = (
            "테스트 모드예요. 실제 청구 없이 가족 구독을 연결할 수 있어요"
            if test_mode and not connected
            else "가족 구독을 연결할 수 있어요"
        )
        allowed = True
    return {
        "allowed": allowed,
        "payment_connected": connected,
        "payment_test_mode": test_mode,
        "billing_provider": billing_provider,
        "missing_env": list(missing_env),
        "reason_code": code,
        "reason": reason,
        "action": f"POST /api/family/groups/{family_id}/billing",
        "note": (
            "가족 구독은 가족 대표가 결제하고 구성원의 이용 기록은 그 구독에 귀속돼요"
            if allowed
            else "PG 계약 전에는 가족 구독 연결 버튼이 잠겨 있어요"
        ),
    }


def family_billing_summary(
    reg,
    family_id: str,
    *,
    principal: str,
    billing_reg: Any = None,
    payment_connected: bool = False,
    payment_test_mode: bool = False,
    billing_provider: str = "none",
    missing_env: list[str] | None = None,
) -> dict[str, Any]:
    """가족 구독 귀속 + 구성원별 이용 귀속 요약 + 연결 버튼 게이트(F08-02)."""
    _group, me = _require_member(reg, family_id, principal)
    members = _active_members(reg, family_id)
    billing = reg.get(COLLECTION_BILLING, family_id)
    sub_view = None
    if billing is not None and billing.get("status") == STATUS_ACTIVE:
        sub_view = _billing_view(billing)
        if billing_reg is not None:
            sub = billing_reg.get("subscription", str(billing.get("subscription_id")))
            if sub is not None:
                sub_view["subscription_status"] = sub.get("status")
                sub_view["next_billing_on"] = sub.get("next_billing_on")
                sub_view["current_period_end"] = sub.get("current_period_end")
                sub_view["test_mode"] = bool(sub.get("test_mode"))
    # 이용 귀속: 가족 감사 로그의 사용 기록을 구성원별로 묶는다(동의 항목만 이미 기록된 것)
    usage_rows: dict[str, dict[str, Any]] = {}
    for row in reg.list_where(COLLECTION_AUDIT, family_id=family_id):
        if row.get("action") != ACTION_USAGE_RECORDED:
            continue
        actor = row.get("actor")
        member = next((m for m in members if m.get("principal") == actor), None)
        if member is None:
            continue
        entry = usage_rows.setdefault(
            member["member_id"],
            {
                "member_id": member["member_id"],
                "alias": member.get("alias") or "구성원",
                "is_minor": bool(member.get("is_minor")),
                "used_record_count": 0,
                "last_used_at": None,
                "attributed_to": "family_subscription" if sub_view else "owner_pass",
            },
        )
        entry["used_record_count"] += 1
        entry["last_used_at"] = row.get("at")
    return {
        "family_id": family_id,
        "viewer_member_id": me["member_id"],
        "family_subscription": sub_view,
        "attribution": {
            "family_subscription": sub_view is not None,
            "paid_by": (
                {"member_id": sub_view["payer_member_id"], "alias": sub_view["payer_alias"]}
                if sub_view
                else None
            ),
            "used_by": sorted(
                usage_rows.values(), key=lambda e: str(e.get("last_used_at") or ""), reverse=True
            ),
            "covers_members": [m["member_id"] for m in members],
            "note": (
                "가족 구독 결제는 대표가 내고, 구성원의 이용 기록은 이 가족 구독에 귀속돼요"
                if sub_view
                else "가족 구독이 연결되지 않아 이용 기록은 이용권 소유자 기준으로 귀속돼요"
            ),
        },
        "active_share_count": len(
            [
                s
                for s in reg.list_where(COLLECTION_SHARE, family_id=family_id)
                if s.get("status") == STATUS_ACTIVE
            ]
        ),
        "connect_gate": _connect_gate(
            me=me,
            family_id=family_id,
            sub_view=sub_view,
            payment_connected=payment_connected,
            payment_test_mode=payment_test_mode,
            billing_provider=billing_provider,
            missing_env=list(missing_env or []),
        ),
        "hypothesis": True,
        "real_payment": False,
    }


__all__ = [
    "ACTION_BILLING_ATTACHED",
    "FAMILY_EXPIRY_CODE",
    "attach_family_billing",
    "family_billing_summary",
    "family_optimization",
    "refresh_family_alerts",
    "set_minor_policy",
]
