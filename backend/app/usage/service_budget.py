"""서비스 전체·사용자별 AI 사용 한도 (상용 출시 차단 사유: 비용 한도).

세션별 한도(요청·토큰·음성 시간당)는 이미 있지만, 게스트 세션은 새로 만들 수 있어
세션 한도만으로는 하루 총비용을 묶지 못한다. 여기서 프로세스(또는 공유 DB) 전체의
하루·한 달(KST) 합계를 센다.

- LLM: 모델 호출 수와 토큰 수, 추정 비용(마이크로 USD). LangChain 콜백으로 호출 **전에**
  막는다(raise_error=True)
- 음성: STT·TTS 실제 호출 수
- 한도는 설정값(SERVICE_DAILY_*·SERVICE_MONTHLY_*·USER_DAILY_LLM_*·USER_MONTHLY_LLM_*).
  0이면 그 항목은 막지 않음. 키가 없으면(stub) 세지 않음
- 넘으면 ServiceBudgetExceeded → API는 429 service_budget_exceeded, 그래프는 실행 실패(HOLD)
- 저장소: ``DATABASE_URL``이 있으면 앱 시작 시 ``PgBudgetStore``를 붙여 여러 워커·재시작
  뒤에도 카운터가 이어진다. 없으면 프로세스 메모리(``MemoryBudgetStore``)로 폴백한다.
- 사용자별 LLM 한도는 계정 ID(없으면 게스트 세션 해시)를 subject로 같은 저장소에 남긴다.
  요청 중에는 ``UserBudgetScopeMiddleware``가 세션 쿠키에서 구한 subject(``user:{id}`` 또는
  ``guest-{hash12}``)를 contextvar에 넣어 두고, 콜백이 모델 호출 시점에 그것을 읽는다.
  그래서 앱 시작 때 한 번 만든 모델도 요청마다 그 사용자의 한도로 차감·차단된다.
"""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from app.usage.budget_store import (
    PERIOD_DAY,
    PERIOD_MONTH,
    SCOPE_SERVICE,
    SCOPE_USER,
    BudgetStore,
    MemoryBudgetStore,
    PgBudgetStore,
)

KST = timezone(timedelta(hours=9))

USER_USAGE_KIND = "usage_counter"  # 저장소 문서 kind (doc_id = YYYY-MM-DD)
USAGE_KINDS = ("llm_calls", "llm_tokens", "voice_calls", "ocr_calls", "embedding_calls")
COST_KIND = "llm_cost_micros"  # 추정 비용은 1 USD = 1,000,000 마이크로 단위 정수로 센다
USER_LLM_KINDS = ("llm_calls", "llm_tokens", COST_KIND)


def _day_key(day: Any = None, now: datetime | None = None) -> str:
    if day is None:
        return (now or datetime.now(KST)).astimezone(KST).date().isoformat()
    if isinstance(day, datetime):
        return day.astimezone(KST).date().isoformat()
    if hasattr(day, "isoformat"):
        return str(day.isoformat())[:10]
    return str(day)[:10]


def _month_key(day: Any = None, now: datetime | None = None) -> str:
    return _day_key(day, now)[:7]


def _period_keys(now: datetime | None = None) -> tuple[str, str]:
    day = _day_key(None, now)
    return day, day[:7]


def _usd_to_micros(value: Any) -> int:
    try:
        return max(0, int(round(float(value or 0) * 1_000_000)))
    except (TypeError, ValueError):
        return 0


def estimate_llm_cost_micros(tokens: int, *, settings: Any = None) -> int:
    """토큰 수로 LLM 추정 비용(마이크로 USD)을 계산한다.

    단가 ``llm_cost_usd_per_mtok``(USD / 100만 토큰)는 가설값이다.
    토큰 수 × (USD / 1M) × 1M 마이크로 = 토큰 수 × USD/1M.
    """
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    per_mtok = float(getattr(settings, "llm_cost_usd_per_mtok", 0.0) or 0.0)
    return max(0, int(round(max(0, int(tokens)) * per_mtok)))


class ServiceBudgetExceeded(RuntimeError):
    def __init__(self, kind: str, used: int, limit: int) -> None:
        super().__init__(f"service_budget_exceeded:{kind}")
        self.kind, self.used, self.limit = kind, used, limit


def _failure_parts(failure: tuple[str, str, str, int, int] | None) -> tuple[int, int]:
    if failure is None:
        return 0, 0
    _period, _period_key, _kind, used, limit = failure
    return int(used), int(limit)


class ServiceBudget:
    """서비스 전체 하루·월간 한도 + 사용자별 LLM 하루·월간 한도.

    카운터는 ``store``(메모리 기본, Postgres 주입 가능)에 둔다. 한 번의 호출이 하루와
    한 달 두 기간을 함께 넘기면 둘 다 확인한 뒤에만 더한다(한도에 걸린 호출은 세지 않음).
    """

    def __init__(self, store: BudgetStore | None = None) -> None:
        self._lock = threading.RLock()
        self._store: BudgetStore = store if store is not None else MemoryBudgetStore()

    @property
    def store(self) -> BudgetStore:
        return self._store

    def bind_store(self, store: BudgetStore | None) -> ServiceBudget:
        """저장소를 바꾼다(앱 시작 시 Postgres, 테스트에서 메모리·PG 전환)."""
        with self._lock:
            self._store = store if store is not None else MemoryBudgetStore()
        return self

    @staticmethod
    def _limits(settings: Any) -> dict[str, int]:
        """서비스 전체 하루 한도 (기존 이름 유지)."""
        return {
            "llm_calls": int(getattr(settings, "service_daily_llm_calls", 0) or 0),
            "llm_tokens": int(getattr(settings, "service_daily_llm_tokens", 0) or 0),
            COST_KIND: _usd_to_micros(getattr(settings, "service_daily_llm_cost_usd", 0)),
            "voice_calls": int(getattr(settings, "service_daily_voice_calls", 0) or 0),
            "ocr_calls": int(getattr(settings, "service_daily_ocr_calls", 0) or 0),
            "embedding_calls": int(getattr(settings, "service_daily_embedding_calls", 0) or 0),
        }

    @staticmethod
    def _monthly_limits(settings: Any) -> dict[str, int]:
        return {
            "llm_calls": int(getattr(settings, "service_monthly_llm_calls", 0) or 0),
            "llm_tokens": int(getattr(settings, "service_monthly_llm_tokens", 0) or 0),
            COST_KIND: _usd_to_micros(getattr(settings, "service_monthly_llm_cost_usd", 0)),
            "voice_calls": int(getattr(settings, "service_monthly_voice_calls", 0) or 0),
            "ocr_calls": int(getattr(settings, "service_monthly_ocr_calls", 0) or 0),
            "embedding_calls": int(getattr(settings, "service_monthly_embedding_calls", 0) or 0),
        }

    @staticmethod
    def _user_daily_limits(settings: Any) -> dict[str, int]:
        return {
            "llm_calls": int(getattr(settings, "user_daily_llm_calls", 0) or 0),
            "llm_tokens": int(getattr(settings, "user_daily_llm_tokens", 0) or 0),
            COST_KIND: _usd_to_micros(getattr(settings, "user_daily_llm_cost_usd", 0)),
        }

    @staticmethod
    def _user_monthly_limits(settings: Any) -> dict[str, int]:
        return {
            "llm_calls": int(getattr(settings, "user_monthly_llm_calls", 0) or 0),
            "llm_tokens": int(getattr(settings, "user_monthly_llm_tokens", 0) or 0),
            COST_KIND: _usd_to_micros(getattr(settings, "user_monthly_llm_cost_usd", 0)),
        }

    @staticmethod
    def _settings(settings: Any) -> Any:
        if settings is not None:
            return settings
        from app.config import get_settings

        return get_settings()

    def _add_service(self, kind: str, units: int, limits_day: int, limits_month: int, now) -> None:
        day, month = _period_keys(now)
        ok, failure = self._store.add_many(
            SCOPE_SERVICE,
            "service",
            [
                (PERIOD_DAY, day, kind, units, limits_day),
                (PERIOD_MONTH, month, kind, units, limits_month),
            ],
        )
        if not ok:
            used, limit = _failure_parts(failure)
            raise ServiceBudgetExceeded(kind, used, limit)

    def charge(self, kind: str, units: int = 1, *, settings: Any = None, now=None) -> None:
        """미리 막는 항목(호출 수). 하루·월간 한도를 넘기면 세지 않고 예외."""
        settings = self._settings(settings)
        units = max(0, int(units))
        self._add_service(
            kind,
            units,
            self._limits(settings).get(kind, 0),
            self._monthly_limits(settings).get(kind, 0),
            now,
        )

    def check(self, kind: str, *, settings: Any = None, now=None) -> None:
        """이미 넘긴 항목(토큰·비용처럼 사후 집계)이면 다음 호출을 막는다."""
        settings = self._settings(settings)
        day, month = _period_keys(now)
        ok, failure = self._store.check_many(
            SCOPE_SERVICE,
            "service",
            [
                (PERIOD_DAY, day, kind, self._limits(settings).get(kind, 0)),
                (PERIOD_MONTH, month, kind, self._monthly_limits(settings).get(kind, 0)),
            ],
        )
        if not ok:
            used, limit = _failure_parts(failure)
            raise ServiceBudgetExceeded(kind, used, limit)

    def add(self, kind: str, units: int, *, now=None) -> None:
        units = max(0, int(units))
        day, month = _period_keys(now)
        self._store.add_many(
            SCOPE_SERVICE,
            "service",
            [
                (PERIOD_DAY, day, kind, units, 0),
                (PERIOD_MONTH, month, kind, units, 0),
            ],
        )

    def snapshot(self, *, settings: Any = None, now=None) -> dict:
        settings = self._settings(settings)
        day, month = _period_keys(now)
        daily = self._store.read(SCOPE_SERVICE, "service", PERIOD_DAY, day)
        monthly = self._store.read(SCOPE_SERVICE, "service", PERIOD_MONTH, month)
        return {
            "day": day,
            "month": month,
            "used": dict(daily),
            "month_used": dict(monthly),
            "limits": self._limits(settings),
            "monthly_limits": self._monthly_limits(settings),
            "backend": "postgres" if isinstance(self._store, PgBudgetStore) else "memory",
        }

    def reset(self, *, scope: str | None = None, subject: str | None = None) -> None:
        """테스트 전용 — 카운터를 지운다 (기본은 전부)."""
        self._store.reset(scope=scope, subject=subject)

    # --- 사용자별 LLM 한도 (계정·게스트 세션 subject) ---------------------------------------

    @staticmethod
    def _subject(subject: str) -> str:
        cleaned = str(subject or "").strip()
        return cleaned or "anonymous"

    def user_charge(
        self, subject: str, kind: str, units: int = 1, *, settings: Any = None, now=None
    ) -> None:
        settings = self._settings(settings)
        units = max(0, int(units))
        day, month = _period_keys(now)
        ok, failure = self._store.add_many(
            SCOPE_USER,
            self._subject(subject),
            [
                (
                    PERIOD_DAY,
                    day,
                    kind,
                    units,
                    self._user_daily_limits(settings).get(kind, 0),
                ),
                (
                    PERIOD_MONTH,
                    month,
                    kind,
                    units,
                    self._user_monthly_limits(settings).get(kind, 0),
                ),
            ],
        )
        if not ok:
            used, limit = _failure_parts(failure)
            raise ServiceBudgetExceeded(kind, used, limit)

    def user_check(self, subject: str, kind: str, *, settings: Any = None, now=None) -> None:
        settings = self._settings(settings)
        day, month = _period_keys(now)
        ok, failure = self._store.check_many(
            SCOPE_USER,
            self._subject(subject),
            [
                (PERIOD_DAY, day, kind, self._user_daily_limits(settings).get(kind, 0)),
                (PERIOD_MONTH, month, kind, self._user_monthly_limits(settings).get(kind, 0)),
            ],
        )
        if not ok:
            used, limit = _failure_parts(failure)
            raise ServiceBudgetExceeded(kind, used, limit)

    def user_add(self, subject: str, kind: str, units: int, *, now=None) -> None:
        units = max(0, int(units))
        day, month = _period_keys(now)
        self._store.add_many(
            SCOPE_USER,
            self._subject(subject),
            [
                (PERIOD_DAY, day, kind, units, 0),
                (PERIOD_MONTH, month, kind, units, 0),
            ],
        )

    def user_snapshot(self, subject: str, *, settings: Any = None, now=None) -> dict:
        settings = self._settings(settings)
        day, month = _period_keys(now)
        key = self._subject(subject)
        daily_raw = self._store.read(SCOPE_USER, key, PERIOD_DAY, day)
        monthly_raw = self._store.read(SCOPE_USER, key, PERIOD_MONTH, month)
        counts = {kind: int(daily_raw.get(kind, 0)) for kind in USER_LLM_KINDS}
        month_counts = {kind: int(monthly_raw.get(kind, 0)) for kind in USER_LLM_KINDS}
        limits = self._user_daily_limits(settings)
        monthly_limits = self._user_monthly_limits(settings)

        def remaining(used: dict[str, int], lim: dict[str, int]) -> dict[str, int | None]:
            return {
                kind: (max(lim[kind] - used.get(kind, 0), 0) if lim.get(kind, 0) > 0 else None)
                for kind in USER_LLM_KINDS
            }

        return {
            "subject": key,
            "day": day,
            "month": month,
            "counts": counts,
            "month_counts": month_counts,
            "limits": limits,
            "monthly_limits": monthly_limits,
            "remaining": remaining(counts, limits),
            "month_remaining": remaining(month_counts, monthly_limits),
        }


SERVICE_BUDGET = ServiceBudget()

# 지금 처리 중인 요청의 사용자 LLM 한도 subject. 요청 미들웨어가 채우고 콜백이 읽는다.
_REQUEST_SUBJECT: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ttedon_request_budget_subject", default=None
)


def current_budget_subject() -> str | None:
    """지금 처리 중인 요청의 사용자 한도 subject. 요청 밖(백그라운드 작업 등)이면 None."""
    return _REQUEST_SUBJECT.get()


@contextmanager
def budget_subject_scope(subject: str | None) -> Iterator[str | None]:
    """이 블록 안에서 만든·부른 모델 콜백이 사용자 한도에 쓸 subject를 정한다.

    요청 미들웨어가 요청 하나를 감쌀 때 쓰고, HTTP 밖(테스트·배치)에서 같은 배선을 쓸 때도 쓴다.
    """
    token = _REQUEST_SUBJECT.set(subject)
    try:
        yield subject
    finally:
        _REQUEST_SUBJECT.reset(token)


def budget_subject(*, user_id: str | None = None, session_id: str | None = None) -> str:
    """사용자 한도 subject. 로그인 계정은 ``user:{user_id}``, 게스트는 세션 해시 앞 12자."""
    if user_id:
        return f"user:{user_id}"
    if not session_id:
        return "anonymous"
    from app.session import token_hash

    return f"guest-{token_hash(session_id)[:12]}"


def subject_for_request(registry: Any = None, cookie: str | None = None) -> str | None:
    """요청의 세션 쿠키 → 사용자 LLM 한도 subject (``user:{id}`` 또는 ``guest-{hash12}``).

    - 쿠키가 없으면 None: 사용자 한도 없이 서비스 전체 한도만 적용한다
    - 로그인 세션이면 계정 ID, 아니면 게스트 세션 해시 앞 12자
    - 세션 조회가 실패하면 잘못된 계정·버킷에 세지 않도록 None
    """
    if not cookie:
        return None
    user_id: str | None = None
    if registry is not None:
        try:
            user = registry.user_for_session(cookie)
        except Exception:  # noqa: BLE001 — 세션 조회 장애로 잘못된 주체에 과금하지 않는다
            return None
        user_id = getattr(user, "user_id", None) if user is not None else None
    return budget_subject(user_id=user_id, session_id=cookie)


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
    """모델 호출 직전 호출 수·토큰·추정 비용 한도를 확인하고, 끝나면 실제 사용량을 더한다.

    사용자 subject는 ① 생성할 때 넘긴 명시값, ② 없으면 지금 요청의 contextvar
    (``UserBudgetScopeMiddleware``가 세션 쿠키로 채운다) 순으로 고른다. 콜백 하나를 앱 시작 때
    만들어 여러 요청이 함께 써도 호출마다 그 요청의 사용자 한도로 확인·차감된다.
    호출(run_id)마다 시작 때 고른 subject를 기억해 끝날 때 같은 사용자에게 토큰·비용을 더한다.
    """

    raise_error = True  # 콜백 예외를 삼키지 않게 → 호출 자체가 일어나지 않는다

    def __init__(self, subject: str | None = None, settings: Any = None) -> None:
        super().__init__()
        self.subject = subject
        self._settings = settings
        self._runs: dict[Any, str | None] = {}
        empty: tuple[bool, str | None] = (False, None)
        self._last_subject = contextvars.ContextVar("llm_budget_subject", default=empty)
        self._lock = threading.Lock()

    def _settings_obj(self) -> Any:
        if self._settings is not None:
            return self._settings
        from app.config import get_settings

        return get_settings()

    def _resolve_subject(self) -> str | None:
        """명시 subject가 우선, 없으면 지금 요청의 contextvar 값."""
        return self.subject or current_budget_subject()

    def _before(self, run_id: Any = None) -> None:
        settings = self._settings_obj()
        subject = self._resolve_subject()
        SERVICE_BUDGET.check(COST_KIND, settings=settings)
        SERVICE_BUDGET.check("llm_tokens", settings=settings)
        if subject:
            SERVICE_BUDGET.user_check(subject, COST_KIND, settings=settings)
            SERVICE_BUDGET.user_check(subject, "llm_tokens", settings=settings)
            # 호출 수는 charge가 used+1 > limit을 막으므로 미리 used >= limit를 확인한다
            SERVICE_BUDGET.user_check(subject, "llm_calls", settings=settings)
        SERVICE_BUDGET.charge("llm_calls", settings=settings)
        if subject:
            SERVICE_BUDGET.user_charge(subject, "llm_calls", settings=settings)
        with self._lock:
            if run_id is not None:
                self._runs[run_id] = subject
            else:
                self._last_subject.set((True, subject))

    def _end_subject(self, run_id: Any = None) -> str | None:
        """호출 시작 때 기억한 subject. 그런 기록이 없으면 지금 contextvar로 대신한다."""
        with self._lock:
            if run_id is not None:
                if run_id in self._runs:
                    return self._runs.pop(run_id)
            else:
                seen, last = self._last_subject.get()
                if seen:
                    self._last_subject.set((False, None))
                    return last
        return self._resolve_subject()

    def on_chat_model_start(self, serialized, messages, **kwargs):
        self._before(kwargs.get("run_id"))

    def on_llm_start(self, serialized, prompts, **kwargs):
        self._before(kwargs.get("run_id"))

    def on_llm_error(self, error, **kwargs):
        # 실패한 호출의 사용자 참조만 제거한다. 예외 원문은 보관하지 않는다.
        self._end_subject(kwargs.get("run_id"))

    def on_llm_end(self, response, **kwargs):
        subject = self._end_subject(kwargs.get("run_id"))
        usage = (getattr(response, "llm_output", None) or {}).get("token_usage") or {}
        total = usage.get("total_tokens")
        if total is None:
            total = 0
            for gens in getattr(response, "generations", []) or []:
                for g in gens:
                    meta = getattr(getattr(g, "message", None), "usage_metadata", None) or {}
                    total += int(meta.get("total_tokens", 0) or 0)
        total = max(0, int(total or 0))
        if total:
            SERVICE_BUDGET.add("llm_tokens", total)
            cost = estimate_llm_cost_micros(total, settings=self._settings_obj())
            if cost:
                SERVICE_BUDGET.add(COST_KIND, cost)
            if subject:
                SERVICE_BUDGET.user_add(subject, "llm_tokens", total)
                if cost:
                    SERVICE_BUDGET.user_add(subject, COST_KIND, cost)


def service_callbacks(subject: str | None = None, *, settings: Any = None) -> list:
    """실제 모델(ChatOpenAI·init_chat_model)에 붙이는 콜백 목록.

    ``subject``를 주면 서비스 전체 한도와 함께 그 사용자의 LLM 한도를 확인·기록한다.
    subject를 비워 두면 호출 시점에 요청 contextvar(``UserBudgetScopeMiddleware``가 세션
    쿠키로 정한 ``user:{id}`` / ``guest-{hash12}``)를 읽으므로, 앱 시작 때 만든 공용 모델도
    요청마다 해당 사용자 한도로 차감·차단된다.
    """
    return [_ServiceBudgetCallback(subject=subject, settings=settings)]
