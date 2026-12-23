"""ServiceBudget 일·월 한도와 사용자별 LLM 한도의 메모리·Postgres 영속화 검증 (2026-12-23).

- 메모리 폴백에서도 하루·한 달(KST) 기간이 정확히 갈리고, 한도에 걸린 호출은 세지 않는다
- ``DATABASE_URL``이 있을 때 쓰는 ``PgBudgetStore``는 여러 워커(인스턴스)와 재시작 뒤에도
  서비스·사용자 카운터를 공유한다 (``TEST_DATABASE_URL``이 있을 때만 PG 테스트 실행)
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.usage import service_budget as sb
from app.usage.budget_store import MemoryBudgetStore, PgBudgetStore
from app.usage.service_budget import (
    COST_KIND,
    KST,
    ServiceBudget,
    ServiceBudgetExceeded,
    estimate_llm_cost_micros,
    service_callbacks,
)

DAY1 = datetime(2026, 12, 22, 10, 0, tzinfo=KST)
DAY2 = datetime(2026, 12, 23, 10, 0, tzinfo=KST)
NEXT_MONTH = datetime(2027, 1, 1, 0, 30, tzinfo=KST)


def _settings(**over):
    base = dict(
        service_daily_llm_calls=10,
        service_daily_llm_tokens=10_000,
        service_daily_llm_cost_usd=10.0,
        service_daily_voice_calls=10,
        service_daily_ocr_calls=10,
        service_daily_embedding_calls=10,
        service_monthly_llm_calls=100,
        service_monthly_llm_tokens=100_000,
        service_monthly_llm_cost_usd=100.0,
        service_monthly_voice_calls=100,
        service_monthly_ocr_calls=100,
        service_monthly_embedding_calls=100,
        user_daily_llm_calls=5,
        user_daily_llm_tokens=5_000,
        user_daily_llm_cost_usd=1.0,
        user_monthly_llm_calls=10,
        user_monthly_llm_tokens=10_000,
        user_monthly_llm_cost_usd=2.0,
        llm_cost_usd_per_mtok=1.0,
    )
    base.update(over)
    return SimpleNamespace(**base)


# ---------------------------------------------------------------- 메모리 폴백


def test_memory_mode_is_default_and_snapshot_reports_backend():
    budget = ServiceBudget()
    assert budget.snapshot(settings=_settings(), now=DAY1)["backend"] == "memory"
    budget.charge("llm_calls", settings=_settings(), now=DAY1)
    snap = budget.snapshot(settings=_settings(), now=DAY1)
    assert snap["day"] == "2026-12-22" and snap["month"] == "2026-12"
    assert snap["used"]["llm_calls"] == 1
    assert snap["month_used"]["llm_calls"] == 1


def test_service_monthly_limit_survives_day_change_and_resets_next_month():
    budget = ServiceBudget(MemoryBudgetStore())
    s = _settings(service_daily_llm_calls=10, service_monthly_llm_calls=2)
    budget.charge("llm_calls", settings=s, now=DAY1)
    budget.charge("llm_calls", settings=s, now=DAY2)  # 다른 날, 같은 달 → 월간 누적
    with pytest.raises(ServiceBudgetExceeded):
        budget.charge("llm_calls", settings=s, now=DAY2)
    assert budget.snapshot(settings=s, now=DAY2)["month_used"]["llm_calls"] == 2
    # 새 달이면 월간 카운터가 새로 시작한다
    budget.charge("llm_calls", settings=s, now=NEXT_MONTH)
    assert budget.snapshot(settings=s, now=NEXT_MONTH)["month_used"]["llm_calls"] == 1


def test_blocked_charge_is_not_counted():
    budget = ServiceBudget(MemoryBudgetStore())
    s = _settings(service_daily_llm_calls=1)
    budget.charge("llm_calls", settings=s, now=DAY1)
    with pytest.raises(ServiceBudgetExceeded):
        budget.charge("llm_calls", settings=s, now=DAY1)
    assert budget.snapshot(settings=s, now=DAY1)["used"]["llm_calls"] == 1


def test_llm_cost_estimate_and_limits():
    s = _settings(llm_cost_usd_per_mtok=0.6)
    assert estimate_llm_cost_micros(1_000_000, settings=s) == 600_000
    assert estimate_llm_cost_micros(500, settings=s) == 300

    budget = ServiceBudget(MemoryBudgetStore())
    rich = _settings(llm_cost_usd_per_mtok=1.0, service_daily_llm_cost_usd=0.001)
    budget.add("llm_tokens", 1_000, now=DAY1)
    budget.add(COST_KIND, estimate_llm_cost_micros(1_000, settings=rich), now=DAY1)
    with pytest.raises(ServiceBudgetExceeded) as e:
        budget.check(COST_KIND, settings=rich, now=DAY1)
    assert e.value.kind == COST_KIND and e.value.limit == 1_000


def test_user_daily_and_monthly_limits_are_per_subject():
    budget = ServiceBudget(MemoryBudgetStore())
    s = _settings(user_daily_llm_calls=2, user_monthly_llm_calls=3)
    budget.user_charge("u-a", "llm_calls", settings=s, now=DAY1)
    budget.user_charge("u-a", "llm_calls", settings=s, now=DAY1)
    with pytest.raises(ServiceBudgetExceeded):
        budget.user_charge("u-a", "llm_calls", settings=s, now=DAY1)  # 하루 2회 소진
    # 다른 사용자는 영향 없음
    budget.user_charge("u-b", "llm_calls", settings=s, now=DAY1)
    # 다음 날은 일간 한도가 새로 시작되지만 월간은 누적(3회)된다
    budget.user_charge("u-a", "llm_calls", settings=s, now=DAY2)
    with pytest.raises(ServiceBudgetExceeded):
        budget.user_charge("u-a", "llm_calls", settings=s, now=DAY2)
    snap = budget.user_snapshot("u-a", settings=s, now=DAY2)
    assert snap["counts"]["llm_calls"] == 1
    assert snap["month_counts"]["llm_calls"] == 3
    assert snap["remaining"]["llm_calls"] == 1
    assert snap["month_remaining"]["llm_calls"] == 0


def test_user_token_and_cost_check_blocks_next_call():
    budget = ServiceBudget(MemoryBudgetStore())
    s = _settings(
        user_daily_llm_tokens=100,
        user_daily_llm_cost_usd=0.001,
        llm_cost_usd_per_mtok=1.0,
    )
    budget.user_add("u-a", "llm_tokens", 100, now=DAY1)
    budget.user_add("u-a", COST_KIND, 1_000, now=DAY1)
    with pytest.raises(ServiceBudgetExceeded) as e:
        budget.user_check("u-a", "llm_tokens", settings=s, now=DAY1)
    assert e.value.kind == "llm_tokens"
    with pytest.raises(ServiceBudgetExceeded):
        budget.user_check("u-a", COST_KIND, settings=s, now=DAY1)
    # 다른 사용자는 통과
    budget.user_check("u-b", "llm_tokens", settings=s, now=DAY1)


def test_callback_with_subject_charges_service_and_user_and_records_tokens(monkeypatch):
    fresh = ServiceBudget(MemoryBudgetStore())
    monkeypatch.setattr(sb, "SERVICE_BUDGET", fresh)
    s = _settings(
        service_daily_llm_calls=2,
        service_daily_llm_tokens=1_000,
        service_daily_llm_cost_usd=10.0,
        user_daily_llm_calls=1,
        user_daily_llm_tokens=10_000,
        user_daily_llm_cost_usd=10.0,
    )
    callback = service_callbacks("u-a", settings=s)[0]
    callback.on_chat_model_start(None, [])
    callback.on_llm_end(
        SimpleNamespace(llm_output={"token_usage": {"total_tokens": 400}}, generations=[])
    )
    snap = fresh.snapshot(settings=s, now=datetime.now(KST))
    user = fresh.user_snapshot("u-a", settings=s, now=datetime.now(KST))
    assert snap["used"]["llm_calls"] == 1
    assert snap["used"]["llm_tokens"] == 400
    assert snap["used"][COST_KIND] == 400  # 단가 1.0 USD/1M 토큰 → 400 토큰 = 400 micros
    assert user["counts"]["llm_calls"] == 1
    assert user["counts"]["llm_tokens"] == 400
    # 사용자 하루 호출 한도(1회)에 걸려 다음 호출은 서비스 카운터를 올리기 전에 막힌다
    with pytest.raises(ServiceBudgetExceeded):
        callback.on_chat_model_start(None, [])
    assert fresh.snapshot(settings=s, now=datetime.now(KST))["used"]["llm_calls"] == 1


# ---------------------------------------------------------------- Postgres 공유 테이블


@pytest.fixture
def pg_budget(pg_pool):
    PgBudgetStore(pg_pool).reset()
    yield lambda: ServiceBudget(PgBudgetStore(pg_pool))
    PgBudgetStore(pg_pool).reset()


def test_pg_budget_survives_restart_for_service_and_user(pg_budget):
    s = _settings(service_daily_llm_calls=2, user_daily_llm_calls=1)
    worker1 = pg_budget()
    assert worker1.snapshot(settings=s, now=DAY1)["backend"] == "postgres"
    worker1.charge("llm_calls", settings=s, now=DAY1)
    worker1.charge("llm_calls", settings=s, now=DAY1)
    worker1.user_charge("u-a", "llm_calls", settings=s, now=DAY1)
    # '재시작': 새 ServiceBudget + 새 PgBudgetStore (프로세스 메모리는 비어 있음)
    worker2 = pg_budget()
    with pytest.raises(ServiceBudgetExceeded):
        worker2.charge("llm_calls", settings=s, now=DAY1)
    with pytest.raises(ServiceBudgetExceeded):
        worker2.user_charge("u-a", "llm_calls", settings=s, now=DAY1)
    assert worker2.snapshot(settings=s, now=DAY1)["used"]["llm_calls"] == 2
    assert worker2.user_snapshot("u-a", settings=s, now=DAY1)["counts"]["llm_calls"] == 1


def test_pg_monthly_counter_continues_across_days_in_same_month(pg_budget):
    s = _settings(service_daily_llm_calls=10, service_monthly_llm_calls=2)
    worker1 = pg_budget()
    worker1.charge("llm_calls", settings=s, now=DAY1)
    worker1.charge("llm_calls", settings=s, now=DAY2)
    restarted = pg_budget()
    with pytest.raises(ServiceBudgetExceeded):
        restarted.charge("llm_calls", settings=s, now=DAY2)
    # 다음 달에는 다시 열린다
    restarted.charge("llm_calls", settings=s, now=NEXT_MONTH)
    assert restarted.snapshot(settings=s, now=NEXT_MONTH)["month_used"]["llm_calls"] == 1


def test_pg_concurrent_workers_never_exceed_limit(pg_budget):
    limit = 5
    s = _settings(service_daily_llm_calls=limit, service_monthly_llm_calls=1000)
    workers = [pg_budget() for _ in range(12)]
    barrier = threading.Barrier(len(workers))
    ok_count = 0
    blocked = 0
    errors: list[Exception] = []
    lock = threading.Lock()

    def go(budget: ServiceBudget) -> None:
        nonlocal ok_count, blocked
        try:
            barrier.wait()
            budget.charge("llm_calls", settings=s, now=DAY1)
            with lock:
                ok_count += 1
        except ServiceBudgetExceeded:
            with lock:
                blocked += 1
        except Exception as e:  # pragma: no cover - 실패 보고용
            errors.append(e)

    threads = [threading.Thread(target=go, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    assert ok_count == limit and blocked == len(workers) - limit
    assert workers[0].snapshot(settings=s, now=DAY1)["used"]["llm_calls"] == limit


def test_pg_user_limit_is_shared_and_isolated_between_users(pg_budget):
    s = _settings(user_daily_llm_calls=3)
    workers = [pg_budget() for _ in range(6)]
    barrier = threading.Barrier(len(workers))
    ok_count = 0
    blocked = 0
    lock = threading.Lock()

    def go(budget: ServiceBudget) -> None:
        nonlocal ok_count, blocked
        try:
            barrier.wait()
            budget.user_charge("u-shared", "llm_calls", settings=s, now=DAY1)
            with lock:
                ok_count += 1
        except ServiceBudgetExceeded:
            with lock:
                blocked += 1

    threads = [threading.Thread(target=go, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert ok_count == 3 and blocked == 3
    # 다른 사용자는 자기 한도로 따로 센다
    restarted = pg_budget()
    restarted.user_charge("u-other", "llm_calls", settings=s, now=DAY1)
    assert restarted.user_snapshot("u-other", settings=s, now=DAY1)["counts"]["llm_calls"] == 1
    with pytest.raises(ServiceBudgetExceeded):
        restarted.user_charge("u-shared", "llm_calls", settings=s, now=DAY1)


def test_pg_user_token_and_cost_limits_persist(pg_budget):
    s = _settings(
        user_daily_llm_tokens=500,
        user_daily_llm_cost_usd=0.001,
        llm_cost_usd_per_mtok=1.0,
    )
    worker1 = pg_budget()
    worker1.user_add("u-a", "llm_tokens", 500, now=DAY1)
    worker1.user_add("u-a", COST_KIND, 1_000, now=DAY1)
    worker2 = pg_budget()
    with pytest.raises(ServiceBudgetExceeded):
        worker2.user_check("u-a", "llm_tokens", settings=s, now=DAY1)
    with pytest.raises(ServiceBudgetExceeded):
        worker2.user_check("u-a", COST_KIND, settings=s, now=DAY1)
    # 다음 날: 토큰·비용 일간 카운터는 새로 시작
    worker2.user_check("u-a", "llm_tokens", settings=s, now=DAY1 + timedelta(days=1))
