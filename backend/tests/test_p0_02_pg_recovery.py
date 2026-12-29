"""PostgreSQL 세션 레지스트리 재생성과 다중 실행기 검증."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.scheduler import tick
from app.scheduler.runner import TickRunner
from app.session import PgSessionRegistry


def registry(pool):
    return PgSessionRegistry(pool, Path(__file__).parent / "fixtures", ttl_s=3600, max_sessions=10)


def test_pg_backoff_survives_registry_restart_and_drop(pg_pool, monkeypatch):
    original = registry(pg_pool)
    sid, store = original.create()
    start = datetime(2026, 12, 29, tzinfo=UTC)
    work = Mock(side_effect=[RuntimeError("private"), RuntimeError("private"), {}])
    monkeypatch.setattr(tick, "tick_store", work)

    def advance(seconds):
        current = start + timedelta(seconds=seconds)
        restarted = registry(pg_pool)
        assert restarted.get(sid) is not store
        report = tick.run_tick(restarted, as_of=current, now=lambda: current)
        return report["details"][0]

    tick.run_tick(original, as_of=start, now=lambda: start)
    failed = store.get_doc("scheduler_state", "execution")
    assert failed[1]["consecutive_failures"] == 1
    assert advance(59)["retry_deferred"]
    assert store.get_doc("scheduler_state", "execution") == failed
    assert advance(60)["error"] == "RuntimeError"
    assert advance(179)["retry_deferred"]
    assert advance(180)["execution_state_saved"]
    assert work.call_count == 3
    recovered = store.get_doc("scheduler_state", "execution")[1]
    assert recovered["retry_after"] is None
    assert recovered["consecutive_failures"] == 0
    assert registry(pg_pool).drop(sid)
    assert registry(pg_pool).list_stores() == []
    with pg_pool.connection() as conn:
        assert conn.execute("SELECT 1 FROM docs WHERE session_id = %s", (sid,)).fetchone() is None


def test_pg_second_runner_waits_for_lock_and_recovers_after_exception(pg_pool, monkeypatch):
    first = TickRunner(registry(pg_pool))
    second = TickRunner(registry(pg_pool))

    def fail(*args, **kwargs):
        assert second.run_once() == {"executed": False, "reason": "locked_elsewhere"}
        raise RuntimeError("interrupted")

    monkeypatch.setattr(tick, "run_tick", fail)
    with pytest.raises(RuntimeError, match="interrupted"):
        first.run_once()
    monkeypatch.setattr(tick, "run_tick", Mock(return_value={}))
    assert second.run_once()["executed"]
    assert second.consecutive_failures == 0
