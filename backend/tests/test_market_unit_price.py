"""F07-04 기간제 이용권 하루 단가 계산·비교.

- 공개 매물의 하루 단가 = 희망가 / 남은 일수(만료일 − 기준일)
- 기간제 매물(남은 횟수 없음)도 시세 집계(prices)에 들어간다
- GET /api/market/unit-price 가 하루/회당/월 단가를 계산하고 같은 업종·지역 표본과 비교한다
- 가격 표본(price-samples)이 이용 기간(duration_days)을 받아 하루 단가를 가진다
- 표본 3건 미만이면 비율·순위를 단정하지 않는다
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.bizstatus.lookup import FakeStatusProvider
from app.check.store import CheckRegistry
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"
AS_OF = "2027-01-01"


@pytest.fixture
def env():
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=100, seed_fixtures=False)
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "check_registry", None),
        getattr(app.state, "guest_check_cache", None),
        getattr(app.state, "status_provider", None),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    app.state.check_registry = CheckRegistry()
    app.state.guest_check_cache = None
    app.state.status_provider = FakeStatusProvider()
    try:
        yield reg
    finally:
        (
            app.state.sessions,
            app.state.session_limiter,
            app.state.check_registry,
            app.state.guest_check_cache,
            app.state.status_provider,
        ) = old


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _period_listing(c: TestClient, **over) -> dict:
    payload = {
        "industry": "필라테스",
        "region": "마포구 연남동",
        "district": "마포구",
        "neighborhood": "연남동",
        "business_name": "A필라테스",
        "branch": "연남점",
        "price": 300_000,
        "expires_on": "2027-01-31",  # as_of 기준 30일 남음
        "transfer_fee_known": True,
        "transfer_fee": 30_000,
        "publish_consent": True,
    }
    payload.update(over)
    r = c.post("/api/market/listings", params={"as_of": AS_OF}, json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def test_period_listing_gets_price_per_day(env):
    c = _guest()
    listed = _period_listing(c)
    assert listed["price_per_day"] == 10_000
    assert listed["price_per_month"] == 300_000
    assert listed["price_per_session"] is None
    assert listed["price_basis"]["formula_per_day"] == "asking_price / days_left"

    got = c.get("/api/market/listings", params={"as_of": AS_OF}).json()
    row = next(x for x in got["items"] if x["listing_id"] == listed["listing_id"])
    assert row["price_per_day"] == 10_000


def test_prices_aggregates_duration_pass_per_day(env):
    c = _guest()
    # 하루 단가 10,000 / 12,000 / 8,000 → 중앙값 10,000
    _period_listing(c, price=300_000, expires_on="2027-01-31")
    _period_listing(c, price=360_000, expires_on="2027-01-31")
    _period_listing(c, price=240_000, expires_on="2027-01-31")
    # 횟수제 매물(만료일 없음)도 같은 그룹에 섞여 회당 단가만 만든다
    _period_listing(c, price=900_000, remaining_sessions=18, expires_on=None)

    r = c.get(
        "/api/market/prices",
        params={"industry": "필라테스", "region": "마포구 연남동", "as_of": AS_OF},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    group = body["groups"][0]
    assert group["sample_count"] == 4
    assert group["sample_count_price_per_day"] == 3
    assert group["price_per_day"]["median"] == 10_000
    assert group["price_per_day"]["min"] == 8_000
    assert group["price_per_day"]["max"] == 12_000
    assert group["median_price_per_day"] == 10_000
    # 하루 단가가 없는 횟수제 매물만 있던 예전에는 기간제가 통째로 빠졌다
    assert group["asking_price"]["sample_count"] == 4
    assert group["price_per_session"]["sample_count"] == 1
    assert group["calculation_basis"]["formula_per_day"] == "asking_price / days_left"


def test_unit_price_calculates_and_compares(env):
    c = _guest()
    for price in (300_000, 320_000, 280_000):  # 하루 10,000원 표본 3건
        _period_listing(c, price=price, expires_on="2027-01-31")

    r = c.get(
        "/api/market/unit-price",
        params={
            "price": 270_000,
            "expires_on": "2027-01-31",
            "industry": "필라테스",
            "region": "마포구 연남동",
            "as_of": AS_OF,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["input"]["days_left"] == 30
    assert body["unit_prices"] == {
        "price_per_day": 9_000,
        "price_per_session": None,
        "price_per_month": 270_000,
    }
    day = body["comparison"]["price_per_day"]
    assert day["status"] == "ok"
    assert day["market_median"] == 10_000
    assert day["position"] == "below_median"
    assert day["diff_from_median"] == -1_000
    assert day["diff_from_median_pct"] == -10.0
    assert day["ratio_permitted"] is True
    assert body["comparison"]["price_per_session"]["status"] == "not_computed"

    # 회당 단가도 함께 비교한다 (횟수제 매물 3건: 40,000 / 50,000 / 60,000)
    for price, sessions in ((800_000, 20), (900_000, 18), (720_000, 12)):
        _period_listing(c, price=price, remaining_sessions=sessions, expires_on="2027-01-31")
    r2 = c.get(
        "/api/market/unit-price",
        params={
            "price": 540_000,
            "remaining_sessions": 18,
            "industry": "필라테스",
            "region": "마포구 연남동",
            "as_of": AS_OF,
        },
    )
    body2 = r2.json()
    assert body2["unit_prices"]["price_per_session"] == 30_000
    session = body2["comparison"]["price_per_session"]
    assert session["status"] == "ok"
    assert session["market_median"] == 50_000
    assert session["position"] == "below_median"


def test_unit_price_small_sample_does_not_claim_ratio(env):
    c = _guest()
    _period_listing(c, price=300_000, expires_on="2027-01-31")
    r = c.get(
        "/api/market/unit-price",
        params={
            "price": 300_000,
            "expires_on": "2027-01-31",
            "industry": "필라테스",
            "region": "마포구 연남동",
            "as_of": AS_OF,
        },
    )
    day = r.json()["comparison"]["price_per_day"]
    assert day["status"] == "sample_too_small"
    assert day["market_median"] == 10_000
    assert day["position"] is None and day["ratio_permitted"] is False


def test_unit_price_uses_duration_days_and_price_samples(env):
    c = _guest()
    sample = c.post(
        "/api/market/price-samples",
        json={
            "industry": "요가",
            "region": "강남구 역삼동",
            "business_name": "B요가",
            "price": 210_000,
            "duration_days": 30,
            "observed_on": "2026-12-20",
            "source": "업체 홈페이지 가격표",
            "source_url": "https://example.com/yoga-price",
        },
    )
    assert sample.status_code == 201, sample.text
    assert sample.json()["price_per_day"] == 7_000
    assert sample.json()["price_per_month"] == 210_000
    assert sample.json()["duration_days"] == 30

    r = c.get(
        "/api/market/unit-price",
        params={
            "price": 240_000,
            "duration_days": 30,
            "industry": "요가",
            "region": "강남구 역삼동",
            "as_of": AS_OF,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["unit_prices"]["price_per_day"] == 8_000
    day = body["comparison"]["price_per_day"]
    assert day["status"] == "sample_too_small"
    assert day["market_median"] == 7_000  # 표본 1건은 중앙값만 참고로


def test_unit_price_handles_missing_input_and_past_expiry(env):
    c = _guest()
    none = c.get("/api/market/unit-price", params={"price": 100_000}).json()
    assert none["status"] == "insufficient_input"
    assert "하루 단가" in none["note"]

    past = c.get(
        "/api/market/unit-price",
        params={"price": 100_000, "expires_on": "2026-12-31", "as_of": AS_OF},
    )
    assert past.status_code == 422 and past.json()["error"] == "invalid_expires_on"
