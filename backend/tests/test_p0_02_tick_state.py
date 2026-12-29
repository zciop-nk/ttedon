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
