"""통합 회귀 — 평가 2.2 핫픽스(34bf455) + Track B-P1·C·D(ecafc8e) 의도가 함께 유지되는지.

두 작업이 같은 파일(check API·check service·config·.env.example)을 건드려 충돌을 해소했으므로,
해소 뒤에도 다음이 **동시에** 성립하는지 HTTP 경계에서 확인한다.

1. 비회원 점검: 영속 미저장(TTL 임시 캐시) + 소유 쿠키 바인딩(check_id IDOR 404 · H23-ATK-11)
2. 공유 /api/r/{token}: 미결제 유료 잠금(fail-closed · H23-PAY-06) → 비회원 잠금 해제 뒤 공개
3. 계정 저장본 점검: 공유 뒤 잠금 해제하면 공유 리포트도 다시 열림(_refresh_shares)
4. 비회원 /api/check/analyze 레이트리밋 429(기본 20/분)과 재시도 헤더
5. 잔여 PII 마스킹 실패는 422 masking_failed로 공유 자체를 막는다(잠금보다 앞선 fail-closed)
6. HOLD 항목의 상태·사유는 잠긴 공유 항목에도 남는다
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.check import service as check_service
from app.check.store import CheckRegistry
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
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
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


def _login(c: TestClient, subject: str = "owner") -> str:
    app.state.oauth_provider = StubOAuthProvider(subject=subject, email=f"{subject}@example.local")
    assert c.post("/api/session").status_code == 201
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    return login.json()["user_id"]


def test_guest_ttl_cookie_binding_and_unpaid_share_lock_then_unlock(env, monkeypatch):
    """비회원 점검은 임시 캐시·소유 쿠키에만 있고, 공유는 미결제 잠금 → 해제 뒤 열린다."""
    owner = TestClient(app)
    r = owner.post("/api/check/analyze", json={"text": PII_CONTRACT})
    assert r.status_code == 201, r.text
    body = r.json()
    cid = body["check_id"]
    assert body["storage"] == "ephemeral_guest_ttl"
    # P0: 영속 CheckRegistry에는 점검 레코드가 없고, 소유 쿠키가 묶인 임시 캐시에만 있다
    assert app.state.check_registry.get_check(cid) is None
    assert app.state.guest_check_cache.count() == 1

    # H23-ATK-11: check_id만 알아도 다른 클라이언트는 조회·공유·해제 모두 404
    stolen = TestClient(app)
    assert stolen.get(f"/api/check/{cid}").status_code == 404
    assert stolen.post(f"/api/check/{cid}/share").status_code == 404
    assert stolen.post(f"/api/check/{cid}/unlock").status_code == 404

    # H23-PAY-06: 미결제 공유 리포트는 무료 요약 1항목 외 잠김(fail-closed)
    token = owner.post(f"/api/check/{cid}/share").json()["token"]
    view = TestClient(app).get(f"/api/r/{token}").json()
    assert view["paid"] is False and view["locked_count"] == 4
    assert view["items"][0]["locked"] is False and view["items"][0]["evidence"] == []
    for it in view["items"][1:]:
        assert it["locked"] is True and it["blurred"] is True
        assert it["summary"] is None and it["details"] is None and it["evidence"] == []
    raw = TestClient(app).get(f"/api/r/{token}").text
    for secret in ("홍길동", "010-1234-5678", "hong@example.com", "PAY-20261222-0001"):
        assert secret not in raw

    # 잠금 해제 뒤에는 같은 공유 링크가 열린다(읽을 때 현재 paid로 재평가 + 공유 갱신)
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    assert owner.post(f"/api/check/{cid}/unlock").status_code == 200
    view = TestClient(app).get(f"/api/r/{token}").json()
    assert view["paid"] is True and view["locked_count"] == 0
    assert any(it["evidence"] and it["details"] for it in view["items"])


def test_account_check_share_refreshes_after_unlock(env, monkeypatch):
    """로그인 계정 저장본은 CheckRegistry에 없으므로 해제 시 공유 리포트를 다시 만든다."""
    c = TestClient(app)
    _login(c, "member")
    r = c.post("/api/check/analyze", json={"text": PII_CONTRACT})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["storage"] == "account"
    assert app.state.guest_check_cache is None or app.state.guest_check_cache.count() == 0
    cid = body["check_id"]

    token = c.post(f"/api/check/{cid}/share").json()["token"]
    before = c.get(f"/api/r/{token}").json()
    assert before["paid"] is False and before["locked_count"] == 4

    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    assert c.post(f"/api/check/{cid}/unlock").status_code == 200
    after = c.get(f"/api/r/{token}").json()
    assert after["paid"] is True and after["locked_count"] == 0
    assert any(it["evidence"] and it["details"] for it in after["items"])


def test_guest_analyze_rate_limit_429_with_retry_after(env):
    """기본 한도(20/분)에서 21번째 요청은 429 rate_limited + Retry-After."""
    c = TestClient(app)
    payload = {"text": "제1조 (위약금) 위약금은 10%로 한다."}
    codes = [c.post("/api/check/analyze", json=payload).status_code for _ in range(21)]
    assert codes == [201] * 20 + [429]
    r = c.post("/api/check/analyze", json=payload)
    assert r.status_code == 429 and r.json()["error"] == "rate_limited"
    assert int(r.headers["Retry-After"]) >= 1
    assert r.json()["limits"] == {"per_min": 20, "per_hour": 120}


def test_residual_pii_blocks_share_before_lock_layers(env, monkeypatch):
    """잔여 PII가 남으면 잠금 여부와 무관하게 공유 토큰을 발급하지 않는다(422)."""
    a = TestClient(app)
    cid = a.post("/api/check/analyze", json={"text": PII_CONTRACT}).json()["check_id"]
    real = check_service._residual_pii
    monkeypatch.setattr(check_service, "_residual_pii", lambda payload: ["phone"])
    share = a.post(f"/api/check/{cid}/share")
    assert share.status_code == 422 and share.json()["error"] == "masking_failed"
    assert app.state.check_registry._data["share"] == {}
    monkeypatch.setattr(check_service, "_residual_pii", real)


def test_hold_fields_survive_share_lock(env):
    """HOLD 항목은 잠긴 공유 항목에도 상태·사유가 남고 요약·근거·상세는 비운다."""
    a = TestClient(app)
    r = a.post("/api/check/analyze", json={"text": AMBIGUOUS_CONTRACT})
    assert r.status_code == 201, r.text
    assert r.json()["summary"]["hold"] is True
    cid = r.json()["check_id"]
    token = a.post(f"/api/check/{cid}/share").json()["token"]
    view = a.get(f"/api/r/{token}").json()
    locked = [it for it in view["items"] if it["locked"]]
    assert len(locked) == 4
    for it in locked:
        assert it["status"] == "hold" and it["hold"] is True
        assert it["hold_reason"]["code"] == "clause_not_found"
        assert it["summary"] is None and it["details"] is None and it["evidence"] == []
