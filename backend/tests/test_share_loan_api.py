"""UI-06 상대방 공유 링크: 만료·취소·PII 마스킹·권한·상태 동기화·멱등."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.events.event_log import EventLogRegistry
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry
from app.share import loan as share_service
from app.share.store import LoanShareRegistry
from app.v15.common import now_kst

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def share_env():
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=20, seed_fixtures=False)
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "share_registry", None),
        getattr(app.state, "event_log_registry", None),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    app.state.share_registry = LoanShareRegistry()
    app.state.event_log_registry = EventLogRegistry()
    try:
        yield reg
    finally:
        (
            app.state.sessions,
            app.state.session_limiter,
            app.state.share_registry,
            app.state.event_log_registry,
        ) = old


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _loan_with_repayment(c: TestClient) -> str:
    r = c.post(
        "/api/loans",
        json={
            "role": "lender",
            "counterparty_ref": "홍길동 010-1111-2222",
            "principal": 1_000_000,
            "due_on": "2027-01-15",
            "interest_kind": "none_explicit",
            "interest_basis": "msg-1",
            "funded": True,
        },
    )
    assert r.status_code == 201, r.text
    loan_id = r.json()["loan"]["loan_id"]
    rep = c.post(
        f"/api/loans/{loan_id}/repayments",
        json={"amount": 100_000, "on": "2026-12-20", "evidence_ref": "receipt-1"},
    )
    assert rep.status_code == 200, rep.text
    return loan_id


def _create_share(c: TestClient, loan_id: str, **kw) -> dict:
    r = c.post("/api/share/loan", json={"loan_id": loan_id, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_share_create_requires_session_and_masks_pii(share_env):
    anon = TestClient(app)
    assert anon.post("/api/share/loan", json={"loan_id": "x"}).status_code == 401

    owner = _guest()
    loan_id = _loan_with_repayment(owner)
    out = _create_share(owner, loan_id, expires_in_hours=2)
    token = out["token"]
    assert out["status"] == "active" and out["expires_in_hours"] == 2
    assert out["path"] == f"/api/share/loan/{token}"

    # 상대방은 계정 없이 공개 링크를 조회한다(조회수 증가)
    guest = TestClient(app)
    r = guest.get(f"/api/share/loan/{token}")
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["status"] == "active" and view["views"] == 1
    assert view["allowed_actions"] == ["confirm", "request_change"]
    assert "홍길동" not in r.text and "010-1111-2222" not in r.text
    assert view["loan"]["counterparty_ref"].startswith("***")
    assert guest.get(f"/api/share/loan/{token}").json()["views"] == 2
    # 소유자 세션 ID 등 내부 정보는 공개 응답에 없다
    assert "owner_session_id" not in r.text and "owner_user_id" not in r.text


def test_counterparty_confirm_syncs_loan_state_and_is_idempotent(share_env):
    owner = _guest()
    loan_id = _loan_with_repayment(owner)
    token = _create_share(owner, loan_id, expires_in_hours=4)["token"]

    guest = TestClient(app)
    body = {"action": "confirm", "idempotency_key": "resp-key-1"}
    r = guest.post(f"/api/share/loan/{token}/respond", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["duplicate"] is False
    assert out["share"]["status"] == "responded"
    assert out["share"]["allowed_actions"] == []
    assert out["response"]["action"] == "confirm"
    assert out["response"]["state_sync"]["status"] == "synced_confirmation"
    assert out["response"]["state_sync"]["loan_status"] == "active"
    event_id = out["response"]["state_sync"]["event_id"]
    assert isinstance(event_id, int) and event_id >= 1
    # 소유자 화면이 '상대가 한 확인'과 '내가 한 확인'을 구분할 수 있게 사건 번호를 함께 준다
    newest = owner.get(f"/api/loans/{loan_id}").json()["cases"][0]
    assert newest["meta"]["kind"] == "confirmation"
    assert out["response"]["state_sync"]["case_id"] == newest["case"]["case_id"]

    same = guest.post(f"/api/share/loan/{token}/respond", json=body)
    assert same.status_code == 200
    assert same.json()["duplicate"] is True
    assert same.json()["response"]["response_id"] == out["response"]["response_id"]
    other = guest.post(
        f"/api/share/loan/{token}/respond",
        json={"action": "confirm", "idempotency_key": "another-key"},
    )
    assert other.status_code == 409 and other.json()["error"] == "already_responded"

    # 실제 차용 저장소에 상대 확인이 반영됐다 (기존 loans.service.confirm 재사용)
    store = app.state.sessions.get(owner.cookies.get("kch_session"))
    state = store.get_doc("loan_state", loan_id)[1]
    assert len(state["confirmations"]) == 1
    assert state["confirmations"][0]["actor_role"] == "counterparty"
    # 상태 동기화 이벤트가 소유자 스트림에 남는다 (created 1건 + responded 1건)
    ev = owner.get(f"/api/event-streams/loan:{loan_id}").json()
    assert [e["event_type"] for e in ev["events"]] == [
        "share.loan.created",
        "share.loan.responded",
    ]
    assert [e["event_id"] for e in ev["events"]] == [1, 2]


def test_request_change_with_reschedule_syncs_and_masks_message(share_env):
    owner = _guest()
    loan_id = _loan_with_repayment(owner)
    token = _create_share(owner, loan_id)["token"]
    guest = TestClient(app)
    r = guest.post(
        f"/api/share/loan/{token}/respond",
        json={
            "action": "request_change",
            "message": "김철수 010-9999-8888 다음 주로 바꿔 주세요",
            "proposed_due_on": "2027-01-22",
            "idempotency_key": "change-1",
        },
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["response"]["state_sync"]["status"] == "synced_response"
    assert out["response"]["proposed_due_on"] == "2027-01-22"
    assert "010-9999-8888" not in r.text and "김철수" not in r.text
    assert "***" in out["response"]["message"]
    # 공개 조회에도 응답이 보이고 PII는 없다
    view = guest.get(f"/api/share/loan/{token}")
    assert view.status_code == 200
    assert view.json()["already_responded"] is True
    assert view.json()["response"]["proposed_due_on"] == "2027-01-22"
    assert "010-9999-8888" not in view.text
    # 빈 수정 요청은 422
    token2 = _create_share(owner, loan_id)["token"]
    empty = guest.post(f"/api/share/loan/{token2}/respond", json={"action": "request_change"})
    assert empty.status_code == 422 and empty.json()["error"] == "empty_request"


def test_share_cancel_owner_only_and_expiry(share_env):
    owner, other = _guest(), _guest()
    loan_id = _loan_with_repayment(owner)
    token = _create_share(owner, loan_id)["token"]

    # 다른 세션(로그인 안 한 남)은 소유자 취소 불가
    assert other.delete(f"/api/share/loan/{token}").status_code == 403
    # 소유자 목록에는 본인 링크만 보인다
    assert owner.get("/api/share/loan/links").json()["count"] == 1
    assert other.get("/api/share/loan/links").json()["count"] == 0

    cancelled = owner.delete(f"/api/share/loan/{token}")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert owner.delete(f"/api/share/loan/{token}").json()["duplicate"] is True

    anon = TestClient(app)
    assert anon.get(f"/api/share/loan/{token}").status_code == 410
    assert (
        anon.post(f"/api/share/loan/{token}/respond", json={"action": "confirm"}).json()["error"]
        == "share_cancelled"
    )

    # 만료: 저장된 만료 시각을 과거로 바꾸면 410 share_expired
    token2 = _create_share(owner, loan_id)["token"]
    reg = app.state.share_registry
    stored = reg.get(token2)
    stored["expires_at"] = (now_kst() - timedelta(hours=1)).isoformat()
    reg.save(stored)
    expired = anon.get(f"/api/share/loan/{token2}")
    assert expired.status_code == 410 and expired.json()["error"] == "share_expired"
    resp = anon.post(f"/api/share/loan/{token2}/respond", json={"action": "confirm"})
    assert resp.status_code == 410 and resp.json()["error"] == "share_expired"


def test_share_is_stale_after_loan_changes(share_env):
    owner = _guest()
    loan_id = _loan_with_repayment(owner)
    token = _create_share(owner, loan_id)["token"]
    # 조건이 바뀌면(새 상환 기록 → repayment_version 증가) 기존 링크는 409 stale
    rep = owner.post(
        f"/api/loans/{loan_id}/repayments",
        json={"amount": 50_000, "on": "2026-12-21", "evidence_ref": "receipt-2"},
    )
    assert rep.status_code == 200, rep.text
    guest = TestClient(app)
    r = guest.post(f"/api/share/loan/{token}/respond", json={"action": "confirm"})
    assert r.status_code == 409 and r.json()["error"] == "stale"


def test_share_service_expiry_without_mutation(share_env):
    owner = _guest()
    loan_id = _loan_with_repayment(owner)
    token = _create_share(owner, loan_id, expires_in_hours=1)["token"]
    reg = app.state.share_registry
    with pytest.raises(share_service.ShareError) as e:
        share_service.get_public_share(reg, token, now=now_kst() + timedelta(hours=2))
    assert e.value.status == 410 and e.value.code == "share_expired"
