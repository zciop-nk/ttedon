"""Track B P0/P1: 비회원 점검 기본 미저장·TTL·재사용 제한·승계 삭제·fail-closed·HOLD."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.check import service as check_service
from app.check.store import CheckRegistry, GuestCheckCache
from app.config import get_settings
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"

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

AMBIGUOUS_CONTRACT = "계약서\n업체명: 한빛요가\n오늘도 이용해 주셔서 감사합니다.\n"


@pytest.fixture
def env(monkeypatch):
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=20, seed_fixtures=False)
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "check_registry", None),
        getattr(app.state, "guest_check_cache", None),
        getattr(app.state, "oauth_provider", None),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    app.state.check_registry = CheckRegistry()
    app.state.guest_check_cache = None
    app.state.oauth_provider = StubOAuthProvider()
    monkeypatch.setattr(get_settings(), "payment_test_mode", False)
    try:
        yield reg
    finally:
        (
            app.state.sessions,
            app.state.session_limiter,
            app.state.check_registry,
            app.state.guest_check_cache,
            app.state.oauth_provider,
        ) = old


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _login(c: TestClient, subject: str = "owner") -> str:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return login.json()["user_id"]


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_guest_check_is_not_persisted_by_default_and_bound_to_owner_client(env):
    a = TestClient(app)  # 쿠키 없는 새 클라이언트(세션 생성 전)
    r = a.post("/api/check/analyze", json={"text": PII_CONTRACT})
    assert r.status_code == 201, r.text
    body = r.json()
    cid = body["check_id"]
    # 기본 미저장: 영속 CheckRegistry에는 점검 레코드가 없다
    assert app.state.check_registry.get_check(cid) is None
    # 비회원 임시 캐시에만 있고 TTL·보관 방식이 응답에 표시된다
    assert body["storage"] == "ephemeral_guest_ttl"
    assert body["expires_at"] and body["ttl_s"] == get_settings().guest_check_ttl_s
    assert app.state.guest_check_cache.count() == 1

    # 소유 브라우저(쿠키 보유)는 조회 가능
    assert a.get(f"/api/check/{cid}").status_code == 200

    # check_id만 탈취한 다른 클라이언트는 조회·공유·이탈 모두 404
    b = TestClient(app)
    assert b.get(f"/api/check/{cid}").status_code == 404
    assert b.post(f"/api/check/{cid}/share").status_code == 404
    assert b.post(f"/api/check/{cid}/unlock").status_code == 404
    assert b.post(f"/api/check/{cid}/claim").status_code == 401  # 로그인 전


def test_guest_check_ttl_expires_with_410_and_is_purged(env):
    clock = _Clock()
    cache = GuestCheckCache(ttl_s=60, clock=clock)
    app.state.guest_check_cache = cache
    c = TestClient(app)
    r = c.post("/api/check/analyze", json={"text": PII_CONTRACT})
    assert r.status_code == 201
    cid = r.json()["check_id"]
    assert c.get(f"/api/check/{cid}").status_code == 200

    clock.now += 59.9  # TTL 직전까지는 조회 가능
    assert c.get(f"/api/check/{cid}").status_code == 200
    clock.now += 0.2  # TTL 경과 → 410 check_expired (재사용 불가)
    expired = c.get(f"/api/check/{cid}")
    assert expired.status_code == 410 and expired.json()["error"] == "check_expired"
    assert c.post(f"/api/check/{cid}/share").status_code == 410
    assert c.post(f"/api/check/{cid}/claim").status_code == 401  # 로그인 확인이 먼저

    # grace(1시간)가 지나면 임시 레코드는 실제로 정리된다
    clock.now += cache.GRACE_S + 1
    cache.get("anything", "token")  # purge 트리거
    assert cache.exists(cid) is False and cache.count() == 0
    assert c.get(f"/api/check/{cid}").status_code == 404


def test_claim_moves_to_account_deletes_guest_record_and_is_idempotent(env):
    c = TestClient(app)
    r = c.post("/api/check/analyze", json={"text": PII_CONTRACT})
    cid = r.json()["check_id"]
    assert app.state.guest_check_cache.exists(cid)

    _login(c, "claimer")
    claimed = c.post(f"/api/check/{cid}/claim")
    assert claimed.status_code == 200, claimed.text
    cb = claimed.json()
    assert cb["claimed"] is True and cb["already_claimed"] is False
    assert cb["guest_record_deleted"] is True

    # 게스트 임시 레코드 실제 삭제 + 영속 CheckRegistry에도 없음
    assert app.state.guest_check_cache.exists(cid) is False
    assert app.state.check_registry.get_check(cid) is None
    # 계정 세션 저장소 문서로 옮겨진다
    store = app.state.sessions.get(c.cookies.get("kch_session"))
    doc = store.get_doc("check_report", cid)
    assert doc is not None and doc[1]["claimed_by"] == cb["user_id"]
    assert doc[1]["storage"] == "account" and doc[1]["claim_id"] == f"claim-{cid}"

    # 승계 뒤 계정 로그인으로 조회·PDF 가능(유료 아님 → 미리보기·PDF 402)
    assert c.get(f"/api/check/{cid}").status_code == 200
    assert c.get(f"/api/check/{cid}/report.pdf").status_code == 402

    # 같은 사용자가 다시 승계 → 멱등(중복 승계 없음, 문서 1건)
    again = c.post(f"/api/check/{cid}/claim")
    assert again.status_code == 200 and again.json()["already_claimed"] is True
    assert len(store.list_docs("check_report")) == 1

    # 다른 계정은 이관된 점검에 접근할 수 없다
    other = TestClient(app)
    assert other.post("/api/session").status_code == 201
    _login(other, "other-person")
    assert other.get(f"/api/check/{cid}").status_code == 404
    assert other.post(f"/api/check/{cid}/claim").status_code == 404


def test_claim_accepts_check_id_as_one_time_claim_token_after_login(env):
    """로그인한 사용자가 check_id(1회용 승계 토큰)만으로 승계 할 수 있지만 1회뿐이다."""
    a = TestClient(app)
    cid = a.post("/api/check/analyze", json={"text": PII_CONTRACT}).json()["check_id"]
    owner = TestClient(app)  # 점검한 브라우저와 다른 클라이언트(쿠키 없음)에서 로그인만 한 상태
    _login(owner, "other-browser")
    claimed = owner.post(f"/api/check/{cid}/claim")
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["saved_to_account"] is True and claimed.json()["guest_record_deleted"]
    assert app.state.guest_check_cache.count() == 0
    # 원래 브라우저 쿠키도 게스트 레코드가 삭제돼 더는 못 읽는다
    assert a.get(f"/api/check/{cid}").status_code == 404
    # 제3의 계정이 같은 check_id로 또 승계 시도 → 404 (1회용)
    third = TestClient(app)
    assert third.post("/api/session").status_code == 201
    _login(third, "third-person")
    assert third.post(f"/api/check/{cid}/claim").status_code == 404
    assert third.get(f"/api/check/{cid}").status_code == 404
    # 승계한 계정은 계속 읽을 수 있다
    assert owner.get(f"/api/check/{cid}").status_code == 200


def test_login_before_analyze_stores_in_account_not_guest_cache(env):
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    _login(c, "member")
    r = c.post("/api/check/analyze", json={"text": PII_CONTRACT})
    assert r.status_code == 201
    body = r.json()
    assert body["storage"] == "account"
    assert app.state.guest_check_cache is None or app.state.guest_check_cache.count() == 0
    assert app.state.check_registry.get_check(body["check_id"]) is None
    assert c.get(f"/api/check/{body['check_id']}").status_code == 200


def test_masking_failure_blocks_storage_and_share_fail_closed(env, monkeypatch):
    a = TestClient(app)
    real_residual = check_service._residual_pii
    # 1) 저장 단계: 마스킹 검증 실패 → 422, 캐시·레지스트리 어디에도 남지 않는다
    monkeypatch.setattr(check_service, "_residual_pii", lambda payload: ["phone"])
    blocked = a.post("/api/check/analyze", json={"text": PII_CONTRACT})
    assert blocked.status_code == 422 and blocked.json()["error"] == "masking_failed"
    assert app.state.guest_check_cache is None or app.state.guest_check_cache.count() == 0
    assert app.state.check_registry.get_check("any") is None
    monkeypatch.setattr(check_service, "_residual_pii", real_residual)

    # 정상 저장 후 공유 단계에서 잔여 PII가 감지되면 링크를 발급하지 않는다
    ok = a.post("/api/check/analyze", json={"text": PII_CONTRACT})
    assert ok.status_code == 201
    cid = ok.json()["check_id"]
    monkeypatch.setattr(check_service, "_residual_pii", lambda payload: ["phone"])
    share = a.post(f"/api/check/{cid}/share")
    assert share.status_code == 422 and share.json()["error"] == "masking_failed"
    # 토큰이 저장되지 않았다 (공유 레지스트리 비어 있음)
    assert app.state.check_registry._data["share"] == {}
    record = app.state.guest_check_cache.get(cid, a.cookies.get("kch_check"))[1]
    with pytest.raises(check_service.CheckError) as e:
        check_service.build_share_report(record)
    assert e.value.code == "masking_failed" and e.value.status == 422
    monkeypatch.setattr(check_service, "_residual_pii", real_residual)

    # 정상 상태에서는 공유 발급(대조군)
    good = a.post(f"/api/check/{cid}/share")
    assert good.status_code == 200 and good.json()["token"]


def test_hold_status_reason_fields_and_transition(env):
    a = TestClient(app)
    # 1) 모호한 계약서: 근거 조항을 찾지 못한 항목은 HOLD + 구체 사유
    r = a.post("/api/check/analyze", json={"text": AMBIGUOUS_CONTRACT})
    assert r.status_code == 201
    body = r.json()
    assert body["summary"]["hold"] is True and body["summary"]["hold_count"] == 5
    for item in body["items"]:
        assert item["verification"] == "estimated"
        assert item["status"] == "hold" and item["hold"] is True
        assert item["hold_reason"]["code"] == "clause_not_found"
        assert "근거 조항" in item["hold_reason"]["label"]
        assert item["hold_reason"]["requires"] == ["contract_clause_or_center_confirmation"]
        assert item["hold_reasons"][0]["code"] == "clause_not_found"
        assert item["status_transition"] == {
            "state": "hold",
            "trigger": "clause_confirmed",
            "to": ["risk", "caution", "ok"],
            "automatic": False,
        }

    # 2) 확인된 판정은 hold가 아니다
    confirmed = a.post("/api/check/analyze", json={"text": PII_CONTRACT}).json()
    assert confirmed["summary"]["hold"] is False and confirmed["summary"]["hold_count"] == 0
    by_id = {i["id"]: i for i in confirmed["items"]}
    assert by_id["penalty"]["status"] == "risk" and by_id["penalty"]["hold"] is False
    assert by_id["penalty"]["hold_reason"] is None

    # 3) HOLD 전이: 근거 확인 후에만 risk/caution/ok로 전이, 비-HOLD는 409
    hold_item = body["items"][0]
    moved = check_service.transition_hold(hold_item, to_status="caution", reason="center_reply")
    assert moved["status"] == "caution" and moved["hold"] is False
    assert moved["verification"] == "confirmed" and moved["level"] == "amber"
    assert moved["status_transition"]["from"] == "hold"
    assert hold_item["status"] == "hold"  # 원본 불변
    with pytest.raises(check_service.CheckError) as e:
        check_service.transition_hold(moved, to_status="risk")
    assert e.value.status == 409 and e.value.code == "invalid_transition"
    with pytest.raises(check_service.CheckError):
        check_service.transition_hold(hold_item, to_status="hold")
    with pytest.raises(check_service.CheckError):
        check_service.transition_hold(hold_item, to_status="bogus")


def test_public_view_copy_keeps_hold_fields_for_locked_items(env):
    a = TestClient(app)
    body = a.post("/api/check/analyze", json={"text": AMBIGUOUS_CONTRACT}).json()
    locked = [i for i in body["items"] if i["locked"]]
    assert locked
    # 잠긴 항목도 상태·HOLD 여부는 보이되 근거·상세는 비어 있다
    assert all(i["status"] == "hold" and i["hold"] is True for i in locked)
    assert all(
        i["summary"] is None and i["details"] is None and i["evidence"] == [] for i in locked
    )
    copied = copy.deepcopy(body)
    copied["items"][0]["status"] = "ok"
    assert body["items"][0]["status"] == "hold"


def test_guest_share_becomes_30_days_when_saved_to_account(env):
    from datetime import datetime, timedelta

    c = TestClient(app)
    cid = c.post("/api/check/analyze", json={"text": PII_CONTRACT}).json()["check_id"]
    share = c.post(f"/api/check/{cid}/share").json()
    created = datetime.fromisoformat(share["created_at"])
    assert datetime.fromisoformat(share["expires_at"]) - created < timedelta(hours=2)

    uid = _login(c, "sharer")
    assert c.post(f"/api/check/{cid}/claim").status_code == 200
    kept = app.state.check_registry.get_share(share["token"])
    assert datetime.fromisoformat(kept["expires_at"]) == created + timedelta(days=30)
    assert kept["owner_user_id"] == uid
    assert TestClient(app).get(f"/api/r/{share['token']}").status_code == 200
    # 계정에 저장된 점검에서 새로 만든 링크도 30일
    assert c.post(f"/api/check/{cid}/share").json()["ttl_days"] == 30

    assert c.delete("/api/account").status_code == 200
    assert TestClient(app).get(f"/api/r/{share['token']}").status_code == 404
