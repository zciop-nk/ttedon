"""비회원 점검 임시 캐시·429 레이트리밋의 PostgreSQL 공유 영속 (다중 워커·재시작·토큰 바인딩).

- ``GuestCheckCache(pool=...)`` — guest_checks 공유 테이블. 다른 워커(새 객체)에서도
  같은 쿠키 토큰으로 조회되고, 토큰이 다르면 missing, TTL이 지나면 expired(410),
  승계는 1회 소비(원자적 pop).
- ``CheckAnalyzeRateLimiter(pool=...)`` — check_analyze_hits 공유 테이블. 워커가 달라도 같은 세션·IP
  한도를 함께 세고, 거절 시 어느 키에도 기록하지 않는다.
TEST_DATABASE_URL이 있을 때만 실행된다(없으면 pg_pool이 skip).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.check.limiter import CheckAnalyzeRateLimiter
from app.check.store import CheckRegistry, GuestCheckCache
from app.config import get_settings
from app.main import app
from app.session import PgSessionRegistry, SessionCreateLimiter

FIX = Path(__file__).parent / "fixtures"


class _Clock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _clean(pool) -> None:
    with pool.connection() as conn:
        conn.execute("DELETE FROM guest_checks")
        conn.execute("DELETE FROM check_analyze_hits")


@pytest.fixture
def pg_guest(pg_pool):
    GuestCheckCache(pool=pg_pool, clock=_Clock())  # 테이블 생성
    CheckAnalyzeRateLimiter(pool=pg_pool, clock=_Clock())
    _clean(pg_pool)
    yield pg_pool
    _clean(pg_pool)


def test_guest_cache_pg_is_shared_across_workers_and_token_bound(pg_guest):
    clock = _Clock()
    worker_a = GuestCheckCache(ttl_s=60, pool=pg_guest, clock=clock)
    worker_b = GuestCheckCache(ttl_s=60, pool=pg_guest, clock=clock)
    rec = {"check_id": "chk-pg-1", "summary": {"ok": True}, "paid": False}
    cached = worker_a.put(rec, "token-owner-1234567890")
    assert cached["storage"] == "ephemeral_guest_ttl" and cached["ttl_s"] == 60

    # 다른 워커(새 객체)에서 같은 소유 토큰이면 보인다
    status, got = worker_b.get("chk-pg-1", "token-owner-1234567890")
    assert status == "ok" and got["check_id"] == "chk-pg-1"
    # 토큰 재사용(다른 클라이언트)은 존재 여부도 흘리지 않는다
    assert worker_b.get("chk-pg-1", "token-other-0000000000") == ("missing", None)
    assert worker_b.get("chk-pg-1", None) == ("missing", None)

    # 한 워커의 갱신을 다른 워커가 본다
    status, updated = worker_a.update(
        "chk-pg-1", "token-owner-1234567890", lambda r: {**r, "paid": True}
    )
    assert status == "ok" and updated["paid"] is True
    assert worker_b.get("chk-pg-1", "token-owner-1234567890")[1]["paid"] is True
    assert worker_b.peek("chk-pg-1")["paid"] is True
    assert worker_b.exists("chk-pg-1") is True and worker_b.count() == 1

    # TTL이 지나면 두 워커 모두 expired (재시작해도 TTL은 벽시계 기준으로 유지)
    clock.advance(61)
    assert worker_a.get("chk-pg-1", "token-owner-1234567890") == ("expired", None)
    assert worker_b.get("chk-pg-1", "token-owner-1234567890") == ("expired", None)
    assert worker_b.peek("chk-pg-1") is None
    assert worker_a.update("chk-pg-1", "token-owner-1234567890", lambda r: r) == ("expired", None)


def test_guest_cache_pg_pop_for_claim_is_one_time_and_grace_purges(pg_guest):
    clock = _Clock()
    cache_a = GuestCheckCache(ttl_s=60, pool=pg_guest, clock=clock)
    cache_b = GuestCheckCache(ttl_s=60, pool=pg_guest, clock=clock)
    cache_a.put({"check_id": "chk-pg-2"}, "tok-1")
    # 승계는 1회 소비 — 다른 워커에서 두 번째 pop은 missing
    assert cache_b.pop_for_claim("chk-pg-2", "wrong") == ("missing", None)
    assert cache_a.exists("chk-pg-2") is True
    assert cache_b.pop_for_claim("chk-pg-2", "tok-1")[0] == "ok"
    assert cache_a.pop_for_claim("chk-pg-2", "tok-1") == ("missing", None)
    assert cache_a.count() == 0

    # 만료된 레코드는 pop_for_claim이 expired를 알려 주고 지우지 않는다
    cache_a.put({"check_id": "chk-pg-3"}, "tok-2")
    clock.advance(61)
    assert cache_b.pop_for_claim("chk-pg-3", "tok-2") == ("expired", None)
    assert cache_a.exists("chk-pg-3") is True

    # grace(3600s)가 지난 만료 레코드는 다음 저장 때 정리된다
    clock.advance(GuestCheckCache.GRACE_S + 1)
    cache_a.put({"check_id": "chk-pg-4"}, "tok-3")
    assert cache_a.exists("chk-pg-3") is False
    assert cache_a.count() == 1
    assert cache_a.delete("chk-pg-4") is True and cache_a.delete("chk-pg-4") is False


def test_guest_cache_pg_caps_entries_oldest_expired_first(pg_guest):
    clock = _Clock()
    cache = GuestCheckCache(ttl_s=10, max_entries=2, pool=pg_guest, clock=clock)
    cache.put({"check_id": "chk-a"}, "t")
    clock.advance(1)
    cache.put({"check_id": "chk-b"}, "t")
    clock.advance(20)  # a·b 둘 다 만료
    cache.put({"check_id": "chk-c"}, "t")
    assert cache.count() == 2
    assert cache.exists("chk-a") is False  # 가장 오래된 것부터
    assert cache.exists("chk-b") is True and cache.exists("chk-c") is True
    cache.clear()
    assert cache.count() == 0


def test_rate_limiter_pg_shared_across_workers(pg_guest):
    clock = _Clock()
    worker_a = CheckAnalyzeRateLimiter(clock=clock, pool=pg_guest)
    worker_b = CheckAnalyzeRateLimiter(clock=clock, pool=pg_guest)
    keys = ["ip:1.2.3.4", "session:abc"]

    assert worker_a.allow(keys, per_min=2, per_hour=10).allowed is True
    assert worker_b.allow(keys, per_min=2, per_hour=10).allowed is True
    # 세 번째는 다른 워커에서 와도 분 한도에 걸린다
    blocked = worker_a.allow(keys, per_min=2, per_hour=10)
    assert blocked.allowed is False and blocked.window == "minute"
    assert 1 <= blocked.retry_after_s <= 60

    # 분 창이 지나면 다시 허용
    clock.advance(61)
    assert worker_b.allow(keys, per_min=2, per_hour=10).allowed is True

    # 시간 한도는 워커를 넘어 함께 센다 (지금까지 3회)
    clock.advance(61)
    assert worker_a.allow(keys, per_min=100, per_hour=3).allowed is False
    hour = worker_b.allow(["ip:1.2.3.4"], per_min=100, per_hour=3)
    assert hour.allowed is False and hour.window == "hour"
    assert hour.retry_after_s > 60


def test_rate_limiter_pg_reject_does_not_record_any_key(pg_guest):
    clock = _Clock()
    lim = CheckAnalyzeRateLimiter(clock=clock, pool=pg_guest)
    # ip 키만 한도 소진
    assert lim.allow(["ip:9.9.9.9"], per_min=1, per_hour=10).allowed is True
    # 다른 키(session)와 함께 요청하면 하나라도 넘어 거절하고, 그 요청의 어떤 키도 기록하지 않는다
    denied = lim.allow(["ip:9.9.9.9", "session:new"], per_min=1, per_hour=10)
    assert denied.allowed is False
    # session:new는 아직 0회 → 단독으로는 허용되어야 한다
    assert lim.allow(["session:new"], per_min=1, per_hour=10).allowed is True
    lim.clear()
    assert lim.allow(["ip:9.9.9.9"], per_min=1, per_hour=10).allowed is True


def test_api_guest_check_and_limit_survive_worker_swap_with_pg(pg_guest, monkeypatch):
    """API 레벨: 워커가 바뀐 것처럼 캐시·리미터를 새로 만들어도 쿠키 점검과 429 한도가 이어진다."""
    st = app.state
    old = (
        st.sessions,
        st.session_limiter,
        st.check_registry,
        st.guest_check_cache,
        st.check_analyze_limiter,
    )
    st.sessions = PgSessionRegistry(pg_guest, FIX, ttl_s=3600, max_sessions=50, seed_fixtures=False)
    st.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    st.check_registry = CheckRegistry(pg_guest)
    st.guest_check_cache = GuestCheckCache(ttl_s=1800, pool=pg_guest)
    st.check_analyze_limiter = CheckAnalyzeRateLimiter(pool=pg_guest)
    monkeypatch.setattr(get_settings(), "check_analyze_rate_limit_per_min", 2)
    try:
        c = TestClient(app)
        contract = "계약서\n제1조 (위약금) 중도 해지 시 위약금은 계약금액의 30%로 한다.\n"
        first = c.post("/api/check/analyze", json={"text": contract})
        assert first.status_code == 201, first.text
        check_id = first.json()["check_id"]
        second = c.post("/api/check/analyze", json={"text": contract})
        assert second.status_code == 201, second.text
        third = c.post("/api/check/analyze", json={"text": contract})
        assert third.status_code == 429 and third.json()["error"] == "rate_limited"

        # 다른 워커로 넘어간 상황: 캐시·리미터를 새로 만들어도(같은 PG) 결과가 같다
        st.guest_check_cache = GuestCheckCache(ttl_s=1800, pool=pg_guest)
        st.check_analyze_limiter = CheckAnalyzeRateLimiter(pool=pg_guest)
        got = c.get(f"/api/check/{check_id}")
        assert got.status_code == 200, got.text
        assert got.json()["check_id"] == check_id
        still_limited = c.post("/api/check/analyze", json={"text": contract})
        assert still_limited.status_code == 429  # 분 한도 2회는 워커를 넘어 유지된다

        # 쿠키 없는 다른 클라이언트는 같은 check_id를 볼 수 없다 (소유 토큰 바인딩)
        assert TestClient(app).get(f"/api/check/{check_id}").status_code == 404
    finally:
        (
            st.sessions,
            st.session_limiter,
            st.check_registry,
            st.guest_check_cache,
            st.check_analyze_limiter,
        ) = old
