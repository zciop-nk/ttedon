"""v2 백엔드 1차 통합 PG 실검증 — TEST_DATABASE_URL이 있을 때만 실행된다(없으면 skip).

- Track C 신규 `EVENT_LOG_DDL`(sse_streams/sse_events) · `LoanShareRegistry` PG DDL
- `c242e98` PG fixture(notices.pass_id/case_id 등)는 test_s03_s08b_card_update.py에서 실행
- 통합 배선: 상환 balance.done이 PG EventLogRegistry에 남고, 앱 상태를 새 인스턴스로 바꿔도
  (서버 재시작 모사) `/api/loan-cases/{case_id}/stream`이 이어 읽는다
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.approval.store import new_id
from app.events.event_log import EventLogRegistry
from app.loans import service as loan_service
from app.main import app
from app.session import PgSessionRegistry, SessionCreateLimiter
from app.share.store import LoanShareRegistry

FIX = Path(__file__).parent / "fixtures"

LOAN = {
    "counterparty_ref": "친구 B",
    "principal": 1_000_000,
    "due_on": "2027-01-25",
    "interest_kind": "none_explicit",
    "interest_basis": "메신저 무이자 약속",
    "funded": True,
}


def _tables(pool) -> set[str]:
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        ).fetchall()
    return {r[0] for r in rows}


def test_event_log_ddl_creates_tables_and_persists_across_instances(pg_pool):
    log = EventLogRegistry(pg_pool)
    assert {"sse_streams", "sse_events"} <= _tables(pg_pool)
    scope, stream = new_id("scope"), new_id("job")
    try:
        e1, new1 = log.append_event(
            scope_id=scope, stream_id=stream, event_type="step.read", data={"n": 1}
        )
        e2, new2 = log.append_event(
            scope_id=scope,
            stream_id=stream,
            event_type="job.done",
            data={"ok": True},
            idempotency_key="k-done",
        )
        dup, new3 = log.append_event(
            scope_id=scope,
            stream_id=stream,
            event_type="job.done",
            data={"ok": False},
            idempotency_key="k-done",
        )
        assert [e1["event_id"], e2["event_id"]] == [1, 2]
        assert (new1, new2, new3) == (True, True, False)
        assert dup["event_id"] == 2 and dup["data"] == {"ok": True}

        # 새 인스턴스(서버 재시작 모사)에서도 같은 이벤트·순번을 읽는다
        restarted = EventLogRegistry(pg_pool)
        assert [e["event_id"] for e in restarted.list_events(scope, stream)] == [1, 2]
        assert [e["event_id"] for e in restarted.list_events(scope, stream, after_event_id=1)] == [
            2
        ]
        assert restarted.last_event_id(scope, stream) == 2
    finally:
        with pg_pool.connection() as conn:
            conn.execute("DELETE FROM sse_events WHERE scope_id = %s", (scope,))
            conn.execute("DELETE FROM sse_streams WHERE scope_id = %s", (scope,))


def test_loan_share_registry_persists_across_instances(pg_pool):
    reg = LoanShareRegistry(pg_pool)
    assert "loan_share_links" in _tables(pg_pool)
    token = new_id("tok")
    share = {"token": token, "loan_id": "loan-x", "status": "active", "views": 0}
    try:
        reg.save(share)
        reg2 = LoanShareRegistry(pg_pool)
        assert reg2.get(token)["status"] == "active"
        updated = reg2.update(token, lambda cur: {**cur, "views": cur["views"] + 1})
        assert updated["views"] == 1 and reg.get(token)["views"] == 1
        assert token in {s["token"] for s in reg.list_all()}
    finally:
        with pg_pool.connection() as conn:
            conn.execute("DELETE FROM loan_share_links WHERE token = %s", (token,))


def test_http_flow_balance_done_and_share_events_persist_in_postgres(pg_pool):
    """앱 필수 저장소를 모두 PG로 바꾼 뒤(세션·공유·이벤트 로그) 상환·공유 흐름을 실행한다."""
    st = app.state
    old = (
        st.sessions,
        st.session_limiter,
        st.step_delay,
        st.allow_incomplete,
        getattr(st, "share_registry", None),
        getattr(st, "event_log_registry", None),
    )
    st.sessions = PgSessionRegistry(pg_pool, FIX, ttl_s=3600, max_sessions=20, seed_fixtures=False)
    st.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    st.step_delay, st.allow_incomplete = 0, True
    st.share_registry = LoanShareRegistry(pg_pool)
    st.event_log_registry = EventLogRegistry(pg_pool)
    owner = TestClient(app)
    assert owner.post("/api/session").status_code == 201
    sid = st.sessions.session_id_for_cookie(owner.cookies.get("kch_session"))
    token = None
    try:
        loan_id = owner.post("/api/loans", json=LOAN).json()["loan"]["loan_id"]
        rep = owner.post(
            f"/api/loans/{loan_id}/repayments",
            json={"amount": 400_000, "on": "2027-01-21", "evidence_ref": "receipt-pg"},
        )
        assert rep.status_code == 200, rep.text
        assert rep.json()["balance"] == 600_000
        case_id = rep.json()["case"]["case"]["case_id"]

        # PG sse_events에 실제로 저장됐다 (scope=데이터 세션 ID, stream=loan-case:{case_id})
        with pg_pool.connection() as conn:
            rows = conn.execute(
                "SELECT event_type, data FROM sse_events"
                " WHERE scope_id = %s AND stream_id = %s ORDER BY event_id",
                (sid, f"loan-case:{case_id}"),
            ).fetchall()
        assert [r[0] for r in rows] == ["balance.done"]
        assert rows[0][1]["step"] == "balance.done" and rows[0][1]["case_id"] == case_id

        # 서버 재시작 모사: 세션·공유·이벤트 로그 레지스트리를 모두 새 인스턴스로 교체
        st.sessions = PgSessionRegistry(
            pg_pool, FIX, ttl_s=3600, max_sessions=20, seed_fixtures=False
        )
        st.share_registry = LoanShareRegistry(pg_pool)
        st.event_log_registry = EventLogRegistry(pg_pool)

        with owner.stream("GET", f"/api/loan-cases/{case_id}/stream") as res:
            assert res.status_code == 200, res.read()
            lines = [ln for ln in res.iter_lines() if ln.startswith(("id: ", "event: ", "data: "))]
        assert lines[1] == "event: balance.done"
        assert "남은 금액 600,000원" in lines[2]

        # 공유 링크 생성 → 상대 응답 → 두 이벤트가 같은 PG 로그(loan:{loan_id})에 남는다
        created = owner.post("/api/share/loan", json={"loan_id": loan_id, "expires_in_hours": 4})
        assert created.status_code == 201, created.text
        token = created.json()["token"]
        guest = TestClient(app)
        assert guest.get(f"/api/share/loan/{token}").status_code == 200
        responded = guest.post(
            f"/api/share/loan/{token}/respond",
            json={"action": "confirm", "idempotency_key": "pg-resp-1"},
        )
        assert responded.status_code == 200, responded.text
        stream = owner.get(f"/api/event-streams/loan:{loan_id}").json()
        assert [e["event_type"] for e in stream["events"]] == [
            "share.loan.created",
            "share.loan.responded",
        ]
        assert [e["event_id"] for e in stream["events"]] == [1, 2]
    finally:
        (
            st.sessions,
            st.session_limiter,
            st.step_delay,
            st.allow_incomplete,
            st.share_registry,
            st.event_log_registry,
        ) = old
        with pg_pool.connection() as conn:
            if sid:
                conn.execute("DELETE FROM sse_events WHERE scope_id = %s", (sid,))
                conn.execute("DELETE FROM sse_streams WHERE scope_id = %s", (sid,))
                conn.execute("DELETE FROM sessions WHERE session_id = %s", (sid,))
            if token:
                conn.execute("DELETE FROM loan_share_links WHERE token = %s", (token,))
    # 대출 서비스가 쓰는 CASE 상수가 기대한 사건 종류인지 (통합 지점 확인용)
    assert loan_service.CASE == "loan_case"
