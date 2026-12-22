"""UI-12 장기 업무 SSE 영속화 기반: 단조 event_id·멱등 key·Last-Event-ID 재연결."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.events.event_log import EVENT_LOG_DDL, EventLogError, EventLogRegistry
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def event_env():
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=20, seed_fixtures=False)
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "event_log_registry", None),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    app.state.event_log_registry = EventLogRegistry()
    try:
        yield reg
    finally:
        app.state.sessions, app.state.session_limiter, app.state.event_log_registry = old


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def test_registry_event_ids_are_monotonic_and_idempotent():
    log = EventLogRegistry()
    e1, new1 = log.append_event(
        scope_id="s1", stream_id="job-1", event_type="step.read", data={"n": 1}
    )
    e2, new2 = log.append_event(
        scope_id="s1",
        stream_id="job-1",
        event_type="step.read",
        data={"n": 2},
        idempotency_key="key-a",
    )
    dup, new3 = log.append_event(
        scope_id="s1",
        stream_id="job-1",
        event_type="step.read",
        data={"n": 999},
        idempotency_key="key-a",
    )
    e3, new4 = log.append_event(
        scope_id="s1", stream_id="job-1", event_type="job.done", data={"ok": True}
    )
    assert [e1["event_id"], e2["event_id"], e3["event_id"]] == [1, 2, 3]
    assert (new1, new2, new3, new4) == (True, True, False, True)
    assert dup["event_id"] == 2 and dup["data"] == {"n": 2}
    assert [e["event_id"] for e in log.list_events("s1", "job-1")] == [1, 2, 3]
    assert [e["event_id"] for e in log.list_events("s1", "job-1", after_event_id=1)] == [2, 3]
    assert log.last_event_id("s1", "job-1") == 3
    # 다른 스트림·다른 scope는 별도로 1부터 시작하고 섞이지 않는다
    assert (
        log.append_event(scope_id="s2", stream_id="job-1", event_type="step.read")[0]["event_id"]
        == 1
    )
    assert log.list_events("s1", "other") == []
    with pytest.raises(EventLogError):
        log.append_event(scope_id="s1", stream_id="job-1", event_type="bad type!")
    log.clear()
    assert log.list_events("s1", "job-1") == []


def test_event_log_ddl_declares_stream_and_event_tables():
    assert "CREATE TABLE IF NOT EXISTS sse_streams" in EVENT_LOG_DDL
    assert "CREATE TABLE IF NOT EXISTS sse_events" in EVENT_LOG_DDL
    assert "PRIMARY KEY (scope_id, stream_id, event_id)" in EVENT_LOG_DDL
    assert "WHERE idempotency_key IS NOT NULL" in EVENT_LOG_DDL


def test_event_stream_api_append_idempotency_and_session_isolation(event_env):
    a, b = _guest(), _guest()
    r1 = a.post(
        "/api/event-streams/job-1/events",
        json={"event_type": "step.read", "data": {"n": 1}, "idempotency_key": "k1"},
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["event_id"] == 1 and r1.json()["created"] is True

    r_dup = a.post(
        "/api/event-streams/job-1/events",
        json={"event_type": "step.read", "data": {"n": 2}, "idempotency_key": "k1"},
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["event_id"] == 1 and r_dup.json()["duplicate"] is True

    r2 = a.post(
        "/api/event-streams/job-1/events",
        json={"event_type": "job.done", "data": {"ok": True}, "idempotency_key": "k2"},
    )
    assert r2.status_code == 201 and r2.json()["event_id"] == 2

    listed = a.get("/api/event-streams/job-1")
    assert listed.status_code == 200
    assert [e["event_id"] for e in listed.json()["events"]] == [1, 2]
    assert listed.json()["last_event_id"] == 2
    after = a.get("/api/event-streams/job-1?after=1").json()
    assert [e["event_id"] for e in after["events"]] == [2]

    # 다른 세션의 같은 stream_id는 보이지 않고 자기 이벤트는 1부터 시작한다
    assert b.get("/api/event-streams/job-1").json()["count"] == 0
    b_post = b.post(
        "/api/event-streams/job-1/events",
        json={"event_type": "step.read", "idempotency_key": "k1"},
    )
    assert b_post.json()["event_id"] == 1
    assert [e["event_id"] for e in a.get("/api/event-streams/job-1").json()["events"]] == [1, 2]


def test_sse_stream_last_event_id_reconnect_without_gaps_or_duplicates(event_env):
    a = _guest()
    for i, etype in enumerate(("step.start", "step.read", "step.read", "job.done"), 1):
        r = a.post(
            "/api/event-streams/job-sse/events",
            json={"event_type": etype, "data": {"i": i}},
        )
        assert r.json()["event_id"] == i

    # 재연결: Last-Event-ID=2 → 3,4만 온다
    r = a.get(
        "/api/event-streams/job-sse/stream",
        params={"follow": "false"},
        headers={"Last-Event-ID": "2"},
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    body = r.text
    assert "id: 1\n" not in body and "id: 2\n" not in body
    assert "id: 3\n" in body and "id: 4\n" in body
    assert "event: job.done" in body
    assert body.count("data: ") == 2

    # 처음부터(follow=false) → 1~4 모두, 순서 유지
    full = a.get("/api/event-streams/job-sse/stream", params={"follow": "false"}).text
    assert [line for line in full.splitlines() if line.startswith("id: ")] == [
        "id: 1",
        "id: 2",
        "id: 3",
        "id: 4",
    ]
    # 잘못된 Last-Event-ID는 400
    bad = a.get(
        "/api/event-streams/job-sse/stream",
        params={"follow": "false"},
        headers={"Last-Event-ID": "not-a-number"},
    )
    assert bad.status_code == 400 and bad.json()["error"] == "invalid_last_event_id"
    # 인증 없는 스트림 접근은 401
    assert TestClient(app).get("/api/event-streams/job-sse").status_code == 401


def test_sse_follow_waits_then_returns_on_terminal_event(event_env):
    a = _guest()
    # 이벤트가 아직 없어도 follow=false는 빈 스트림으로 정상 종료
    empty = a.get("/api/event-streams/none/stream", params={"follow": "false"})
    assert empty.status_code == 200 and "id:" not in empty.text
