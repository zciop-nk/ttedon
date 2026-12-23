"""SCHEDULER_ENABLED=true로 앱을 켜고 끌 수 있는지 확인한다.

이 설정을 켠 상태의 시작을 확인하는 테스트가 없어, 배포 서버가 시작하지 못한 적이 있다(2026-12-23).
"""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.scheduler import runner as runner_mod


def _app(calls: list[str]) -> FastAPI:
    @asynccontextmanager
    async def original(_app):
        calls.append("start")
        yield {"kept": True}
        calls.append("stop")

    app = FastAPI(lifespan=original)
    app.state.sessions = object()
    return app


def test_enabled_scheduler_runs_and_stops_with_app(monkeypatch):
    ran = threading.Event()
    monkeypatch.setattr(runner_mod.TickRunner, "run_once", lambda self: ran.set())
    calls: list[str] = []
    app = _app(calls)
    runner_mod.install(app, SimpleNamespace(scheduler_enabled=True, scheduler_interval_s=300))
    with TestClient(app):
        assert ran.wait(5)
        assert calls == ["start"]  # 앱이 원래 하던 시작 작업도 그대로 돈다
        assert not app.state.scheduler_task.done()
    assert app.state.scheduler_task.done()
    assert calls == ["start", "stop"]


def test_disabled_scheduler_adds_no_task():
    app = _app([])
    runner_mod.install(app, SimpleNamespace(scheduler_enabled=False))
    with TestClient(app):
        assert not hasattr(app.state, "scheduler_task")
