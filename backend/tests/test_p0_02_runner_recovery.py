"""스케줄러 실패 감지 및 복구 상태 회귀 검증."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.scheduler import tick
from app.scheduler.runner import TickRunner


def test_runner_records_failures_and_resets_after_success(monkeypatch):
    runner = TickRunner(SimpleNamespace(pool=None))
    run_tick = Mock(side_effect=[RuntimeError("first"), RuntimeError("second"), {}])
    monkeypatch.setattr(tick, "run_tick", run_tick)

    for count in (1, 2):
        with pytest.raises(RuntimeError):
            runner.run_once()
        assert runner.consecutive_failures == count
        assert runner.last_failure_at is not None

    assert runner.run_once()["executed"] is True
    assert runner.consecutive_failures == 0
    assert runner.last_failure_at is None


def test_busy_runner_does_not_count_as_failure():
    runner = TickRunner(SimpleNamespace(pool=None))
    with runner._lock:
        assert runner.run_once() == {"executed": False, "reason": "busy"}
    assert runner.consecutive_failures == 0
    assert runner.last_failure_at is None


def test_partial_session_failures_are_counted_separately(monkeypatch):
    runner = TickRunner(SimpleNamespace(pool=None))
    details = [
        {"error": "RuntimeError", "execution_state_saved": False},
        {"retry_deferred": True},
        {"execution_state_saved": True},
    ]
    monkeypatch.setattr(tick, "run_tick", Mock(side_effect=[{"details": details}, {}]))
    report = runner.run_once()
    assert report["failed_sessions"] == 1
    assert report["deferred_sessions"] == 1
    assert report["state_write_failures"] == 1
    assert runner.consecutive_failures == 0
    runner.run_once()
    assert runner.last_report["failed_sessions"] == 0
    assert runner.last_report["deferred_sessions"] == 0
    assert runner.last_report["state_write_failures"] == 0
