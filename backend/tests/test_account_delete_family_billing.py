"""계정 삭제(DELETE /api/account)가 family_store·billing_store도 정리한다 (메모리 + Postgres).

정책은 docs/launch/02_FAMILY_PRIVACY_POLICY_DRAFT.md §5.2 제안을 따른다.
- 가족: 대표 그룹 해체, 구성원 status=removed + principal 익명화 + 별칭·관계 삭제,
  공유 철회 + 식별자 삭제, 초대 토큰 삭제, 감사 로그 actor/detail 익명화
- 결제: 거래 기록(금액·상태·시각)은 보존하고 owner_principal·owner_session_id·멱등키·
  자유 입력 사유만 익명화·삭제, 진행 중 구독은 즉시 해지
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.billing.store import BillingRegistry
from app.config import get_settings
from app.family.service import ANONYMIZED_PRINCIPAL
from app.family.store import FamilyRegistry
from app.main import app
from app.session import COOKIE, PgSessionRegistry, SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"

PASS_BODY = {
    "pass_id": "pass-del",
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


@pytest.fixture(params=["memory", "postgres"])
def acct_env(request, monkeypatch):
    if request.param == "memory":
        reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=50, seed_fixtures=False)
        pool = None
    else:
        pool = request.getfixturevalue("pg_pool")
        with pool.connection() as conn:
            conn.execute("TRUNCATE users CASCADE")
        reg = PgSessionRegistry(pool, FIX, ttl_s=3600, max_sessions=50, seed_fixtures=False)
    fam = FamilyRegistry(pool)
    bil = BillingRegistry(pool)
    if pool is not None:
        fam.clear()
        bil.clear()
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "family_registry", None),
        getattr(app.state, "billing_registry", None),
        getattr(app.state, "check_registry", None),
        getattr(app.state, "oauth_provider", None),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    app.state.family_registry = fam
    app.state.billing_registry = bil
    app.state.oauth_provider = StubOAuthProvider()
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    try:
        yield request.param, reg, fam, bil
    finally:
        (
            app.state.sessions,
            app.state.session_limiter,
            app.state.family_registry,
            app.state.billing_registry,
            app.state.check_registry,
            app.state.oauth_provider,
        ) = old


def _user(subject: str) -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return c


def _uid(c: TestClient) -> str:
    return c.get("/api/me").json()["user_id"]


def _group_and_member(owner: TestClient, member: TestClient) -> dict:
    g = owner.post("/api/family/groups", json={"name": "우리 가족", "alias": "엄마"})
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


def _paid_payment(c: TestClient, key: str) -> str:
    r = c.post("/api/billing/payments", json={"plan_id": "report_single", "idempotency_key": key})
    assert r.status_code == 201, r.text
    pid = r.json()["payment_id"]
    ok = c.post(f"/api/billing/payments/{pid}/approve", json={})
    assert ok.status_code == 200, ok.text
    return pid


def test_owner_account_delete_dissolves_family_and_anonymizes_billing(acct_env):
    mode, _reg, fam, bil = acct_env
    owner = _user("del-owner")
    member = _user("del-member")
    uid_owner, uid_member = _uid(owner), _uid(member)
    principal_owner = f"user:{uid_owner}"
    principal_member = f"user:{uid_member}"

    # 가족 그룹 + 초대 + 공유
    assert owner.post("/api/passes", json=PASS_BODY).status_code == 201
    fam_info = _group_and_member(owner, member)
    share = owner.post(
        f"/api/family/groups/{fam_info['family_id']}/shares",
        json={
            "pass_id": "pass-del",
            "member_id": fam_info["member_id"],
            "permission": "read_usage",
        },
    )
    assert share.status_code == 201, share.text
    share_id = share.json()["share_id"]

    # 결제(승인 + 부분 환불 사유·멱등키) + 구독
    pid = _paid_payment(owner, "owner-pay-1")
    refund = owner.post(
        f"/api/billing/payments/{pid}/refund",
        json={"amount_krw": 1000, "reason": "엄마 카드 내역", "idempotency_key": "owner-refund-1"},
    )
    assert refund.status_code == 200, refund.text
    sub = owner.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_personal", "idempotency_key": "owner-sub-1"},
    )
    assert sub.status_code == 201, sub.text
    sub_id = sub.json()["subscription_id"]
    # 다른 사용자(B)의 결제는 건드리지 않는지 확인용
    pid_b = _paid_payment(member, "member-pay-1")

    res = owner.delete("/api/account")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["deleted"] is True and body["user_id"] == uid_owner
    assert body["family"]["groups_dissolved"] == 1
    assert body["family"]["shares_revoked"] == 1
    assert body["family"]["members_anonymized"] == 2
    assert body["family"]["invites_removed"] == 1
    assert body["family"]["audits_scrubbed"] >= 1
    # 구독 생성도 결제 기록 1건을 만든다 → 총 2건 익명화
    assert body["billing"]["payments_anonymized"] == 2
    assert body["billing"]["subscriptions_anonymized"] == 1
    assert body["billing"]["subscriptions_cancelled"] == 1
    assert body["billing"]["idem_removed"] == 2
    assert body["billing"]["refund_idem_removed"] == 1

    # --- 가족 저장소: 그룹·초대 삭제, 구성원 익명화, 공유 철회 + 식별자 삭제, 감사 로그 익명화
    assert fam.list_where("group", family_id=fam_info["family_id"]) == []
    assert fam.list_where("invite", family_id=fam_info["family_id"]) == []
    members = fam.list_where("member", family_id=fam_info["family_id"])
    assert len(members) == 2
    for m in members:
        assert m["status"] == "removed"
        assert m["principal"] == ANONYMIZED_PRINCIPAL
        assert m["alias"] is None and m["relationship"] is None
    stored_share = fam.get("share", share_id)
    assert stored_share is not None and stored_share["status"] == "revoked"
    assert stored_share["owner_principal"] is None and stored_share["member_principal"] is None
    assert stored_share["owner_session_id"] is None
    assert stored_share["revoked_reason"] == "account_deleted"
    audits = fam.list_where("audit", family_id=fam_info["family_id"])
    assert audits, "감사 로그는 보존되어야 한다"
    assert all(a["actor"] != principal_owner for a in audits)
    assert all(a["actor"] != principal_member for a in audits)
    audit_text = json.dumps(audits, ensure_ascii=False)
    for leaked in (
        "엄마",
        "동생",
        "우리 가족",
        principal_owner,
        principal_member,
        uid_owner,
        uid_member,
    ):
        assert leaked not in audit_text, f"감사 로그에 {leaked!r}가 남았다"

    # --- 결제 저장소: 거래 기록은 보존, 식별자·자유 입력은 익명화
    payment = bil.get("payment", pid)
    assert payment is not None
    assert payment["amount_krw"] == 2900 and payment["status"] == "partially_refunded"
    assert payment["refunded_krw"] == 1000
    assert (
        payment["owner_principal"].startswith("deleted:")
        and uid_owner not in payment["owner_principal"]
    )
    assert payment["owner_session_id"] is None and payment["idempotency_key"] is None
    assert payment["refunds"][0]["amount_krw"] == 1000
    assert payment["refunds"][0]["reason"] == "account_deleted"
    assert payment["refunds"][0]["idempotency_key"] is None
    assert "엄마 카드 내역" not in json.dumps(payment, ensure_ascii=False)
    stored_sub = bil.get("subscription", sub_id)
    assert stored_sub["status"] == "cancelled" and stored_sub["owner_session_id"] is None
    assert stored_sub["owner_principal"].startswith("deleted:")
    keys = bil.keys("idem")
    assert not any(principal_owner in k for k in keys)
    assert not any(principal_owner in k for k in bil.keys("refund_idem"))

    # --- 다른 사용자(B) 데이터는 그대로
    b_payment = bil.get("payment", pid_b)
    assert b_payment["owner_principal"] == principal_member
    assert member.get(f"/api/billing/payments/{pid_b}").status_code == 200
    assert member.get("/api/me").json()["user_id"] == uid_member
    # A는 끝났고, 해체된 그룹은 B에게도 더 이상 보이지 않는다
    assert owner.get("/api/me").status_code == 401
    assert COOKIE not in owner.cookies
    assert member.get("/api/family/groups").json()["count"] == 0
    assert mode in ("memory", "postgres")


def test_member_account_delete_only_removes_that_member(acct_env):
    _mode, _reg, fam, bil = acct_env
    owner = _user("stay-owner")
    leaving = _user("leave-member")
    uid_owner, uid_leaving = _uid(owner), _uid(leaving)
    principal_owner = f"user:{uid_owner}"
    principal_leaving = f"user:{uid_leaving}"

    assert owner.post("/api/passes", json=PASS_BODY).status_code == 201
    info = _group_and_member(owner, leaving)
    share = owner.post(
        f"/api/family/groups/{info['family_id']}/shares",
        json={"pass_id": "pass-del", "member_id": info["member_id"]},
    )
    assert share.status_code == 201, share.text
    share_id = share.json()["share_id"]

    res = leaving.delete("/api/account")
    assert res.status_code == 200, res.text
    summary = res.json()["family"]
    assert summary["groups_dissolved"] == 0
    assert summary["shares_revoked"] == 1
    assert summary["members_anonymized"] == 1
    assert summary["invites_removed"] == 0

    # 그룹은 남고, 대표(owner)는 활성 그대로
    assert fam.get("group", info["family_id"]) is not None
    owner_member = fam.get("member", info["owner_member_id"])
    assert owner_member["status"] == "active" and owner_member["principal"] == principal_owner
    assert owner_member["alias"] == "엄마"
    leaving_member = fam.get("member", info["member_id"])
    assert leaving_member["status"] == "removed"
    assert leaving_member["principal"] == ANONYMIZED_PRINCIPAL
    assert leaving_member["alias"] is None and leaving_member["relationship"] is None
    stored_share = fam.get("share", share_id)
    assert stored_share["status"] == "revoked"
    assert stored_share["owner_principal"] == principal_owner  # 남은 대표 쪽은 유지
    assert stored_share["member_principal"] is None
    assert stored_share["owner_session_id"] is not None  # 대표 세션은 살아 있다

    # 대표는 계속 그룹을 볼 수 있고, 떠난 구성원은 접근 불가
    assert owner.get(f"/api/family/groups/{info['family_id']}").status_code == 200
    assert owner.get("/api/family/groups").json()["count"] == 1
    assert owner.get(f"/api/family/shares/{share_id}").status_code in (403, 410)
    # 떠난 사람의 초대 기록은 created_by/accepted_by에서 지워진다(수락된 초대 레코드는 남음)
    inv = fam.get("invite", info["token"])
    assert inv is not None and inv["accepted_by"] is None
    # 결제 데이터가 없었으니 익명화 0건
    assert bil.list_where("payment", owner_principal=principal_leaving) == []
    assert bil.list_where("subscription", owner_principal=principal_leaving) == []
