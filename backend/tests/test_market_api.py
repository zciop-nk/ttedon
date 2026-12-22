"""Track C: 양도·양수 장터·역방향 매칭·지역 시세 기반(사용자 격리·마스킹·결정형)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.check.store import CheckRegistry
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"

CONTRACT_WITH_PII = """계약서
성명: 홍길동
연락처: 010-1234-5678
결제번호: PAY-20261222-0001
제1조 (양도) 회원은 사업자 동의를 받아 양도를 할 수 있다.
제2조 (위약금) 위약금은 계약금액의 20%로 한다.
"""


@pytest.fixture
def market_env():
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=20, seed_fixtures=False)
    old_sessions, old_lim = app.state.sessions, app.state.session_limiter
    old_registry = getattr(app.state, "check_registry", None)
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    app.state.check_registry = CheckRegistry()
    try:
        yield reg
    finally:
        app.state.sessions, app.state.session_limiter = old_sessions, old_lim
        if old_registry is None:
            app.state.check_registry = CheckRegistry()
        else:
            app.state.check_registry = old_registry


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _listing(c: TestClient, **overrides) -> dict:
    payload = {
        "industry": "필라테스",
        "region": "마포구 연남동",
        "district": "마포구",
        "neighborhood": "연남동",
        "business_name": "A필라테스",
        "branch": "연남점",
        "remaining_sessions": 18,
        "total_sessions": 40,
        "price": 900_000,
        "expires_on": "2027-03-31",
        "transfer_fee_known": True,
        "transfer_fee": 50_000,
    }
    payload.update(overrides)
    r = c.post("/api/market/listings", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def test_listing_wanted_filters_and_check_link_with_masking(market_env):
    a, b = _guest(), _guest()
    check = a.post("/api/check/analyze", json={"text": CONTRACT_WITH_PII})
    assert check.status_code == 201
    cid = check.json()["check_id"]
    share = a.post(f"/api/check/{cid}/share").json()

    made = _listing(
        a,
        share_token=share["token"],
        description="직거래 문의 010-9999-8888, 성명: 홍길동",
    )
    assert made["check"]["attached"] is True
    assert made["check"]["share_token"] == share["token"]
    assert made["check"]["summary"]["overall"] == "red"
    assert "010-9999-8888" not in made["description"]
    assert "홍길동" not in made["description"]
    assert made["price_per_session"] == 50_000
    assert made["days_left"] == 99  # 2026-12-22 → 2027-03-31

    # 필터 조회
    got = a.get(
        "/api/market/listings",
        params={
            "industry": "필라테스",
            "region": "마포",
            "district": "마포구",
            "neighborhood": "연남동",
            "has_check": True,
            "max_price": 1_000_000,
        },
    )
    assert got.status_code == 200
    assert got.json()["count"] == 1
    assert a.get("/api/market/listings", params={"min_price": 1_000_000}).json()["count"] == 0
    assert a.get("/api/market/listings", params={"industry": "요가"}).json()["count"] == 0

    # 다른 사용자 세션에서는 매물이 보이지 않는다
    assert b.get("/api/market/listings").json()["count"] == 0
    assert b.get("/api/market/matches").json()["count"] == 0
    assert b.get("/api/market/prices").json()["status"] == "insufficient_data"

    # 양수 희망 등록(별칭 gu/dong/budget 허용)
    w = a.post(
        "/api/market/wanted",
        json={
            "category": "필라테스",
            "region": "마포구 연남동",
            "gu": "마포구",
            "dong": "연남동",
            "budget": 1_000_000,
            "min_sessions": 10,
            "description": "연락처는 앱 밖에서 주고받아요",
        },
    )
    assert w.status_code == 201, w.text
    assert w.json()["max_budget"] == 1_000_000
    assert w.json()["budget"] == 1_000_000
    assert a.get("/api/market/wanted", params={"industry": "필라테스"}).json()["count"] == 1
    assert b.get("/api/market/wanted").json()["count"] == 0

    # 연락처 필드는 스키마가 거부한다
    bad = a.post(
        "/api/market/listings",
        json={
            "industry": "필라테스",
            "region": "마포구",
            "contact": "010-1234-5678",
        },
    )
    assert bad.status_code == 422


def test_matches_use_deterministic_score_and_hard_constraints(market_env):
    a = _guest()
    listing = _listing(
        a,
        expires_on="2027-02-01",  # as_of 2026-12-22 → 41일 남음 (>30)
        remaining_sessions=18,
        price=900_000,
    )
    wanted = a.post(
        "/api/market/wanted",
        json={
            "industry": "필라테스",
            "region": "마포구 연남동",
            "district": "마포구",
            "neighborhood": "연남동",
            "max_budget": 1_000_000,
            "min_remaining_sessions": 10,
            "min_days_left": 20,
        },
    ).json()
    r = a.get("/api/market/matches", params={"as_of": "2026-12-22"})
    assert r.status_code == 200, r.text
    m = r.json()["items"][0]
    assert m["listing_id"] == listing["listing_id"]
    assert m["wanted_id"] == wanted["wanted_id"]
    assert m["score"] == 100
    assert m["max_score"] == 100
    assert m["breakdown"] == {
        "industry": 30,
        "region": 25,
        "remaining_sessions": 15,
        "budget": 20,
        "expiry": 10,
    }
    assert len(m["reasons"]) == 4
    # 같은 조건이면 결과가 완전히 같다
    assert a.get("/api/market/matches", params={"as_of": "2026-12-22"}).json() == r.json()

    # 예산 초과·업종 불일치·잔여 부족·지역 불일치는 매칭하지 않는다
    for payload in (
        {"industry": "필라테스", "region": "마포구 연남동", "max_budget": 500_000},
        {"industry": "요가", "region": "마포구 연남동"},
        {"industry": "필라테스", "region": "마포구 연남동", "min_remaining_sessions": 20},
        {
            "industry": "필라테스",
            "region": "성동구 성수동",
            "district": "성동구",
            "neighborhood": "성수동",
        },
    ):
        assert a.post("/api/market/wanted", json=payload).status_code == 201
    matches = a.get("/api/market/matches", params={"as_of": "2026-12-22"}).json()
    assert matches["count"] == 1
    assert matches["items"][0]["wanted_id"] == wanted["wanted_id"]

    # 같은 구(다른 동)는 지역 15점으로 매칭된다
    same_gu = a.post(
        "/api/market/wanted",
        json={
            "industry": "필라테스",
            "region": "마포구 합정동",
            "district": "마포구",
            "neighborhood": "합정동",
        },
    ).json()
    got = a.get(
        "/api/market/matches",
        params={"wanted_id": same_gu["wanted_id"], "as_of": "2026-12-22"},
    ).json()
    assert got["count"] == 1
    assert got["items"][0]["score"] == 90  # 30 + 15(같은 구) + 15 + 20 + 10
    assert got["items"][0]["breakdown"]["region"] == 15


def test_prices_median_range_and_insufficient_data_when_zero_samples(market_env):
    a = _guest()
    empty = a.get("/api/market/prices", params={"industry": "필라테스", "region": "마포구"})
    assert empty.status_code == 200
    e = empty.json()
    assert e["status"] == "insufficient_data"
    assert e["sample_count"] == 0 and e["groups"] == []
    assert e["reason"] == "no_listing_samples"

    _listing(a, price=900_000, remaining_sessions=18)  # 회당 50,000
    _listing(a, price=600_000, remaining_sessions=10)  # 회당 60,000
    _listing(a, price=2_100_000, remaining_sessions=30)  # 회당 70,000
    _listing(a, industry="요가", price=400_000, remaining_sessions=10)  # 다른 업종(회당 40,000)
    # 가격·남은 횟수가 없는 매물은 시세 표본에서 제외(0으로 계산하지 않음)
    _listing(a, price=None, remaining_sessions=5)

    r = a.get("/api/market/prices", params={"industry": "필라테스", "region": "마포구"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["sample_count"] == 3
    g = body["groups"][0]
    assert g["sample_count"] == 3
    assert g["price_per_session"] == {
        "median": 60_000,
        "min": 50_000,
        "max": 70_000,
        "sample_count": 3,
    }
    assert g["asking_price"] == {
        "median": 900_000,
        "min": 600_000,
        "max": 2_100_000,
        "sample_count": 3,
    }
    assert g["median_price_per_session"] == 60_000
    assert g["range_price_per_session"] == {"min": 50_000, "max": 70_000}

    all_body = a.get("/api/market/prices").json()
    assert all_body["sample_count"] == 4
    assert {g["industry"] for g in all_body["groups"]} == {"필라테스", "요가"}
    none = a.get("/api/market/prices", params={"industry": "골프"}).json()
    assert none["status"] == "insufficient_data" and none["sample_count"] == 0
