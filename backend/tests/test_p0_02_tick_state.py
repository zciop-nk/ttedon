"""사용자별 스케줄러 실행 상태 회귀 검증."""

from datetime import UTC, datetime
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

    tick.run_tick(registry, as_of=at)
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
