"""장기 업무 확장 테스트 — 음성 위임 확인 카드 → 저장 · 전화 업무 동의·감사 로그."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.approval.store import InMemoryStore
from app.main import app
from app.tasks import delegation as deleg
from app.v15.common import now_kst
from app.voice import assistant


@pytest.fixture(autouse=True)
def _many_sessions():
    """테스트가 세션을 여러 번 만들어도 IP 세션 생성 한도(기본값)에 걸리지 않게."""
    from app.session import SessionCreateLimiter

    old = getattr(app.state, "session_limiter", None)
    app.state.session_limiter = SessionCreateLimiter(limit=100_000, window_s=600)
    yield
    app.state.session_limiter = (
        old if old is not None else SessionCreateLimiter(limit=20, window_s=600)
    )


def _session_client():
    c = TestClient(app)
    r = c.post("/api/session")
    assert r.status_code in (200, 201), r.text
    return c


def test_voice_delegation_creates_confirm_card_and_save_endpoint():
    c = _session_client()
    r = c.post("/api/agent/chat", json={"message": "센터에 환불 조건 확인 좀 맡겨줘"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["intent"] == "delegate_confirm"
    card = body["pending_confirmation"]
    assert card is not None and card["action"] == "delegate_task"
    assert card["status"] == "pending"
    cid = card["confirmation_id"]

    # 아직 저장 전: 맡긴 일 0건
    assert c.get("/api/delegated-tasks").json()["count"] == 0
    got = c.get(f"/api/agent/confirmations/{cid}")
    assert got.status_code == 200 and got.json()["status"] == "pending"

    saved = c.post(f"/api/agent/confirmations/{cid}/confirm")
    assert saved.status_code == 201, saved.text
    out = saved.json()
    assert out["saved"] is True and out["duplicate"] is False
    task = out["task"]
    assert task["status"] == "saved"
    assert task["source"] == "voice_confirmation_card"
    assert task["external_send_performed"] is False
    assert out["confirmation"]["status"] == "saved"

    # 두 번 눌러도 1건
    again = c.post(f"/api/agent/confirmations/{cid}/confirm")
    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["task"]["task_id"] == task["task_id"]
    tasks = c.get("/api/delegated-tasks").json()
    assert tasks["count"] == 1
    assert tasks["tasks"][0]["task_id"] == task["task_id"]


def test_voice_send_and_payment_are_still_blocked_before_delegation():
    c = _session_client()
    blocked_send = c.post("/api/agent/chat", json={"message": "메일 보내줘"}).json()
    assert blocked_send["intent"] == "blocked_send"
    assert blocked_send["pending_confirmation"] is None
    blocked_pay = c.post("/api/agent/chat", json={"message": "결제해줘"}).json()
    assert blocked_pay["intent"] == "blocked_payment"
    assert blocked_pay["pending_confirmation"] is None


def test_confirm_card_expired_and_missing_errors():
    store = InMemoryStore()
    moment = now_kst()
    out = assistant.run_chat(store, "환불 조건 확인 맡겨줘", settings=None, now_dt=moment)
    card = out["pending_confirmation"]
    assert card is not None
    cid = card["confirmation_id"]
    # 유효시간이 지나면 410
    later = moment + timedelta(
        seconds=int(getattr(app.state.settings, "pending_confirmation_ttl_s", 600)) + 1
    )
    try:
        deleg.confirm_card(store, cid, now_dt=later)
        raise AssertionError("expired card should fail")
    except deleg.DelegationError as e:
        assert e.status == 410 and e.code == "confirmation_expired"
    try:
        deleg.confirm_card(store, "conf-nope", now_dt=moment)
        raise AssertionError("missing card should fail")
    except deleg.DelegationError as e:
        assert e.status == 404

    c = _session_client()
    assert c.post("/api/agent/confirmations/conf-nope/confirm").status_code == 404
    assert c.get("/api/agent/confirmations/conf-nope").status_code == 404


def test_phone_consent_requires_consent_and_records_hash_chained_audit_log():
    c = _session_client()
    no_consent = c.post(
        "/api/phone-consents",
        json={"purpose": "센터 환불 확인", "summary": "환불 일정 문의", "consent_given": False},
    )
    assert no_consent.status_code == 422
    assert no_consent.json()["error"] == "consent_required"

    first = c.post(
        "/api/phone-consents",
        json={
            "purpose": "센터 환불 확인",
            "summary": "환불 일정과 위약금 문의",
            "consent_given": True,
            "target_label": "A필라테스 연남점",
        },
    )
    assert first.status_code == 201, first.text
    rec1 = first.json()
    assert rec1["seq"] == 1
    assert rec1["call_placed"] is False
    assert rec1["audit"]["prev_hash"] == "0" * 64
    assert len(rec1["audit"]["hash"]) == 64

    second = c.post(
        "/api/phone-consents",
        json={"purpose": "카드사 문의", "summary": "할부 항변권 확인", "consent_given": True},
    ).json()
    assert second["seq"] == 2
    assert second["audit"]["prev_hash"] == rec1["audit"]["hash"]

    listing = c.get("/api/phone-consents").json()
    assert listing["count"] == 2
    assert listing["audit_chain_valid"] is True
    assert listing["head_hash"] == second["audit"]["hash"]
    assert all(x["call_placed"] is False for x in listing["consents"])
