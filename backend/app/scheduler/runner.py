"""스케줄러 실행기 (Wave 2 / 03).

단일 실행 보장:
- 프로세스 안: threading.Lock(비차단) — 이미 도는 tick이 있으면 건너뛴다
- 프로세스 사이(Postgres): `pg_try_advisory_lock(hashtextextended(lock_key, 0))` —
  여러 Render 인스턴스·Cron Job이 동시에 호출해도 한 번만 실행된다
- Render Cron Job 또는 외부 워커는 `POST /api/internal/tick`을 호출한다
  (헤더 `X-Internal-Tick-Token` 또는 `INTERNAL_TICK_TOKEN`, 서버 토큰 미설정 시 로컬/테스트 허용)
- `SCHEDULER_ENABLED=true`이면 웹 프로세스 안에서 asyncio 백그라운드 루프가 같은 실행기를
  주기적으로 부른다
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from typing import Any

from app.scheduler.housekeeping import run_housekeeping

log = logging.getLogger(__name__)


def token_allowed(provided: str | None, expected: str) -> bool:
    """INTERNAL_TICK_TOKEN 검증. 서버에 토큰이 없으면 로컬·테스트로 보고 허용한다."""
    if not expected:
        return True
    if not provided:
        return False
    return hmac.compare_digest(str(provided), str(expected))


class TickRunner:
    """단일 실행 보장 실행기. `run_once`가 실제 tick을 돌리고 요약을 돌려준다."""

    def __init__(self, registry: Any, *, lock_key: str = "kch-scheduler-tick") -> None:
        self.registry = registry
        self.billing = None
        self.lock_key = lock_key
        self._lock = threading.Lock()
        self.last_report: dict[str, Any] | None = None
        self.consecutive_failures = 0
        self.last_failure_at: float | None = None

    @contextmanager
    def _advisory_lock(self) -> Iterator[bool]:
        pool = getattr(self.registry, "pool", None)
        if pool is None:  # 메모리 세션 레지스트리 → 프로세스 lock만
            yield True
            return
        with pool.connection() as conn:
            row = conn.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (self.lock_key,)
            ).fetchone()
            got = bool(row and row[0])
            try:
                yield got
            finally:
                if got:
                    conn.execute(
                        "SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (self.lock_key,)
                    )

    def run_once(
        self,
        *,
        as_of: Any = None,
        replay_id: str | None = None,
        session_ids: list[str] | None = None,
    ) -> dict:
        from app.scheduler import tick

        if not self._lock.acquire(blocking=False):
            return {"executed": False, "reason": "busy"}
        try:
            with self._advisory_lock() as got:
                if not got:
                    return {"executed": False, "reason": "locked_elsewhere"}
                report = tick.run_tick(
                    self.registry,
                    as_of=as_of,
                    replay_id=replay_id,
                    session_ids=session_ids,
                    billing=self.billing,
                )
            out = {"executed": True, **report}
            details = report.get("details", [])
            out["failed_sessions"] = sum("error" in row for row in details)
            out["deferred_sessions"] = sum(bool(row.get("retry_deferred")) for row in details)
            out["state_write_failures"] = sum(
                row.get("execution_state_saved") is False for row in details
            )
            self.last_report = out
            self.consecutive_failures = 0
            self.last_failure_at = None
            return out
        except Exception:
            self.consecutive_failures += 1
            self.last_failure_at = time.time()
            raise
        finally:
            self._lock.release()


async def scheduler_loop(
    runner: TickRunner,
    interval_s: float,
    *,
    max_runs: int | None = None,
    housekeeping: Callable[[], Any] | None = None,
    housekeeping_every_s: float = 3600,
):
    """SCHEDULER_ENABLED일 때 도는 asyncio 루프. 테스트는 max_runs로 한 바퀴만 돌린다.

    ``housekeeping``(보관 기간 정리)은 tick보다 드물게, 시작할 때와 한 시간마다 돈다.
    """
    runs = 0
    next_clean = 0.0
    while max_runs is None or runs < max_runs:
        try:
            await asyncio.to_thread(runner.run_once)
        except asyncio.CancelledError:
            raise
        except Exception:  # 한 번의 실패가 루프를 멈추지 않게
            log.exception("스케줄러 tick 실패")
        if housekeeping is not None and time.monotonic() >= next_clean:
            next_clean = time.monotonic() + housekeeping_every_s
            try:
                await asyncio.to_thread(housekeeping)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("보관 기간 정리 실패")
        runs += 1
        if max_runs is not None and runs >= max_runs:
            break
        await asyncio.sleep(max(1.0, float(interval_s)))


def install(app, settings: Any = None) -> TickRunner:
    """앱 시작 시 실행기를 만들고, SCHEDULER_ENABLED면 백그라운드 루프를 등록한다."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    runner = TickRunner(
        app.state.sessions,
        lock_key=getattr(settings, "scheduler_pg_lock_key", "kch-scheduler-tick"),
    )
    runner.billing = getattr(app.state, "billing_registry", None)
    app.state.tick_runner = runner
    app.state.internal_tick_token = getattr(settings, "internal_tick_token", "")
    if not getattr(settings, "scheduler_enabled", False):
        return runner

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _span():
        task = asyncio.create_task(
            scheduler_loop(
                runner,
                getattr(settings, "scheduler_interval_s", 300),
                housekeeping=partial(run_housekeeping, app.state),
            )
        )
        app.state.scheduler_task = task
        try:
            yield
        finally:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    # FastAPI의 add_event_handler는 새 버전에 없다. 기존 lifespan을 감싸서 함께 켜고 끈다.
    inner = app.router.lifespan_context

    @asynccontextmanager
    async def _lifespan(app_):
        async with _span(), inner(app_) as state:
            yield state

    app.router.lifespan_context = _lifespan
    return runner
