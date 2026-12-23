"""Track C: 비회원 안심 점검(/api/check) · 공유 리포트(/api/r) · 이관·결제 게이트."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.provider import StubOAuthProvider
from app.check.store import CheckRegistry
from app.config import get_settings
from app.main import app
from app.passes.ocr import RuleBasedParser
from app.session import SessionCreateLimiter, SessionRegistry
from app.v15.common import now_kst
from tests._v15_helpers import CONTRACT_TEXT, make_pdf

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

SAFE_CONTRACT = """계약서
제1조 (위약금) 위약금 없음. 해지 수수료 없음.
제2조 (자동결제) 자동결제 없음.
제3조 (휴회) 휴회 가능.
제4조 (만료) 만료 후에도 남은 횟수 유지.
"""


@pytest.fixture
def check_env(monkeypatch):
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=20, seed_fixtures=False)
    old_sessions, old_lim = app.state.sessions, app.state.session_limiter
    old_oauth = getattr(app.state, "oauth_provider", None)
    old_registry = getattr(app.state, "check_registry", None)
    old_parser = getattr(app.state, "pass_parser", None)
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    app.state.oauth_provider = StubOAuthProvider()
    app.state.check_registry = CheckRegistry()
    monkeypatch.setattr(get_settings(), "payment_test_mode", False)
    try:
        yield reg
    finally:
        app.state.sessions, app.state.session_limiter = old_sessions, old_lim
        app.state.oauth_provider = old_oauth
        if old_registry is None:
            app.state.check_registry = CheckRegistry()
        else:
            app.state.check_registry = old_registry
        app.state.pass_parser = old_parser


def _analyze(c: TestClient, text: str = PII_CONTRACT, **kw) -> dict:
    r = c.post("/api/check/analyze", json={"text": text, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_preview_one_open_rest_locked_and_no_pii_or_raw_text_leaked(check_env):
    c = TestClient(app)
    body = _analyze(c)
    assert body["check_id"].startswith("chk-")
    assert body["preview"] is True and body["paid"] is False
    assert len(body["items"]) == 5
    assert {i["id"] for i in body["items"]} == {
        "penalty",
        "transfer",
        "auto_renewal",
        "pause",
        "expiry",
    }
    opened = [i for i in body["items"] if not i["locked"]]
    locked = [i for i in body["items"] if i["locked"]]
    assert len(opened) == 1 and body["locked_count"] == 4
    assert all(i["blurred"] is True for i in locked)
    assert all(
        i["summary"] is None and i["details"] is None and i["evidence"] == [] for i in locked
    )
    by_id = {i["id"]: i for i in body["items"]}
    assert by_id["penalty"]["level"] == "red"
    assert by_id["transfer"]["level"] == "red"
    assert by_id["auto_renewal"]["level"] == "amber"
    assert by_id["pause"]["level"] == "red"
    assert by_id["expiry"]["level"] == "red"
    # 모든 항목 근거 조항·추정 구분
    assert all(i["verification"] in ("confirmed", "estimated") for i in body["items"])
    assert body["summary"]["overall"] == "red"
    assert body["summary"]["caution_count"] >= 4
    assert body["summary"]["confirmed_count"] >= 4
    text = c.get(f"/api/check/{body['check_id']}").text
    for secret in ("홍길동", "010-1234-5678", "hong@example.com", "PAY-20261222-0001"):
        assert secret not in text
    assert "raw_text" not in body and "input_sha256" not in body
    assert "input_sha256" not in text
    assert (
        body["privacy"]["raw_text_stored"] is False and body["privacy"]["raw_text_exposed"] is False
    )


def test_green_amber_and_estimated_distinction(check_env):
    c = TestClient(app)
    body = _analyze(c, SAFE_CONTRACT)
    by_id = {i["id"]: i for i in body["items"]}
    assert by_id["penalty"]["level"] == "green"
    assert by_id["auto_renewal"]["level"] == "green"
    assert by_id["pause"]["level"] == "green"
    assert by_id["expiry"]["level"] == "green"
    assert by_id["expiry"]["verification"] == "confirmed"
    # 조항이 없는 문서는 추정으로 표시되고 지어내지 않는다
    est = _analyze(c, "계약서\n업체명: 테스트센터\n오늘도 좋은 하루 되세요.")
    assert est["summary"]["confirmed_count"] == 0
    assert est["summary"]["estimated_count"] == 5
    assert est["summary"]["overall"] == "amber"


def test_deterministic_same_input_same_result(check_env):
    c = TestClient(app)
    a = _analyze(c, PII_CONTRACT)
    b = _analyze(c, PII_CONTRACT)
    assert a["check_id"] != b["check_id"]
    assert a["summary"] == b["summary"]
    assert a["items"] == b["items"]


def test_unlock_default_501_and_test_mode_full_report_and_pdf(check_env, monkeypatch):
    c = TestClient(app)
    body = _analyze(c)
    cid = body["check_id"]
    r = c.post(f"/api/check/{cid}/unlock")
    assert r.status_code == 501
    assert r.json()["error"] == "payment_not_configured"
    assert c.get(f"/api/check/{cid}").json()["paid"] is False
    assert c.get(f"/api/check/{cid}/report.pdf").status_code == 402

    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    r = c.post(f"/api/check/{cid}/unlock")
    assert r.status_code == 200, r.text
    unlocked = r.json()
    assert unlocked["paid"] is True and unlocked["preview"] is False
    assert unlocked["locked_count"] == 0
    assert all(i["locked"] is False for i in unlocked["items"])
    assert all(i["evidence"] for i in unlocked["items"] if i["id"] != "transfer")
    assert c.get(f"/api/check/{cid}").json()["paid"] is True
    pdf = c.get(f"/api/check/{cid}/report.pdf")
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    assert c.get(f"/api/check/{cid}/pdf").status_code == 200


def test_share_masks_identity_contact_payment_and_counts_views_and_expiry(check_env):
    c = TestClient(app)
    body = _analyze(c)
    cid = body["check_id"]
    share = c.post(f"/api/check/{cid}/share")
    assert share.status_code == 200, share.text
    s = share.json()
    assert s["path"] == f"/r/{s['token']}"
    # 비회원 링크는 점검의 임시 보관이 정리될 때 함께 닫힌다. 30일이라고 말하지 않는다
    assert s["ttl_days"] == 0
    kept = datetime.fromisoformat(body["expires_at"])
    assert datetime.fromisoformat(s["expires_at"]) == kept + timedelta(hours=1)

    pub1 = c.get(f"/api/r/{s['token']}")
    assert pub1.status_code == 200, pub1.text
    p1 = pub1.json()
    assert p1["public"] is True and p1["views"] == 1
    assert p1["privacy"]["masked"] is True
    raw_public = pub1.text
    for secret in ("홍길동", "010-1234-5678", "hong@example.com", "PAY-20261222-0001"):
        assert secret not in raw_public
    pub2 = c.get(f"/api/r/{s['token']}").json()
    assert pub2["views"] == 2

    # mask_pii=false로 저장해도 공개 공유는 이름·연락처를 다시 마스킹한다
    no_mask = _analyze(c, PII_CONTRACT, mask_pii=False)
    s2 = c.post(f"/api/check/{no_mask['check_id']}/share").json()
    p2 = c.get(f"/api/r/{s2['token']}").json()
    assert "홍길동" not in c.get(f"/api/r/{s2['token']}").text
    assert p2["privacy"]["masked"] is True

    # 만료: 30일 지난 공유 레코드는 410 share_expired
    reg = app.state.check_registry
    stored = reg.get_share(s["token"])
    stored["expires_at"] = (now_kst() - timedelta(days=1)).isoformat()
    reg.save_share(stored)
    expired = c.get(f"/api/r/{s['token']}")
    assert expired.status_code == 410 and expired.json()["error"] == "share_expired"


def test_claim_requires_login_then_owner_isolated(check_env, monkeypatch):
    c = TestClient(app)
    body = _analyze(c)
    cid = body["check_id"]
    assert c.post(f"/api/check/{cid}/claim").status_code == 401

    assert c.post("/api/session").status_code == 201
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    user_id = login.json()["user_id"]
    claimed = c.post(f"/api/check/{cid}/claim")
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["claimed"] is True and claimed.json()["user_id"] == user_id
    sid = c.cookies.get("kch_session")
    store = app.state.sessions.get(sid)
    assert store.get_doc("check_report", cid) is not None

    # 다른 계정은 이관된 점검에 접근할 수 없다(404)
    monkeypatch.setattr(
        app.state, "oauth_provider", StubOAuthProvider(subject="other", email="other@example.local")
    )
    other = TestClient(app)
    assert other.post("/api/session").status_code == 201
    assert other.get("/api/auth/google/login", follow_redirects=True).status_code == 200
    assert other.get(f"/api/check/{cid}").status_code == 404
    assert other.post(f"/api/check/{cid}/share").status_code == 404
    assert other.post(f"/api/check/{cid}/claim").status_code == 404


def test_upload_reuses_ocr_and_reports_honest_ocr_status(check_env):
    c = TestClient(app)
    app.state.pass_parser = RuleBasedParser()
    pdf = make_pdf([CONTRACT_TEXT])
    r = c.post(
        "/api/check/analyze",
        files={"file": ("contract.pdf", pdf, "application/pdf")},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["source"] == "upload"
    assert body["ocr"]["parser"] == "rule"
    assert body["ocr"]["status"] == "text_layer"
    assert body["ocr"]["measured"] is False
    assert len(body["items"]) == 5
    assert body["preview"] is True

    bad = c.post("/api/check/analyze", files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert bad.status_code == 415


def test_analyze_validation_empty_or_mixed(check_env):
    c = TestClient(app)
    assert c.post("/api/check/analyze", json={"text": "   "}).status_code == 422
    mixed = c.post(
        "/api/check/analyze",
        json={"text": "양도 가능", "clauses": [{"text": "양도 가능"}]},
    )
    assert mixed.status_code == 422 and mixed.json()["error"] == "mixed_input"
    too_big = c.post("/api/check/analyze", json={"text": "가" * 50001})
    assert too_big.status_code == 413
