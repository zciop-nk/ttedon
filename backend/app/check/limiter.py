"""비회원 안심 점검(/api/check/analyze) 남용 방지 — 결정형 슬라이딩 윈도 레이트리밋.

- 같은 세션/IP가 1분·1시간 창에서 정해진 횟수를 넘기면 429 ``rate_limited``로 거절한다.
- 모델 없이 결정적으로 판정한다(시계는 주입 가능 — 테스트에서 시간을 흘려 검증).
- ``pool``이 있으면 PostgreSQL 공유 테이블(``check_analyze_hits``)로 판정한다 — 다중 워커·재시작
  뒤에도 같은 세션·IP의 한도가 워커를 넘어 일관된다. 없으면 프로세스 메모리에서 센다(기본·테스트).
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass

WINDOW_MIN_S = 60.0
WINDOW_HOUR_S = 3600.0

LIMITER_SCHEMA = """
CREATE TABLE IF NOT EXISTS check_analyze_hits (
    key text NOT NULL,
    ts double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS check_analyze_hits_key_ts ON check_analyze_hits (key, ts);
"""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_s: int = 0
    window: str = ""  # "minute" | "hour" | ""


class CheckAnalyzeRateLimiter:
    """키(세션·IP)별 분당·시간당 슬라이딩 창. 모든 창을 통과해야 1회로 센다."""

    def __init__(
        self,
        clock: Callable[[], float] | None = None,
        *,
        pool: object | None = None,
    ) -> None:
        self.pool = pool
        # 메모리는 monotonic, PostgreSQL은 벽시계(epoch)를 쓴다 — 워커 사이·재시작 뒤에도 같은 시각.
        if clock is None:
            clock = time.time if pool is not None else time.monotonic
        self.clock = clock
        self.lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}
        if pool is not None:
            with pool.connection() as conn:
                conn.execute(LIMITER_SCHEMA)

    def clear(self) -> None:
        if self.pool is None:
            with self.lock:
                self._hits.clear()
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM check_analyze_hits")

    def allow(
        self,
        keys: Iterable[str],
        *,
        per_min: int,
        per_hour: int,
    ) -> RateLimitDecision:
        targets = list(dict.fromkeys(k for k in keys if k))
        if not targets:
            return RateLimitDecision(True)
        if self.pool is not None:
            return self._allow_pg(targets, per_min=per_min, per_hour=per_hour)
        return self._allow_memory(targets, per_min=per_min, per_hour=per_hour)

    def _allow_memory(
        self, targets: list[str], *, per_min: int, per_hour: int
    ) -> RateLimitDecision:
        now = self.clock()
        with self.lock:
            # 오래된 키 정리 (메모리 상한)
            for stale, q in list(self._hits.items()):
                if not q or now - q[-1] >= WINDOW_HOUR_S:
                    del self._hits[stale]
            # 하나라도 한도를 넘으면 아무 키에도 기록하지 않고 거절한다
            for window_s, limit, name in (
                (WINDOW_MIN_S, per_min, "minute"),
                (WINDOW_HOUR_S, per_hour, "hour"),
            ):
                for key in targets:
                    q = self._hits.get(key)
                    if not q:
                        continue
                    recent = [ts for ts in q if now - ts < window_s]
                    if len(recent) >= limit:
                        oldest = recent[0]
                        retry = max(1, math.ceil(window_s - (now - oldest)))
                        return RateLimitDecision(False, int(retry), name)
            for key in targets:
                q = self._hits.setdefault(key, deque())
                while q and now - q[0] >= WINDOW_HOUR_S:
                    q.popleft()
                q.append(now)
            return RateLimitDecision(True)

    def _allow_pg(self, targets: list[str], *, per_min: int, per_hour: int) -> RateLimitDecision:
        now = self.clock()
        with self.lock, self.pool.connection() as conn:
            # 같은 순간 여러 워커가 판정·기록하지 않도록 트랜잭션 동안 직렬화한다
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('check-analyze-rate', 0))")
            conn.execute("DELETE FROM check_analyze_hits WHERE ts <= %s", (now - WINDOW_HOUR_S,))
            # 하나라도 한도를 넘으면 아무 키에도 기록하지 않고 거절한다
            for window_s, limit, name in (
                (WINDOW_MIN_S, per_min, "minute"),
                (WINDOW_HOUR_S, per_hour, "hour"),
            ):
                for key in targets:
                    row = conn.execute(
                        "SELECT count(*), min(ts) FROM check_analyze_hits"
                        " WHERE key = %s AND ts > %s",
                        (key, now - window_s),
                    ).fetchone()
                    count = int(row[0]) if row else 0
                    if count >= limit:
                        oldest = row[1] if row else None
                        retry = (
                            max(1, math.ceil(window_s - (now - float(oldest))))
                            if oldest is not None
                            else 1
                        )
                        return RateLimitDecision(False, int(retry), name)
            for key in targets:
                conn.execute("INSERT INTO check_analyze_hits (key, ts) VALUES (%s, %s)", (key, now))
            return RateLimitDecision(True)


__all__ = ["LIMITER_SCHEMA", "CheckAnalyzeRateLimiter", "RateLimitDecision"]
