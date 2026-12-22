"""서비스 전체 AI 사용 한도 (상용 출시 차단 사유: 비용 한도).

세션별 한도(요청·토큰·음성 시간당)는 이미 있지만, 게스트 세션은 새로 만들 수 있어
세션 한도만으로는 하루 총비용을 묶지 못한다. 여기서 프로세스 전체의 하루(KST) 합계를 센다.

- LLM: 모델 호출 수와 토큰 수. LangChain 콜백으로 호출 **전에** 막는다(raise_error=True)
- 음성: STT·TTS 실제 호출 수
- 한도는 설정값(SERVICE_DAILY_*). 0이면 그 항목은 막지 않음. 키가 없으면(stub) 세지 않음
- 넘으면 ServiceBudgetExceeded → API는 429 service_budget_exceeded, 그래프는 실행 실패(HOLD)
- 단일 인스턴스 기준(Render 1대). 여러 대로 늘리면 Postgres 카운터로 옮겨야 한다
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

KST = timezone(timedelta(hours=9))

USER_USAGE_KIND = "usage_counter"  # 저장소 문서 kind (doc_id = YYYY-MM-DD)
USAGE_KINDS = ("llm_calls", "llm_tokens", "voice_calls", "ocr_calls", "embedding_calls")


def _day_key(day: Any = None, now: datetime | None = None) -> str:
    if day is None:
        return (now or datetime.now(KST)).astimezone(KST).date().isoformat()
    if isinstance(day, datetime):
        return day.astimezone(KST).date().isoformat()
    if hasattr(day, "isoformat"):
        return str(day.isoformat())[:10]
    return str(day)[:10]


class ServiceBudgetExceeded(RuntimeError):
    def __init__(self, kind: str, used: int, limit: int) -> None:
        super().__init__(f"service_budget_exceeded:{kind}")
        self.kind, self.used, self.limit = kind, used, limit


@dataclass
class _Day:
    day: str = ""
    counts: dict[str, int] = field(default_factory=dict)


class ServiceBudget:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._day = _Day()

    @staticmethod
    def _limits(settings: Any) -> dict[str, int]:
        return {
            "llm_calls": int(getattr(settings, "service_daily_llm_calls", 0) or 0),
            "llm_tokens": int(getattr(settings, "service_daily_llm_tokens", 0) or 0),
            "voice_calls": int(getattr(settings, "service_daily_voice_calls", 0) or 0),
            "ocr_calls": int(getattr(settings, "service_daily_ocr_calls", 0) or 0),
            "embedding_calls": int(getattr(settings, "service_daily_embedding_calls", 0) or 0),
        }

    def _roll(self, now: datetime | None) -> None:
        today = (now or datetime.now(KST)).astimezone(KST).date().isoformat()
        if self._day.day != today:
            self._day = _Day(day=today)

    def charge(self, kind: str, units: int = 1, *, settings: Any = None, now=None) -> None:
        """미리 막는 항목(호출 수). 한도를 넘기면 세지 않고 예외."""
        if settings is None:
            from app.config import get_settings

            settings = get_settings()
        limit = self._limits(settings).get(kind, 0)
        with self._lock:
            self._roll(now)
            used = self._day.counts.get(kind, 0)
            if limit and used + units > limit:
                raise ServiceBudgetExceeded(kind, used, limit)
            self._day.counts[kind] = used + units

    def check(self, kind: str, *, settings: Any = None, now=None) -> None:
        """이미 넘긴 항목(토큰처럼 사후 집계)이면 다음 호출을 막는다."""
        if settings is None:
            from app.config import get_settings

            settings = get_settings()
        limit = self._limits(settings).get(kind, 0)
        with self._lock:
            self._roll(now)
            used = self._day.counts.get(kind, 0)
            if limit and used >= limit:
                raise ServiceBudgetExceeded(kind, used, limit)

    def add(self, kind: str, units: int, *, now=None) -> None:
        with self._lock:
            self._roll(now)
            self._day.counts[kind] = self._day.counts.get(kind, 0) + max(0, int(units))

    def snapshot(self, *, settings: Any = None) -> dict:
        if settings is None:
            from app.config import get_settings

            settings = get_settings()
        with self._lock:
            self._roll(None)
            return {
                "day": self._day.day,
                "used": dict(self._day.counts),
                "limits": self._limits(settings),
            }

    def reset(self) -> None:
        with self._lock:
            self._day = _Day()


SERVICE_BUDGET = ServiceBudget()


def record_user_usage(
    store: Any,
    kind: str,
    units: int = 1,
    *,
    day: Any = None,
    limit: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """사용자별(세션 저장소별) 하루 호출 카운터를 영속 문서에 더한다.

    - 저장소가 없으면(비로그인 전역 호출 등) 아무것도 하지 않고 None
    - ``limit``이 주어지고 넘으면 세지 않고 ``ServiceBudgetExceeded``
    - 기존 OCR·음성·LLM과 달리 세션이 새로 만들어져도 같은 계정의 기준 세션 저장소에 남는다
    """
    if store is None:
        return None
    units = max(1, int(units))
    day_key = _day_key(day, now)
    moment = (now or datetime.now(KST)).astimezone(KST).isoformat()
    with store.lock:
        hit = store.get_doc(USER_USAGE_KIND, day_key)
        counts = dict(hit[1].get("counts") or {}) if hit else {}
        used = int(counts.get(kind, 0) or 0)
        if limit is not None and limit >= 0 and used + units > int(limit):
            raise ServiceBudgetExceeded(kind, used, int(limit))
        counts[kind] = used + units
        store.put_doc(
            USER_USAGE_KIND,
            day_key,
            {"day": day_key, "counts": counts, "updated_at": moment},
        )
    remaining = max(int(limit) - used - units, 0) if limit is not None and limit >= 0 else None
    return {
        "day": day_key,
        "kind": kind,
        "units": units,
        "used": used + units,
        "limit": int(limit) if limit is not None and limit >= 0 else None,
        "remaining": remaining,
    }


def user_usage(
    store: Any,
    *,
    day: Any = None,
    limits: dict[str, int] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """그 저장소(사용자)의 오늘 카운터와 한도·남은 양. 기록이 없으면 0으로 시작한다."""
    day_key = _day_key(day, now)
    hit = store.get_doc(USER_USAGE_KIND, day_key) if store is not None else None
    raw = dict(hit[1].get("counts") or {}) if hit else {}
    counts = {kind: int(raw.get(kind, 0) or 0) for kind in USAGE_KINDS}
    for kind, value in raw.items():
        counts.setdefault(kind, int(value or 0))
    lim = {k: int(v) for k, v in (limits or {}).items()}
    remaining = {
        kind: (max(lim[kind] - counts.get(kind, 0), 0) if kind in lim and lim[kind] > 0 else None)
        for kind in counts
    }
    return {
        "day": day_key,
        "counts": counts,
        "limits": lim,
        "remaining": remaining,
        "updated_at": hit[1].get("updated_at") if hit else None,
    }


def usage_hook(
    store: Any = None,
    kind: str = "ocr_calls",
    units: int = 1,
    *,
    settings: Any = None,
    day: Any = None,
    user_limit: int | None = None,
    now: datetime | None = None,
    charge_global: bool = True,
) -> dict[str, Any]:
    """유료 호출 비용 가드 공통 hook — 서비스 전체 한도(+선택 사용자 카운터)를 함께 기록한다.

    이미 provider 안에서 전역 한도를 차감한 호출은 ``charge_global=False``로 사용자 카운터만 남긴다.
    """
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    if charge_global:
        SERVICE_BUDGET.charge(kind, int(units), settings=settings, now=now)
    user = record_user_usage(store, kind, int(units), day=day, limit=user_limit, now=now)
    return {"kind": kind, "units": int(units), "global_charged": bool(charge_global), "user": user}


def _callback_base():
    from langchain_core.callbacks import BaseCallbackHandler

    return BaseCallbackHandler


class _ServiceBudgetCallback(_callback_base()):  # type: ignore[misc]
    """모델 호출 직전 호출 수·토큰 한도를 확인하고, 끝나면 실제 사용 토큰을 더한다."""

    raise_error = True  # 콜백 예외를 삼키지 않게 → 호출 자체가 일어나지 않는다

    def on_chat_model_start(self, serialized, messages, **kwargs):
        SERVICE_BUDGET.check("llm_tokens")
        SERVICE_BUDGET.charge("llm_calls")

    def on_llm_start(self, serialized, prompts, **kwargs):
        SERVICE_BUDGET.check("llm_tokens")
        SERVICE_BUDGET.charge("llm_calls")

    def on_llm_end(self, response, **kwargs):
        usage = (getattr(response, "llm_output", None) or {}).get("token_usage") or {}
        total = usage.get("total_tokens")
        if total is None:
            total = 0
            for gens in getattr(response, "generations", []) or []:
                for g in gens:
                    meta = getattr(getattr(g, "message", None), "usage_metadata", None) or {}
                    total += int(meta.get("total_tokens", 0) or 0)
        SERVICE_BUDGET.add("llm_tokens", int(total or 0))


def service_callbacks() -> list:
    """실제 모델(ChatOpenAI·init_chat_model)에 붙이는 콜백 목록."""
    return [_ServiceBudgetCallback()]
