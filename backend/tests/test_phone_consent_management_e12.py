"""E12 전화 업무 동의 관리 — 동의 등록·목록·철회 API(실제 발신 없음)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.session import SessionCreateLimiter


@pytest.fixture(autouse=True)
def _many_sessions():
    old = getattr(app.state, "session_limiter", None)
    app.state.session_limiter = SessionCreateLimiter(limit=100_000, window_s=600)
    yield
    app.state.session_limiter = (
        old if old is not None else SessionCreateLimiter(limit=20, window_s=600)
    )


def _session_client() -> TestClient:
    c = TestClient(app)
    r = c.post("/api/session")
    assert r.status_code in (200, 201), r.text
    return c


def _consent(c: TestClient, purpose: str = "센터 환불 확인", summary: str = "환불 일정 문의"):
    r = c.post(
        "/api/phone-consents",
        json={
            "purpose": purpose,
            "summary": summary,
            "consent_given": True,
            "target_label": "A필라테스 연남점",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_revoke_phone_consent_marks_revoked_and_keeps_audit_chain_valid():
    c = _session_client()
    first = _consent(c)
    second = _consent(c, "카드사 문의", "할부 항변권 확인")
    assert first["call_placed"] is False and "revoked_at" not in first

    revoked = c.delete(f"/api/phone-consents/{first['consent_id']}", params={"reason": "직접 진행"})
    assert revoked.status_code == 200, revoked.text
    body = revoked.json()
    assert body["idempotent"] is False
    assert body["status"] == "revoked"
    assert body["revoked_at"]
    assert body["revocation_reason"] == "직접 진행"
    assert body["revocation"]["event"] == "phone_consent_revoked"
    assert body["call_placed"] is False
    # 해시 체인에 들어가는 값은 그대로다
    assert body["audit"] == first["audit"]
    assert body["purpose"] == first["purpose"] and body["summary"] == first["summary"]

    # 두 번째 철회는 같은 결과(멱등)
    again = c.delete(f"/api/phone-consents/{first['consent_id']}")
    assert again.status_code == 200
    assert again.json()["idempotent"] is True
    assert again.json()["revoked_at"] == body["revoked_at"]

    listing = c.get("/api/phone-consents").json()
    assert listing["count"] == 2
    assert listing["active_count"] == 1
    assert listing["revoked_count"] == 1
    assert listing["audit_chain_valid"] is True
    assert listing["head_hash"] == second["audit"]["hash"]
    by_id = {x["consent_id"]: x for x in listing["consents"]}
    assert by_id[first["consent_id"]]["revoked_at"] == body["revoked_at"]
    assert "revoked_at" not in by_id[second["consent_id"]]
    assert all(x["call_placed"] is False for x in listing["consents"])


def test_revoke_unknown_consent_is_404_and_other_session_cannot_revoke_it():
    owner = _session_client()
    other = _session_client()
    rec = _consent(owner)

    missing = owner.delete("/api/phone-consents/pc-nope")
    assert missing.status_code == 404
    assert missing.json()["error"] == "consent_not_found"

    # 세션 저장소가 달라 다른 세션에서는 찾을 수 없다(403이 아니라 404)
    foreign = other.delete(f"/api/phone-consents/{rec['consent_id']}")
    assert foreign.status_code == 404
    assert owner.get("/api/phone-consents").json()["active_count"] == 1


def test_revoke_validates_reason_length_and_new_consent_after_revoke_keeps_sequence():
    c = _session_client()
    rec = _consent(c)
    too_long = c.delete(f"/api/phone-consents/{rec['consent_id']}", params={"reason": "가" * 201})
    assert too_long.status_code == 422
    assert too_long.json()["error"] == "invalid_reason"
    # 실패한 철회는 기록을 바꾸지 않는다
    assert c.get("/api/phone-consents").json()["active_count"] == 1

    assert c.delete(f"/api/phone-consents/{rec['consent_id']}").status_code == 200
    third = _consent(c, "보험사 문의", "해지 환급금 확인")
    assert third["seq"] == 2
    assert third["audit"]["prev_hash"] == rec["audit"]["hash"]
    listing = c.get("/api/phone-consents").json()
    assert listing["audit_chain_valid"] is True
    assert listing["active_count"] == 1
    assert listing["revoked_count"] == 1
