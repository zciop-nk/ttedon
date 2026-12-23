"""Track D: 로컬 PostgreSQL 16에서 family·receipt·billing + Track B/C 변경분 영속성 회귀.

TEST_DATABASE_URL이 있을 때만 실행된다(없으면 conftest의 pg_pool이 skip).
"""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.billing.store import BillingRegistry
from app.check.store import CheckRegistry, GuestCheckCache
from app.config import get_settings
from app.family.store import FamilyRegistry
from app.main import app
from app.security.authority import GRANT_KIND, Action, AuthorityGate
from app.session import PgSessionRegistry, SessionCreateLimiter

FIX = Path(__file__).parent / "fixtures"
SECRET = "pg-webhook-secret"
AS_OF = "2026-12-22"

PII_CONTRACT = """계약서
성명: 홍길동
연락처: 010-1234-5678
이메일: hong@example.com
결제번호: PAY-20261222-0001
제1조 (위약금) 중도 해지 시 위약금은 계약금액의 30%로 한다.
제2조 (양도) 회원은 양도를 할 수 없다.
제3조 (자동결제) 자동결제는 다음 청구일 7일 전까지 해지할 수 있다.
제4조 (휴회) 휴회는 불가하다.
제5조 (만료) 만료되면 남은 횟수는 소멸한다.
"""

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


def _truncate(pool, *tables: str) -> None:
    with pool.connection() as conn:
        for t in tables:
            conn.execute(f"DELETE FROM {t}")


@pytest.fixture
def pg_env(pg_pool, monkeypatch):
    """필수 저장소를 모두 PG로 바꾸고 기존 state는 끝날 때 되돌린다."""
    st = app.state
    old = (
        st.sessions,
        st.session_limiter,
        getattr(st, "check_registry", None),
        getattr(st, "guest_check_cache", None),
        getattr(st, "billing_registry", None),
        getattr(st, "family_registry", None),
        getattr(st, "oauth_provider", None),
    )

    def make_sessions() -> PgSessionRegistry:
        return PgSessionRegistry(pg_pool, FIX, ttl_s=3600, max_sessions=50, seed_fixtures=False)

    # 레지스트리를 먼저 만들어 테이블(public_checks·billing_store·family_store)을 생성한 뒤 비운다
    check_reg = CheckRegistry(pg_pool)
    billing_reg = BillingRegistry(pg_pool)
    family_reg = FamilyRegistry(pg_pool)
    _truncate(pg_pool, "public_checks", "billing_store", "family_store")
    st.sessions = make_sessions()
    st.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    st.check_registry = check_reg
    st.guest_check_cache = None
    st.billing_registry = billing_reg
    st.family_registry = family_reg
    st.oauth_provider = StubOAuthProvider()
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    monkeypatch.setattr(get_settings(), "billing_webhook_secret", SECRET)
    try:
        yield {"pool": pg_pool, "make_sessions": make_sessions}
    finally:
        (
            st.sessions,
            st.session_limiter,
            st.check_registry,
            st.guest_check_cache,
            st.billing_registry,
            st.family_registry,
            st.oauth_provider,
        ) = old


def _user(subject: str, *, fresh_client: bool = True) -> TestClient:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return c


def _sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def _webhook(payload: dict) -> object:
    raw = json.dumps(payload).encode("utf-8")
    return TestClient(app).post(
        "/api/billing/webhook",
        content=raw,
        headers={"content-type": "application/json", "x-webhook-signature": _sign(raw)},
    )


def _count_rows(pool, table: str, collection: str) -> int:
    with pool.connection() as conn:
        row = conn.execute(
            f"SELECT count(*) FROM {table} WHERE collection = %s", (collection,)
        ).fetchone()
    return int(row[0]) if row else 0


# ---------------------------------------------------------------- Track B: check


def test_pg_guest_check_is_not_persisted_and_share_token_persists_across_restart(
    pg_env, monkeypatch
):
    pool = pg_env["pool"]
    clock = {"now": 5000.0}
    cache = GuestCheckCache(ttl_s=60, clock=lambda: clock["now"])
    app.state.guest_check_cache = cache

    guest = TestClient(app)
    r = guest.post("/api/check/analyze", json={"text": PII_CONTRACT})
    assert r.status_code == 201, r.text
    cid = r.json()["check_id"]
    assert r.json()["storage"] == "ephemeral_guest_ttl"
    # 비회원 기본 점검은 PG public_checks에 저장되지 않는다
    assert _count_rows(pool, "public_checks", "check") == 0
    assert app.state.check_registry.get_check(cid) is None
    assert cache.count() == 1
    assert guest.get(f"/api/check/{cid}").status_code == 200
    # 다른 클라이언트(토큰 탈취)는 404
    assert TestClient(app).get(f"/api/check/{cid}").status_code == 404

    # 공유 토큰은 PG(public_checks collection=share)에 영속 → 레지스트리 재생성(재시작) 뒤에도 조회
    share = guest.post(f"/api/check/{cid}/share")
    assert share.status_code == 200, share.text
    token = share.json()["token"]
    assert _count_rows(pool, "public_checks", "share") == 1
    app.state.check_registry = CheckRegistry(pool)  # 재시작 모사
    pub = TestClient(app).get(f"/api/r/{token}")
    assert pub.status_code == 200, pub.text
    assert pub.json()["views"] == 1
    assert "홍길동" not in pub.text and "010-1234-5678" not in pub.text

    # TTL 경과 → 410, 임시 캐시는 메모리라 재시작(새 캐시) 뒤 사라진다
    clock["now"] += 61
    assert guest.get(f"/api/check/{cid}").status_code == 410
    app.state.guest_check_cache = GuestCheckCache(ttl_s=60, clock=lambda: clock["now"])
    assert guest.get(f"/api/check/{cid}").status_code == 404


def test_pg_claim_deletes_guest_record_and_account_copy_survives_restart(pg_env):
    pool = pg_env["pool"]
    owner = TestClient(app)  # 같은 브라우저(쿠키 jar)에서 점검 → 로그인 → 승계
    cid = owner.post("/api/check/analyze", json={"text": PII_CONTRACT}).json()["check_id"]
    assert app.state.guest_check_cache.count() == 1

    app.state.oauth_provider = StubOAuthProvider(
        subject="pg-claimer", email="pg-claimer@example.local"
    )
    assert owner.post("/api/session").status_code == 201
    login = owner.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    claimed = owner.post(f"/api/check/{cid}/claim")
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["guest_record_deleted"] is True
    # 게스트 임시 레코드 실제 삭제 + PG public_checks에도 점검 레코드 없음
    assert app.state.guest_check_cache.count() == 0
    assert _count_rows(pool, "public_checks", "check") == 0
    # 계정 세션 저장소(PG docs, kind=check_report)에 남았다
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT count(*) FROM docs WHERE kind = 'check_report' AND doc_id = %s", (cid,)
        ).fetchone()
    assert row[0] == 1

    # 서버 재시작 모사: 세션 레지스트리 새 인스턴스(같은 PG) → 로그인 쿠키 그대로 조회·PDF 402
    app.state.sessions = pg_env["make_sessions"]()
    assert owner.get(f"/api/check/{cid}").status_code == 200
    assert owner.get(f"/api/check/{cid}/report.pdf").status_code == 402
    # 중복 승계 멱등, 다른 계정은 404
    again = owner.post(f"/api/check/{cid}/claim")
    assert again.status_code == 200 and again.json()["already_claimed"] is True
    other = _user("pg-other")
    assert other.get(f"/api/check/{cid}").status_code == 404


# ---------------------------------------------------------------- Track C: billing


def test_pg_billing_webhook_idempotency_and_entitlement_survive_restart(pg_env):
    pool = pg_env["pool"]
    buyer = _user("pg-buyer")
    created = buyer.post(
        "/api/billing/payments", json={"plan_id": "report_single", "idempotency_key": "pg-k1"}
    )
    assert created.status_code == 201, created.text
    pid = created.json()["payment_id"]
    event = {"event_id": "pg-evt-1", "type": "payment.approved", "payment_id": pid}

    first = _webhook(event)
    assert first.status_code == 200 and first.json()["status"] == "paid"
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT body FROM billing_store WHERE collection = 'webhook' AND key = %s",
            ("pg-evt-1",),
        ).fetchone()
    assert row is not None and row[0]["processed"] is True

    # 재시작 모사: 새 BillingRegistry 인스턴스 → 같은 event_id 재전송은 PG 기록으로 중복 차단
    app.state.billing_registry = BillingRegistry(pool)
    dup = _webhook(event)
    assert dup.status_code == 200 and dup.json()["duplicate"] is True
    assert buyer.get(f"/api/billing/payments/{pid}").json()["status"] == "paid"
    assert len(buyer.get(f"/api/billing/payments/{pid}").json()["status_history"]) == 2

    # 점검서 결제 권한: paid → 해금, 환불(webhook) → 권한 회수, 무료 정보는 유지
    cid = buyer.post("/api/check/analyze", json={"text": PII_CONTRACT}).json()["check_id"]
    unlocked = buyer.post(f"/api/check/{cid}/unlock", json={"payment_id": pid})
    assert unlocked.status_code == 200 and unlocked.json()["paid"] is True
    refund_ev = {"event_id": "pg-evt-r", "type": "payment.refunded", "payment_id": pid}
    assert _webhook(refund_ev).json()["status"] == "refunded"
    app.state.billing_registry = BillingRegistry(pool)  # 재시작 뒤에도 권한 판정 일관
    view = buyer.get(f"/api/check/{cid}").json()
    assert view["paid"] is False and view["access"]["revoked"] is True
    assert view["access"]["reason"] == "payment_refunded"
    assert view["summary"]["overall"] == "red" and view["locked_count"] == 4
    assert view["disclaimer"]
    # 다른 계정 결제 접근은 403 (소유자 확인은 PG에 저장된 owner_principal로)
    other = _user("pg-other-buyer")
    assert other.get(f"/api/billing/payments/{pid}").status_code == 403


# ---------------------------------------------------------------- Track D: family


def test_pg_family_share_acl_and_revoke_survive_restart(pg_env):
    pool = pg_env["pool"]
    owner = _user("pg-family-owner")
    member = _user("pg-family-member")
    outsider = _user("pg-family-outsider")
    assert owner.post("/api/passes", json=PASS_BODY).status_code == 201

    g = owner.post("/api/family/groups", json={"name": "우리 가족", "alias": "엄마"})
    assert g.status_code == 201, g.text
    fid = g.json()["family_id"]
    inv = owner.post(f"/api/family/groups/{fid}/invites", json={}).json()
    acc = member.post(f"/api/family/invites/{inv['token']}/accept", json={"alias": "동생"})
    assert acc.status_code == 200, acc.text
    member_id = acc.json()["member_id"]

    created = owner.post(
        f"/api/family/groups/{fid}/shares", json={"pass_id": "pass-1", "member_id": member_id}
    )
    assert created.status_code == 201, created.text
    sid = created.json()["share_id"]
    assert _count_rows(pool, "family_store", "group") == 1
    assert _count_rows(pool, "family_store", "share") == 1

    # 재시작 모사: 세션·가족 레지스트리 새 인스턴스
    app.state.sessions = pg_env["make_sessions"]()
    app.state.family_registry = FamilyRegistry(pool)
    body = member.get(f"/api/family/shares/{sid}")
    assert body.status_code == 200, body.text
    assert body.json()["pass"]["product_name"] == "20회 이용권"
    assert body.json()["pass"]["remaining_sessions"] == 17
    for hidden in ("price", "payment", "card_label", "clauses"):
        assert hidden not in body.text
    # 타인·타 가족은 403, 초대 토큰은 1회용(재사용 409)
    assert outsider.get(f"/api/family/shares/{sid}").status_code == 403
    assert outsider.get(f"/api/family/groups/{fid}").status_code == 403
    assert member.post(f"/api/family/invites/{inv['token']}/accept", json={}).status_code == 409

    # 철회는 즉시(재시작 뒤에도 403), 감사 로그가 PG에 누적된다
    revoked = owner.delete(f"/api/family/shares/{sid}")
    assert revoked.status_code == 200
    assert member.get(f"/api/family/shares/{sid}").status_code == 403
    app.state.family_registry = FamilyRegistry(pool)
    app.state.sessions = pg_env["make_sessions"]()
    assert member.get(f"/api/family/shares/{sid}").status_code == 403
    audit = owner.get(f"/api/family/groups/{fid}/audit").json()["entries"]
    actions = [e["action"] for e in audit]
    assert "family_share_created" in actions and "family_access_revoked" in actions


# ---------------------------------------------------------------- Track D: receipt


def test_pg_receipt_persists_identically_across_restart_and_is_session_isolated(pg_env):
    owner = _user("pg-receipt-owner")
    other = _user("pg-receipt-other")
    assert owner.post("/api/passes", json=PASS_BODY).status_code == 201

    first = owner.get("/api/passes/pass-1/receipt", params={"as_of": AS_OF})
    assert first.status_code == 200, first.text
    r1 = first.json()
    assert r1["kind"] == "pass_breakeven_receipt"
    assert r1["document_no"] == "RCPT-pass-1-20261222"
    assert r1["confirmed"]["payment"]["amount_krw"] == 1_000_000
    assert r1["per_session"]["payment_per_session_krw"] == 50_000
    lifecycle = owner.get("/api/passes/pass-1/lifecycle", params={"as_of": AS_OF})
    assert lifecycle.status_code == 200

    # 서버 재시작 모사: 새 세션 레지스트리(같은 PG)에서도 같은 영수증이 나온다
    app.state.sessions = pg_env["make_sessions"]()
    second = owner.get("/api/passes/pass-1/receipt", params={"as_of": AS_OF})
    assert second.status_code == 200
    # issued_at(발급 시각)만 빼고 나머지 계산·근거 필드는 재시작 전과 완전히 같다
    assert {k: v for k, v in second.json().items() if k != "issued_at"} == {
        k: v for k, v in r1.items() if k != "issued_at"
    }
    pdf = owner.get("/api/passes/pass-1/receipt.pdf", params={"as_of": AS_OF})
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    # 다른 세션에서는 404 (격리)
    assert other.get("/api/passes/pass-1/receipt", params={"as_of": AS_OF}).status_code == 404
    assert other.get("/api/passes/pass-1/lifecycle", params={"as_of": AS_OF}).status_code == 404


# ---------------------------------------------------------------- Track C: 시장 · AI 권한


def test_pg_market_draft_consent_and_match_notification_persist_and_stay_idempotent(pg_env):
    pool = pg_env["pool"]
    seller, buyer = _user("pg-market-seller"), _user("pg-market-buyer")
    listing_payload = {
        "industry": "필라테스",
        "region": "마포구 연남동",
        "district": "마포구",
        "neighborhood": "연남동",
        "remaining_sessions": 18,
        "total_sessions": 40,
        "price": 900_000,
        "original_price": 1_200_000,
        "actual_price": 850_000,
        "expires_on": "2027-03-31",
        "transfer_fee_known": True,
        "transfer_fee": 50_000,
    }
    draft = seller.post(
        "/api/market/listings", params={"as_of": AS_OF}, json=listing_payload
    ).json()
    assert draft["status"] == "draft" and draft["is_public"] is False
    assert seller.get("/api/market/listings").json()["count"] == 0
    lid = draft["listing_id"]

    pub = seller.post(
        f"/api/market/listings/{lid}/publish", params={"as_of": AS_OF}, json={"consent": True}
    )
    assert pub.status_code == 200 and pub.json()["status"] == "active"
    wanted = buyer.post(
        "/api/market/wanted",
        params={"as_of": AS_OF},
        json={
            "industry": "필라테스",
            "region": "마포구 연남동",
            "district": "마포구",
            "neighborhood": "연남동",
            "max_budget": 1_000_000,
            "min_remaining_sessions": 10,
        },
    ).json()
    assert wanted["status"] == "active" and wanted["match_consent"] is False
    assert seller.get("/api/market/matches", params={"as_of": AS_OF}).json()["count"] == 0
    buyer.post(
        f"/api/market/wanted/{wanted['wanted_id']}/publish",
        params={"as_of": AS_OF},
        json={"consent": True},
    )
    matches = seller.get("/api/market/matches", params={"as_of": AS_OF}).json()
    assert matches["count"] == 1 and matches["items"][0]["score"] == 100

    # 알림이 PG docs에 남고, 재시작 뒤 matches를 다시 불러도 중복 생성되지 않는다
    notes = seller.get("/api/notifications").json()["items"]
    ids = [n["notification_id"] for n in notes if n["code"] == "MARKET_MATCH"]
    assert ids == [f"ntf-market-match-{lid}-{wanted['wanted_id']}"]
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT count(*) FROM docs WHERE kind = 'notification' AND doc_id = %s",
            (ids[0],),
        ).fetchone()
    assert row[0] == 2  # 판매자와 구매자에게 한 건씩

    app.state.sessions = pg_env["make_sessions"]()
    again = seller.get("/api/market/matches", params={"as_of": AS_OF}).json()
    assert again["match_notifications"]["created"] == 0
    assert again["match_notifications"]["existing"] == 1
    # 시세는 희망가/실거래가/월당 구분을 유지하며 PG 재시작 뒤에도 같다
    price = seller.get("/api/market/prices", params={"as_of": AS_OF}).json()
    g = price["groups"][0]
    assert g["asking_price"]["median"] == 900_000
    assert g["actual_price"]["median"] == 850_000
    assert g["price_per_month"]["sample_count"] == 1
    assert "실거래" not in json.dumps(price, ensure_ascii=False)


def test_pg_authority_grant_consumption_survives_restart(pg_env):
    """사용자 직접 동의의 소비(1회성) 기록이 PG 세션 문서에 남아 재시작 뒤 재사용을 막는다."""
    owner = _user("pg-authority")
    principal = owner.get("/api/me").json()["user_id"]
    store = app.state.sessions.get(owner.cookies.get("kch_session"))
    gate = AuthorityGate(store)
    payload = {"amount_krw": 2900, "to": "center:yeonnam"}
    grant = gate.grant(
        principal=principal,
        action=Action.MAKE_PAYMENT,
        target="center:yeonnam",
        payload=payload,
    )
    # 재시작 모사: 세션 레지스트리를 새로 만들어도 docs(security_authority_grant)가 PG에 있다
    app.state.sessions = pg_env["make_sessions"]()
    new_store = app.state.sessions.get(owner.cookies.get("kch_session"))
    new_gate = AuthorityGate(new_store)
    grant_doc = new_store.get_doc(GRANT_KIND, grant["grant_id"])
    assert grant_doc is not None and grant_doc[1]["consumed_at"] is None

    from app.security.authority import ActionRequest, AuthorityError

    req = ActionRequest(
        action=Action.MAKE_PAYMENT,
        principal=principal,
        target="center:yeonnam",
        origin="gmail",
        payload=payload,
    )
    auth = new_gate.authorize(req)
    assert auth["grant_id"] == grant["grant_id"]
    # 소비 기록이 PG에 남아 또 재시작해도 같은 동의를 다시 쓸 수 없다
    app.state.sessions = pg_env["make_sessions"]()
    third_store = app.state.sessions.get(owner.cookies.get("kch_session"))
    third_gate = AuthorityGate(third_store)
    with pytest.raises(AuthorityError) as e:
        third_gate.authorize(req)
    assert e.value.code == "authority_required"
    assert third_store.get_doc(GRANT_KIND, grant["grant_id"])[1]["consumed_at"] is not None
