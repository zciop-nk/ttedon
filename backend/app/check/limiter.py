"""비회원 안심 점검(/api/check/analyze) 남용 방지 — 결정형 슬라이딩 윈도 레이트리밋.

- 같은 세션/IP가 1분·1시간 창에서 정해진 횟수를 넘기면 429 ``rate_limited``로 거절한다.
- 모델·DB 없이 메모리에서 결정적으로 판정한다(시계는 주입 가능 — 테스트에서 시간을 흘려 검증).
- 앱 프로세스(state.check_analyze_limiter)마다 하나를 두고, 다중 워커 환경에서는 워커별로 센다.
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


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_s: int = 0
    window: str = ""  # "minute" | "hour" | ""


class CheckAnalyzeRateLimiter:
    """키(세션·IP)별 분당·시간당 슬라이딩 창. 모든 창을 통과해야 1회로 센다."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def clear(self) -> None:
        with self.lock:
            self._hits.clear()

    def allow(
        self,
        keys: Iterable[str],
        *,
        per_min: int,
        per_hour: int,
    ) -> RateLimitDecision:
        now = self.clock()
        targets = list(dict.fromkeys(k for k in keys if k))
        if not targets:
            return RateLimitDecision(True)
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


__all__ = ["CheckAnalyzeRateLimiter", "RateLimitDecision"]
