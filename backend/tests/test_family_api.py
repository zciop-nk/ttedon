"""가족 이용권 공유·권한·즉시 철회 API — 권한 격리(403)·동의 항목만 공유·초대 만료·감사 로그."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.approval.store import now
from app.auth.provider import StubOAuthProvider
from app.family.service import ALLOWED_SCOPES, DEFAULT_SCOPES
from app.family.store import FamilyRegistry
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def fam_env():
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=50, seed_fixtures=False)
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "family_registry", None),
        getattr(app.state, "oauth_provider", None),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    app.state.family_registry = FamilyRegistry()
    app.state.oauth_provider = StubOAuthProvider()
    try:
        yield reg
    finally:
        (
            app.state.sessions,
            app.state.session_limiter,
            app.state.family_registry,
            app.state.oauth_provider,
        ) = old


def _user(subject: str) -> TestClient:
    """로그인한 계정 클라이언트. stub 코드가 subject를 담으므로 provider를 바꿔 계정을 구분한다."""
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    assert login.json()["authenticated"] is True
    return c


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


PASS_BODY = {
    "pass_id": "pass-1",
    "business": {"name": "A필라테스", "branch": "연남점"},
    "contract": {
        "product_name": "20회 이용권",
        "total_sessions": 20,
        "price": 1_000_000,
        "signed_on": "2026-12-01",
        "expires_on": "2027-06-01",
    },
    "payment": {
        "method": "card_lump_sum",
        "amount": 1_000_000,
        "paid_on": "2026-12-01",
        "card_label": "가상카드",
    },
    "usage": {"used_sessions": 3, "last_used_on": "2026-12-10"},
}


def _create_pass(c: TestClient, pass_id: str = "pass-1", **over) -> dict:
    body = {**PASS_BODY, "pass_id": pass_id, **over}
    r = c.post("/api/passes", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _family_with_member(owner: TestClient, member: TestClient, name: str = "우리 가족") -> dict:
    g = owner.post("/api/family/groups", json={"name": name, "alias": "엄마"})
    assert g.status_code == 201, g.text
    fid = g.json()["family_id"]
    inv = owner.post(f"/api/family/groups/{fid}/invites", json={})
    assert inv.status_code == 201, inv.text
    token = inv.json()["token"]
    acc = member.post(f"/api/family/invites/{token}/accept", json={"alias": "동생"})
    assert acc.status_code == 200, acc.text
    return {
        "family_id": fid,
        "owner_member_id": g.json()["my_member_id"],
        "member_id": acc.json()["member_id"],
        "token": token,
    }


def test_requires_session_for_family_endpoints(fam_env):
    anon = TestClient(app)
    assert anon.get("/api/family/groups").status_code == 401
    assert anon.post("/api/family/groups", json={"name": "x"}).status_code == 401
    assert anon.get("/api/family/shares/shr-x").status_code == 401
    assert anon.post("/api/family/invites/tok-x/accept", json={}).status_code == 401


def test_group_create_invite_accept_alias_and_audit(fam_env):
    owner = _user("owner-kim")
    member = _user("member-lee")
    outsider = _user("outsider-park")

    g = owner.post("/api/family/groups", json={"name": "우리 가족", "alias": "엄마"})
    assert g.status_code == 201, g.text
    group = g.json()
    fid = group["family_id"]
    assert fid.startswith("fam-") and group["role"] == "owner"
    assert group["member_count"] == 1 and group["my_alias"] == "엄마"

    inv = owner.post(f"/api/family/groups/{fid}/invites", json={})
    assert inv.status_code == 201, inv.text
    invite = inv.json()
    assert len(invite["token"]) >= 24 and invite["one_time"] is True
    assert invite["ttl_days"] == 7 and invite["path"].startswith("/api/family/invites/")
    assert invite["expires_at"] > invite["created_at"]

    # 다른 사람(비구성원)은 그룹·초대 발급·초대 목록 모두 403
    assert outsider.get(f"/api/family/groups/{fid}").status_code == 403
    assert outsider.post(f"/api/family/groups/{fid}/invites", json={}).status_code == 403
    assert outsider.get(f"/api/family/groups/{fid}/invites").status_code == 403
    assert outsider.get("/api/family/groups").json()["count"] == 0

    # 초대 수락 → 구성원. 같은 토큰은 1회용(두 번째 409)
    acc = member.post(f"/api/family/invites/{invite['token']}/accept", json={"alias": "동생"})
    assert acc.status_code == 200, acc.text
    accepted = acc.json()
    assert accepted["family_id"] == fid and accepted["role"] == "member"
    member_id = accepted["member_id"]
    reused = _user("third-choi").post(f"/api/family/invites/{invite['token']}/accept", json={})
    assert reused.status_code == 409 and reused.json()["error"] == "invite_already_used"

    # 구성원은 초대 발급 불가(대표만), 별칭은 본인/대표만
    assert member.post(f"/api/family/groups/{fid}/invites", json={}).status_code == 403
    alias = member.patch(
        f"/api/family/groups/{fid}/members/{member_id}",
        json={"alias": "철수", "relationship": "동생"},
    )
    assert alias.status_code == 200, alias.text
    assert alias.json()["alias"] == "철수" and alias.json()["relationship"] == "동생"
    alias_by_owner = owner.put(
        f"/api/family/groups/{fid}/members/{member_id}/alias", json={"alias": "막내"}
    )
    assert alias_by_owner.status_code == 200 and alias_by_owner.json()["alias"] == "막내"
    owner_alias_by_member = member.patch(
        f"/api/family/groups/{fid}/members/{group['my_member_id']}", json={"alias": "나"}
    )
    assert owner_alias_by_member.status_code == 403
    assert (
        member.patch(
            f"/api/family/groups/{fid}/members/{member_id}", json={"alias": "  "}
        ).status_code
        == 422
    )

    # 감사 로그: 초대·수락·별칭 변경이 남고 내부 principal/세션 ID는 응답에 없다
    audit = owner.get(f"/api/family/groups/{fid}/audit")
    assert audit.status_code == 200, audit.text
    actions = [e["action"] for e in audit.json()["entries"]]
    assert actions == [
        "family_created",
        "family_invite_created",
        "family_invite_accepted",
        "family_alias_updated",
        "family_alias_updated",
    ]
    assert "user:" not in audit.text and "guest:" not in audit.text
    # 구성원은 자기 행동만 본다(대표 생성 로그는 안 보임)
    member_audit = member.get(f"/api/family/groups/{fid}/audit").json()
    assert all(e["actor_member_id"] == member_id for e in member_audit["entries"])

    # 그룹 개요: 구성원 2명, 비구성원은 403
    overview = owner.get(f"/api/family/groups/{fid}").json()
    assert overview["member_count"] == 2
    assert {m["alias"] for m in overview["members"]} == {"엄마", "막내"}
    assert outsider.get(f"/api/family/groups/{fid}").status_code == 403
    # 목록: 각자 자기가 속한 가족만
    assert owner.get("/api/family/groups").json()["count"] == 1
    assert member.get("/api/family/groups").json()["count"] == 1
    assert outsider.get("/api/family/groups").json()["count"] == 0


def test_invite_expiry_and_already_member(fam_env):
    owner = _user("owner-exp")
    member = _user("member-exp")
    second = _user("second-exp")
    g = owner.post("/api/family/groups", json={"name": "만료 가족"})
    fid = g.json()["family_id"]

    inv = owner.post(f"/api/family/groups/{fid}/invites", json={"expires_in_days": 1}).json()
    # 만료 시각을 과거로 돌려 만료 동작을 결정적으로 확인한다
    stored = app.state.family_registry.get("invite", inv["token"])
    stored["expires_at"] = (now() - timedelta(days=1)).isoformat()
    app.state.family_registry.put("invite", inv["token"], stored)
    expired = member.post(f"/api/family/invites/{inv['token']}/accept", json={})
    assert expired.status_code == 410 and expired.json()["error"] == "invite_expired"
    # 같은 만료 토큰을 다시 써도 410
    again = member.post(f"/api/family/invites/{inv['token']}/accept", json={})
    assert again.status_code == 410
    assert (
        owner.get(f"/api/family/groups/{fid}/invites").json()["invites"][0]["status"] == "expired"
    )

    # 새 초대로 member 합류 → 이미 구성원이면 다른 초대를 받아도 409
    inv2 = owner.post(f"/api/family/groups/{fid}/invites", json={}).json()
    assert member.post(f"/api/family/invites/{inv2['token']}/accept", json={}).status_code == 200
    inv3 = owner.post(f"/api/family/groups/{fid}/invites", json={}).json()
    already = _guest()  # 게스트 세션도 세션은 있다
    assert already.post(f"/api/family/invites/{inv3['token']}/accept", json={}).status_code == 200
    # 이미 구성원인 member가 새 초대를 쓰면 409 (토큰은 소모되지 않음)
    inv4 = owner.post(f"/api/family/groups/{fid}/invites", json={}).json()
    dup = member.post(f"/api/family/invites/{inv4['token']}/accept", json={})
    assert dup.status_code == 409 and dup.json()["error"] == "already_member"
    assert second.post(f"/api/family/invites/{inv4['token']}/accept", json={}).status_code == 200
    assert (
        owner.post(f"/api/family/groups/{fid}/invites", json={"expires_in_days": 999}).status_code
        == 422
    )


def test_share_default_scopes_exclude_payment_and_only_consented_fields_leak(fam_env):
    owner = _user("owner-share")
    member = _user("member-share")
    outsider = _user("outsider-share")
    fam = _family_with_member(owner, member)
    fid, member_id = fam["family_id"], fam["member_id"]
    _create_pass(owner)

    created = owner.post(
        f"/api/family/groups/{fid}/shares", json={"pass_id": "pass-1", "member_id": member_id}
    )
    assert created.status_code == 201, created.text
    share = created.json()
    sid = share["share_id"]
    assert share["permission"] == "read_only" and share["can_record_usage"] is False
    assert share["scopes"] == list(DEFAULT_SCOPES)
    assert len(share["scopes"]) == 4

    # 받은 구성원: 동의한 4개 항목만. 결제·카드·조항·사용자 내부 ID는 0건
    view = member.get(f"/api/family/shares/{sid}")
    assert view.status_code == 200, view.text
    body = view.json()
    assert body["pass"] == {
        "business_name": "A필라테스",
        "branch": "연남점",
        "product_name": "20회 이용권",
        "expires_on": "2027-06-01",
        "remaining_sessions": 17,
    }
    assert body["read_only"] is True and body["can_record_usage"] is False
    assert body["viewer_role"] == "member"
    for hidden in ("price", "payment", "card_label", "clauses", "used_sessions", "last_used_on"):
        assert hidden not in body["pass"]
        assert hidden not in view.text
    for secret in ("1,000,000", "1000000", "가상카드", "owner_session_id", "owner_principal"):
        assert secret not in view.text
    assert "member_principal" not in view.text and "user:" not in view.text

    # 같은 공유는 소유자도 읽는다(viewer_role owner)
    assert owner.get(f"/api/family/shares/{sid}").json()["viewer_role"] == "owner"
    # 제3자·타 가족은 403
    assert outsider.get(f"/api/family/shares/{sid}").status_code == 403
    assert outsider.get(f"/api/family/groups/{fid}/shares").status_code == 403

    # 권한·공유 항목 변경: 이제 product_name/used_sessions/last_used_on만
    updated = owner.patch(
        f"/api/family/shares/{sid}",
        json={
            "permission": "read_usage",
            "scopes": ["product_name", "used_sessions", "last_used_on"],
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2 and updated.json()["can_record_usage"] is True
    view2 = member.get(f"/api/family/shares/{sid}").json()
    assert view2["pass"] == {
        "product_name": "20회 이용권",
        "used_sessions": 3,
        "last_used_on": "2026-12-10",
    }
    assert "business_name" not in view2["pass"] and "remaining_sessions" not in view2["pass"]

    # 금지 항목(price/payment 등)은 scope로 넣을 수 없다 — 422, 상태 불변
    for bad in ("price", "payment", "card_label", "evidence", "loan", "clauses"):
        r = owner.patch(f"/api/family/shares/{sid}", json={"scopes": [bad]})
        assert r.status_code == 422 and r.json()["error"] == "invalid_scope", bad
        assert bad not in r.json().get("allowed_scopes", [])
    assert owner.patch(f"/api/family/shares/{sid}", json={"scopes": []}).status_code == 422
    assert member.get(f"/api/family/shares/{sid}").json()["version"] == 2
    assert owner.patch(f"/api/family/shares/{sid}", json={}).status_code == 422

    # 받은 구성원·제3자는 권한을 바꿀 수 없다
    assert (
        member.patch(f"/api/family/shares/{sid}", json={"permission": "read_only"}).status_code
        == 403
    )
    assert (
        outsider.patch(f"/api/family/shares/{sid}", json={"permission": "read_only"}).status_code
        == 403
    )

    # 같은 이용권을 같은 구성원에게 중복 공유하면 409
    dup = owner.post(
        f"/api/family/groups/{fid}/shares", json={"pass_id": "pass-1", "member_id": member_id}
    )
    assert dup.status_code == 409 and dup.json()["error"] == "share_already_exists"
    assert dup.json()["share_id"] == sid
    # 본인에게 공유 불가, 없는 이용권은 404
    self_share = owner.post(
        f"/api/family/groups/{fid}/shares",
        json={"pass_id": "pass-1", "member_id": fam["owner_member_id"]},
    )
    assert self_share.status_code == 422 and self_share.json()["error"] == "cannot_share_to_self"
    nope = owner.post(
        f"/api/family/groups/{fid}/shares", json={"pass_id": "pass-404", "member_id": member_id}
    )
    assert nope.status_code == 404 and nope.json()["error"] == "pass_not_found"

    # 별칭 경로로 동의 항목 변경(스펙 모양: PUT /api/family/members/{id}/consent)
    via_consent = owner.put(
        f"/api/family/members/{member_id}/consent",
        json={"share_id": sid, "scopes": list(ALLOWED_SCOPES)},
    )
    assert via_consent.status_code == 200, via_consent.text
    assert via_consent.json()["scopes"] == list(ALLOWED_SCOPES)
    assert via_consent.json()["version"] == 3
    mismatch = owner.put(
        f"/api/family/members/{fam['owner_member_id']}/consent",
        json={"share_id": sid, "scopes": ["product_name"]},
    )
    assert mismatch.status_code == 422 and mismatch.json()["error"] == "member_share_mismatch"


def test_read_only_blocks_usage_and_read_usage_updates_owner_pass(fam_env):
    owner = _user("owner-usage")
    member = _user("member-usage")
    outsider = _user("outsider-usage")
    fam = _family_with_member(owner, member)
    fid, member_id = fam["family_id"], fam["member_id"]
    _create_pass(owner)
    sid = owner.post(
        f"/api/family/groups/{fid}/shares", json={"pass_id": "pass-1", "member_id": member_id}
    ).json()["share_id"]

    # 읽기 전용 공유는 사용 기록 불가
    blocked = member.post(f"/api/family/shares/{sid}/usage", json={"delta": 1})
    assert blocked.status_code == 403 and blocked.json()["error"] == "read_only_share"
    assert owner.get("/api/passes/pass-1").json()["usage"]["used_sessions"] == 3

    # 권한 변경은 즉시 적용
    owner.patch(f"/api/family/shares/{sid}", json={"permission": "read_usage"})
    rec = member.post(f"/api/family/shares/{sid}/usage", json={"delta": 2, "on": "2026-12-20"})
    assert rec.status_code == 200, rec.text
    out = rec.json()
    assert out["updated"] is True and out["used_sessions"] == 5 and out["remaining_sessions"] == 15
    assert out["recorded_via"] == "family_share" and out["on"] == "2026-12-20"
    assert "price" not in out and "payment" not in out
    # 소유자 이용권에 실제로 반영
    owner_pass = owner.get("/api/passes/pass-1").json()
    assert owner_pass["usage"]["used_sessions"] == 5
    assert owner_pass["usage"]["last_used_on"] == "2026-12-20"

    # 총 횟수 초과·음수 기록은 422로 막고 저장하지 않는다
    over = member.post(f"/api/family/shares/{sid}/usage", json={"used_sessions": 21})
    assert over.status_code == 422 and over.json()["error"] == "invalid_usage"
    under = member.post(f"/api/family/shares/{sid}/usage", json={"delta": -6})
    assert under.status_code == 422 and under.json()["error"] == "invalid_usage"
    assert owner.get("/api/passes/pass-1").json()["usage"]["used_sessions"] == 5

    # 소유자·제3자는 이 공유로 기록할 수 없다
    assert owner.post(f"/api/family/shares/{sid}/usage", json={"delta": 1}).status_code == 403
    assert outsider.post(f"/api/family/shares/{sid}/usage", json={"delta": 1}).status_code == 403

    # 가족 공유 기록은 소유자 생애주기 타임라인에 실제 기록으로 남는다
    lifecycle = owner.get("/api/passes/pass-1/lifecycle").json()
    usage_items = [e for e in lifecycle["timeline"] if e["stage"] == "usage"]
    assert len(usage_items) == 1
    assert usage_items[0]["type"] == "usage_logged" and usage_items[0]["via"] == "family_share"
    assert "가족 공유 기록" in usage_items[0]["detail"]
    assert usage_items[0]["used_sessions"] == 5


def test_immediate_revocation_blocks_access_and_leaves_one_audit_entry(fam_env):
    owner = _user("owner-revoke")
    member = _user("member-revoke")
    fam = _family_with_member(owner, member)
    fid, member_id = fam["family_id"], fam["member_id"]
    _create_pass(owner)
    sid = owner.post(
        f"/api/family/groups/{fid}/shares",
        json={
            "pass_id": "pass-1",
            "member_id": member_id,
            "permission": "read_usage",
        },
    ).json()["share_id"]
    assert member.get(f"/api/family/shares/{sid}").status_code == 200
    assert member.post(f"/api/family/shares/{sid}/usage", json={"delta": 1}).status_code == 200

    revoked = owner.delete(f"/api/family/shares/{sid}")
    assert revoked.status_code == 200, revoked.text
    rv = revoked.json()
    assert rv["status"] == "revoked" and rv["effective"] == "immediate"
    assert rv["already_revoked"] is False

    # 철회 직후: 받은 구성원·소유자 모두 조회 403, 사용 기록 403
    assert member.get(f"/api/family/shares/{sid}").status_code == 403
    assert member.get(f"/api/family/shares/{sid}").json()["error"] == "share_revoked"
    assert member.post(f"/api/family/shares/{sid}/usage", json={"delta": 1}).status_code == 403
    assert owner.get(f"/api/family/shares/{sid}").status_code == 403
    # 받은 구성원의 철회 요청도 이미 철회된 공유면 200(already_revoked) 멱등 처리
    member_revoke = member.post(f"/api/family/shares/{sid}/revoke")
    assert member_revoke.status_code == 200 and member_revoke.json()["already_revoked"] is True
    outsider = _user("outsider-revoke")
    assert outsider.post(f"/api/family/shares/{sid}/revoke").status_code == 403
    assert outsider.delete(f"/api/family/shares/{sid}").status_code == 403
    # 개요에서도 나에게 공유된 이용권이 사라진다
    ov = member.get("/api/family/overview").json()
    assert ov["groups"][0]["shared_with_me"] == []
    assert [s["status"] for s in ov["groups"][0]["shares"]] == ["revoked"]

    # 다시 철회해도 감사 로그는 1건만 (멱등)
    again = owner.post(f"/api/family/shares/{sid}/revoke")
    assert again.status_code == 200 and again.json()["already_revoked"] is True
    audit = owner.get(f"/api/family/groups/{fid}/audit?action=family_access_revoked").json()
    assert audit["count"] == 1
    assert audit["entries"][0]["target_id"] == sid
    assert audit["entries"][0]["detail"]["effective"] == "immediate"

    # 철회 뒤에는 같은 이용권을 다시 새 공유로 만들 수 있고, 받은 구성원이 동의를 철회할 수도 있다
    sid2 = owner.post(
        f"/api/family/groups/{fid}/shares", json={"pass_id": "pass-1", "member_id": member_id}
    ).json()["share_id"]
    assert sid2 != sid
    assert member.get(f"/api/family/shares/{sid2}").status_code == 200
    withdrawn = member.post(f"/api/family/shares/{sid2}/revoke")
    assert withdrawn.status_code == 200 and withdrawn.json()["status"] == "revoked"
    assert member.get(f"/api/family/shares/{sid2}").status_code == 403
    # 철회된 옛 공유 id는 계속 403
    assert member.get(f"/api/family/shares/{sid}").status_code == 403


def test_group_isolation_and_member_removal_revokes_immediately(fam_env):
    owner_a = _user("owner-a")
    member_a = _user("member-a")
    owner_b = _user("owner-b")
    member_b = _user("member-b")

    fam_a = _family_with_member(owner_a, member_a, name="A가족")
    fam_b = _family_with_member(owner_b, member_b, name="B가족")
    _create_pass(owner_a, "pass-a")
    _create_pass(owner_b, "pass-b")

    share_a = owner_a.post(
        f"/api/family/groups/{fam_a['family_id']}/shares",
        json={"pass_id": "pass-a", "member_id": fam_a["member_id"], "permission": "read_usage"},
    ).json()["share_id"]
    share_b = owner_b.post(
        f"/api/family/groups/{fam_b['family_id']}/shares",
        json={"pass_id": "pass-b", "member_id": fam_b["member_id"], "permission": "read_usage"},
    ).json()["share_id"]

    # 타 가족 구성원(member_a)은 B가족의 어떤 자원에도 403
    b_fid = fam_b["family_id"]
    assert member_a.get(f"/api/family/groups/{b_fid}").status_code == 403
    assert member_a.get(f"/api/family/groups/{b_fid}/shares").status_code == 403
    assert member_a.get(f"/api/family/groups/{b_fid}/audit").status_code == 403
    assert member_a.get(f"/api/family/shares/{share_b}").status_code == 403
    assert (
        member_a.post(f"/api/family/shares/{share_b}/usage", json={"delta": 1}).status_code == 403
    )
    assert member_a.delete(f"/api/family/shares/{share_b}").status_code == 403
    assert (
        member_a.patch(
            f"/api/family/shares/{share_b}", json={"permission": "read_only"}
        ).status_code
        == 403
    )
    assert (
        member_a.patch(
            f"/api/family/groups/{b_fid}/members/{fam_b['member_id']}", json={"alias": "해킹"}
        ).status_code
        == 403
    )
    assert (
        member_a.delete(f"/api/family/groups/{b_fid}/members/{fam_b['member_id']}").status_code
        == 403
    )
    # 타 가족 구성원 ID로 공유 시도 → 403 (같은 가족 구성원만 공유 대상)
    cross = owner_a.post(
        f"/api/family/groups/{fam_a['family_id']}/shares",
        json={"pass_id": "pass-a", "member_id": fam_b["member_id"]},
    )
    assert cross.status_code == 403
    # 내 저장소에 없는 이용권(타인 이용권)은 공유 자체가 404
    other_pass = owner_a.post(
        f"/api/family/groups/{fam_a['family_id']}/shares",
        json={"pass_id": "pass-b", "member_id": fam_a["member_id"]},
    )
    assert other_pass.status_code == 404 and other_pass.json()["error"] == "pass_not_found"
    # 없는 구성원 ID → 404
    unknown = owner_a.post(
        f"/api/family/groups/{fam_a['family_id']}/shares",
        json={"pass_id": "pass-a", "member_id": "mem-does-not-exist"},
    )
    assert unknown.status_code == 404 and unknown.json()["error"] == "member_not_found"

    # 가족 A: 대표가 구성원 제거 → 그 구성원에게 가던 공유 즉시 철회·접근 403
    assert member_a.get(f"/api/family/shares/{share_a}").status_code == 200
    removed = owner_a.delete(
        f"/api/family/groups/{fam_a['family_id']}/members/{fam_a['member_id']}"
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["removed"] is True
    assert removed.json()["revoked_share_ids"] == [share_a]
    assert member_a.get(f"/api/family/shares/{share_a}").status_code == 403
    assert member_a.get(f"/api/family/groups/{fam_a['family_id']}").status_code == 403
    assert member_a.get("/api/family/groups").json()["count"] == 0
    # 제거된 구성원은 다시 초대받지 않으면 접근 불가 (옛 초대 토큰도 1회용이라 409)
    old_token = fam_a["token"]
    assert member_a.post(f"/api/family/invites/{old_token}/accept", json={}).status_code == 409
    # 대표는 제거할 수 없다
    assert (
        owner_a.delete(
            f"/api/family/groups/{fam_a['family_id']}/members/{fam_a['owner_member_id']}"
        ).status_code
        == 409
    )
    # 대표가 자기 자신(대표)을 그룹에서 자발적 탈퇴도 409
    assert owner_a.delete(f"/api/family/members/{fam_a['owner_member_id']}").status_code == 409

    # 가족 B는 영향받지 않는다(그대로 조회 가능)
    assert member_b.get(f"/api/family/shares/{share_b}").status_code == 200
    # 축약 경로 DELETE /api/family/members/{id}: 다른 가족 구성원은 403, 없는 ID는 404
    assert member_a.delete(f"/api/family/members/{fam_b['member_id']}").status_code == 403
    assert owner_b.delete("/api/family/members/mem-nope").status_code == 404
    flat = owner_b.delete(f"/api/family/members/{fam_b['member_id']}")
    assert flat.status_code == 200 and flat.json()["removed"] is True
    assert member_b.get(f"/api/family/shares/{share_b}").status_code == 403


def test_guest_can_create_family_and_share_with_logged_in_member(fam_env):
    guest = _guest()
    member = _user("member-guest-fam")
    g = guest.post("/api/family/groups", json={"name": "게스트 가족"})
    assert g.status_code == 201, g.text
    fid = g.json()["family_id"]
    token = guest.post(f"/api/family/groups/{fid}/invites", json={}).json()["token"]
    acc = member.post(f"/api/family/invites/{token}/accept", json={"alias": "동생"})
    assert acc.status_code == 200
    _create_pass(guest, "pass-guest")
    share = guest.post(
        f"/api/family/groups/{fid}/shares",
        json={"pass_id": "pass-guest", "member_id": acc.json()["member_id"]},
    )
    assert share.status_code == 201, share.text
    view = member.get(f"/api/family/shares/{share.json()['share_id']}")
    assert view.status_code == 200
    assert view.json()["pass"]["remaining_sessions"] == 17
    # 응답에 게스트 세션 ID가 그대로 나가지 않는다
    assert "guest:" not in view.text
    assert (
        app.state.sessions.session_id_for_cookie(guest.cookies.get("kch_session")) not in view.text
    )


def test_owner_dissolves_group_without_deleting_account(fam_env):
    """S-11: 대표가 계정은 유지한 채 가족 그룹만 해체한다. 공유·초대는 즉시 닫힌다."""
    owner = _user("owner-dissolve")
    member = _user("member-dissolve")
    outsider = _user("outsider-dissolve")
    fam = _family_with_member(owner, member, name="해체 가족")
    fid, member_id = fam["family_id"], fam["member_id"]
    _create_pass(owner)
    share = owner.post(
        f"/api/family/groups/{fid}/shares", json={"pass_id": "pass-1", "member_id": member_id}
    )
    assert share.status_code == 201, share.text
    share_id = share.json()["share_id"]
    pending = owner.post(f"/api/family/groups/{fid}/invites", json={}).json()["token"]

    # 다른 가족(대표=outsider)은 그대로 남아야 한다
    other = outsider.post("/api/family/groups", json={"name": "다른 가족"}).json()

    # 대표가 아니면 해체할 수 없다
    assert outsider.delete(f"/api/family/groups/{fid}").status_code == 403
    assert member.delete(f"/api/family/groups/{fid}").status_code == 403
    assert member.post(f"/api/family/groups/{fid}/dissolve").status_code == 403

    gone = owner.delete(f"/api/family/groups/{fid}")
    assert gone.status_code == 200, gone.text
    body = gone.json()
    assert body["dissolved"] is True and body["family_id"] == fid
    assert body["revoked_share_ids"] == [share_id]
    assert body["invites_removed"] == 2 and body["members_removed"] == 2  # 수락된 초대 + 대기 초대
    assert body["account_deleted"] is False and body["effective"] == "immediate"

    # 그룹·구성원·초대·공유가 즉시 닫힌다
    assert owner.get(f"/api/family/groups/{fid}").status_code == 404
    assert member.get(f"/api/family/shares/{share_id}").status_code == 403
    assert member.post(f"/api/family/invites/{pending}/accept", json={}).status_code == 404
    assert owner.get("/api/family/groups").json()["count"] == 0
    assert member.get("/api/family/groups").json()["count"] == 0
    assert owner.get("/api/family/overview").json()["count"] == 0

    # 계정은 그대로 남고 다른 가족은 영향이 없다
    assert owner.get("/api/me").json()["authenticated"] is True
    assert outsider.get("/api/family/groups").json()["count"] == 1
    assert outsider.get(f"/api/family/groups/{other['family_id']}").status_code == 200

    # 저장소: 그룹 삭제, 초대 삭제, 구성원·공유의 자유 입력/식별자 정리, 감사 로그는 익명화
    reg = app.state.family_registry
    assert reg.get("group", fid) is None
    assert reg.list_where("invite", family_id=fid) == []
    for row in reg.list_where("member", family_id=fid):
        assert row["status"] == "removed" and row["alias"] is None and row["relationship"] is None
        assert row["principal"] == "deleted:account"
    for row in reg.list_where("share", family_id=fid):
        assert row["status"] == "revoked" and row["owner_principal"] is None
        assert row["member_principal"] is None and row["owner_session_id"] is None
    audits = reg.list_where("audit", family_id=fid)
    assert any(a["action"] == "family_group_dissolved" for a in audits)
    for audit in audits:
        assert audit["actor"] == "deleted:account"
        assert "name" not in (audit.get("detail") or {})
        assert "user:" not in str(audit)
    # 해체된 뒤에는 같은 그룹을 다시 해체할 수 없다
    assert owner.post(f"/api/family/groups/{fid}/dissolve").status_code == 404


def test_family_audit_retention_purges_old_entries_only(fam_env):
    """S-10: 보관 기간(1년)이 지난 감사 로그만 지우고 최근 기록·날짜 없는 기록은 남긴다."""
    from datetime import datetime

    from app.family import service as family_service
    from app.v15.common import KST

    owner = _user("owner-retention")
    g = owner.post("/api/family/groups", json={"name": "보관 가족"})
    assert g.status_code == 201
    fid = g.json()["family_id"]
    reg = app.state.family_registry
    row = reg.list_where("audit", family_id=fid)[0]
    reference = datetime(2026, 12, 23, 12, 0, tzinfo=KST)
    row["at"] = (reference - timedelta(days=400)).isoformat()
    reg.put("audit", row["audit_id"], row)
    fresh = dict(row, audit_id="aud-fresh", at=(reference - timedelta(days=30)).isoformat())
    undated = dict(row, audit_id="aud-undated", at="not-a-date")
    reg.put("audit", fresh["audit_id"], fresh)
    reg.put("audit", undated["audit_id"], undated)

    out = family_service.purge_expired_audits(reg, as_of=reference)
    assert out["examined"] == 3 and out["purged"] == 1 and out["undated"] == 1
    assert out["retention_days"] == 365
    left = {a["audit_id"] for a in reg.list_where("audit", family_id=fid)}
    assert left == {"aud-fresh", "aud-undated"}
    # 기본값으로는 지금 기준이라 방금 만든 기록은 그대로다
    assert family_service.purge_expired_audits(reg)["purged"] == 0


def test_internal_tick_purges_expired_family_audits(fam_env):
    from datetime import datetime

    from app.scheduler.runner import TickRunner
    from app.v15.common import KST

    class _NoSessions:
        def list_stores(self):
            return []

    owner = _user("owner-tick-purge")
    fid = owner.post("/api/family/groups", json={"name": "틱 가족"}).json()["family_id"]
    reg = app.state.family_registry
    row = reg.list_where("audit", family_id=fid)[0]
    row["at"] = datetime(2024, 1, 1, 9, 0, tzinfo=KST).isoformat()
    reg.put("audit", row["audit_id"], row)

    old_runner, old_token = getattr(app.state, "tick_runner", None), app.state.internal_tick_token
    app.state.tick_runner = TickRunner(_NoSessions())
    app.state.internal_tick_token = ""
    try:
        r = owner.post("/api/internal/tick", json={"as_of": "2026-12-23T09:00:00+09:00"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["executed"] is True and body["family_audits_purged"] == 1
    finally:
        app.state.tick_runner = old_runner
        app.state.internal_tick_token = old_token
    assert reg.list_where("audit", family_id=fid) == []
