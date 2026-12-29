"""사용자별 스케줄러 실행 상태 회귀 검증."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from app.approval.store import InMemoryStore
from app.scheduler import tick


def test_tick_failure_isolated_and_recovery_recorded(monkeypatch):
    first, second = InMemoryStore(), InMemoryStore()
    registry = SimpleNamespace(list_stores=lambda: [("first", first), ("second", second)])
    at = datetime(2026, 12, 29, tzinfo=UTC)
    run = Mock(side_effect=[RuntimeError("private"), {}, {}, {}])
    monkeypatch.setattr(tick, "tick_store", run)

    report = tick.run_tick(registry, as_of=at)
    assert report["sessions"] == 2
    failed = first.get_doc("scheduler_state", "execution")[1]
    assert failed["consecutive_failures"] == 1
    assert failed["error_type"] == "RuntimeError"
    assert "private" not in str(failed)
    assert second.get_doc("scheduler_state", "execution")[1]["status"] == "succeeded"

    tick.run_tick(registry, as_of=at, session_ids=["first", "second"])
    recovered = first.get_doc("scheduler_state", "execution")[1]
    assert recovered["consecutive_failures"] == 0
    assert recovered["status"] == "succeeded"
    assert recovered["error_type"] is None


def test_replay_does_not_overwrite_execution_state(monkeypatch):
    store = InMemoryStore()
    registry = SimpleNamespace(list_stores=lambda: [("first", store)])
    at = datetime(2026, 12, 29, tzinfo=UTC)
    store.put_doc("scheduler_state", "execution", {"status": "failed"})
    before = store.get_doc("scheduler_state", "execution")
    monkeypatch.setattr(tick, "tick_store", Mock(return_value={}))

    tick.run_tick(registry, as_of=at, replay_id="test-replay")
    assert store.get_doc("scheduler_state", "execution") == before


def test_automatic_retry_waits_until_persisted_deadline(monkeypatch):
    store = InMemoryStore()
    registry = SimpleNamespace(list_stores=lambda: [("first", store)])
    at = datetime(2026, 12, 29, tzinfo=UTC)
    run = Mock(side_effect=[RuntimeError("failure"), {}])
    monkeypatch.setattr(tick, "tick_store", run)

    tick.run_tick(registry, as_of=at, now=lambda: at)
    state = store.get_doc("scheduler_state", "execution")[1]
    assert datetime.fromisoformat(state["retry_after"]) == at + timedelta(minutes=1)

    early = at + timedelta(seconds=59)
    report = tick.run_tick(registry, as_of=early, now=lambda: early)
    assert report["details"][0]["retry_deferred"] is True
    assert run.call_count == 1

    due = at + timedelta(minutes=1)
    tick.run_tick(registry, as_of=due, now=lambda: due)
    assert run.call_count == 2
    assert store.get_doc("scheduler_state", "execution")[1]["retry_after"] is None


def test_corrupt_retry_state_recovers_without_logging_private_data(monkeypatch, caplog):
    store = InMemoryStore()
    registry = SimpleNamespace(list_stores=lambda: [("SECRET", store)])
    at = datetime(2026, 12, 29, tzinfo=UTC)
    run = Mock(side_effect=[RuntimeError("PRIVATE"), {}, {}])
    monkeypatch.setattr(tick, "tick_store", run)
    for raw in ("invalid", "2026-12-30T00:00:00", 123):
        state = {"retry_after": raw, "consecutive_failures": "invalid"}
        store.put_doc("scheduler_state", "execution", state)
        tick.run_tick(registry, as_of=at, now=lambda: at)
        saved = store.get_doc("scheduler_state", "execution")[1]
        assert saved["consecutive_failures"] == (1 if raw == "invalid" else 0)
    assert run.call_count == 3
    assert "SECRET" not in caplog.text
    assert "PRIVATE" not in caplog.text


def test_simulated_72_hours_retry_cap_and_session_isolation(monkeypatch):
    first, second = InMemoryStore(), InMemoryStore()
    registry = SimpleNamespace(list_stores=lambda: [("first", first), ("second", second)])
    start = datetime(2026, 12, 29, tzinfo=UTC)
    attempts = []
    healthy = []

    def simulate(store, *, as_of, **kwargs):
        if store is first:
            attempts.append(as_of)
            if as_of < start + timedelta(hours=71):
                raise RuntimeError("offline")
        else:
            healthy.append(as_of)
        return {}

    monkeypatch.setattr(tick, "tick_store", simulate)
    for minute in range(72 * 60 + 1):
        at = start + timedelta(minutes=minute)
        tick.run_tick(registry, as_of=at, now=lambda at=at: at)
    assert len(healthy) == 4321
    assert attempts[:8] == [start + timedelta(minutes=m) for m in (0, 1, 3, 7, 15, 31, 63, 123)]
    assert attempts[8:77] == [start + timedelta(minutes=123 + 60 * i) for i in range(1, 70)]
    assert attempts[-2:] == [at - timedelta(minutes=1), at]
    assert first.get_doc("scheduler_state", "execution")[1]["consecutive_failures"] == 0
