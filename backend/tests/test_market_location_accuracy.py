"""장터 내 위치 반경 검색(F06-03) · 매칭 정확도 기록(F06-04) — 결정형·무료 테스트.

- 위치는 소수 둘째 자리(~1km)로 반올림해 저장하고, 반경 검색은 하버사인 거리로 가까운 순.
- 매칭 쌍은 결정형 키로 1건만 기록되고, 결과(관심·아니오·합의)는 정확도 집계에만 쓴다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.market import service as market_service
from app.market.registry import LISTING, MATCH_LOG, MarketRegistry
from app.session import PgSessionRegistry, SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"
# 서울 금천구청 부근 / 시청 부근 (약 10.6km 차이)
NEAR = {"lat": 37.45691, "lng": 126.89563}
FAR = {"lat": 37.56653, "lng": 126.97801}
BASE = {
    "industry": "헬스",
    "region": "서울 금천구",
    "district": "금천구",
    "remaining_sessions": 20,
    "price": 400_000,
    "expires_on": "2027-03-31",
    "publish_consent": True,
}


@pytest.fixture(params=["memory", "postgres"])
def market(request):
    pool = request.getfixturevalue("pg_pool") if request.param == "postgres" else None
    kwargs = {"ttl_s": 3600, "max_sessions": 50, "seed_fixtures": False}
    st = app.state
    old = st.sessions, st.session_limiter, st.market_registry
    st.sessions = PgSessionRegistry(pool, FIX, **kwargs) if pool else SessionRegistry(FIX, **kwargs)
    st.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    st.market_registry = MarketRegistry(pool)
    st.market_registry.clear()
    try:
        yield st.market_registry
    finally:
        st.sessions, st.session_limiter, st.market_registry = old


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _ok(response, status: int = 200) -> dict:
    assert response.status_code == status, response.text
    return response.json()


def _listing(c: TestClient, **over) -> dict:
    return _ok(c.post("/api/market/listings", json={**BASE, **over}), 201)


def _wanted(c: TestClient, **over) -> dict:
    body = {
        "industry": "헬스",
        "region": "서울 금천구",
        "max_budget": 500_000,
        "min_remaining_sessions": 10,
        "match_consent": True,
    }
    return _ok(c.post("/api/market/wanted", json={**body, **over}), 201)


# ---------------------------------------------------------------- F06-03


def test_listing_location_is_rounded_and_radius_search_returns_nearest_first(market):
    seller = _guest()
    near = _listing(seller, business_name="가까운 헬스", **NEAR)
    far = _listing(seller, business_name="먼 헬스", **FAR)
    no_loc = _listing(seller, business_name="위치 없는 헬스")

    # 응답·저장 모두 소수 둘째 자리(~1km) 대략 위치만 남는다
    assert near["approx_lat"] == 37.46 and near["approx_lng"] == 126.9
    assert near["location_precision"] == "approx_0.01deg"
    stored = market.get(LISTING, near["listing_id"])
    assert stored["approx_lat"] == 37.46 and "37.45691" not in str(stored)
    assert no_loc["approx_lat"] is None and no_loc["location_precision"] is None

    # 반경 3km: 가까운 매물만, 위치 없는 매물은 빠진다
    close = _ok(
        seller.get("/api/market/listings", params={"lat": 37.457, "lng": 126.895, "radius_km": 3})
    )
    assert close["location_filtered"] is True
    assert close["without_location_count"] == 1
    assert close["location"]["radius_km"] == 3.0
    assert [i["listing_id"] for i in close["items"]] == [near["listing_id"]]
    assert close["items"][0]["distance_km"] <= 1.0  # ~1km 격자 반올림 오차 포함
    assert "1km" in close["location_note"]

    # 반경 15km: 둘 다, 가까운 순으로
    wide = _ok(
        seller.get("/api/market/listings", params={"lat": 37.457, "lng": 126.895, "radius_km": 15})
    )
    assert [i["listing_id"] for i in wide["items"]] == [near["listing_id"], far["listing_id"]]
    assert wide["items"][1]["distance_km"] > wide["items"][0]["distance_km"]
    assert no_loc["listing_id"] not in [i["listing_id"] for i in wide["items"]]

    # 위치를 안 주면 기존 지역·업종 거르기 그대로(위치 없는 매물도 보인다)
    plain = _ok(seller.get("/api/market/listings", params={"region": "금천구"}))
    assert plain["location_filtered"] is False
    assert plain["count"] == 3 and all("distance_km" not in i for i in plain["items"])


def test_radius_search_rejects_half_or_bad_location(market):
    seller = _guest()
    _listing(seller, **NEAR)
    half = seller.post("/api/market/listings", json={**BASE, "lat": 37.45})
    assert half.status_code == 422 and half.json()["error"] == "invalid_location"
    assert (
        seller.get("/api/market/listings", params={"lat": 37.45}).json()["error"]
        == "invalid_location"
    )
    assert (
        seller.get("/api/market/listings", params={"radius_km": 3}).json()["error"]
        == "invalid_location"
    )
    assert (
        seller.get(
            "/api/market/listings", params={"lat": 37.45, "lng": 126.9, "radius_km": 0}
        ).status_code
        == 422
    )
    assert (
        seller.get(
            "/api/market/listings", params={"lat": 37.45, "lng": 126.9, "radius_km": 51}
        ).status_code
        == 422
    )


# ---------------------------------------------------------------- F06-04


def test_match_is_logged_once_and_feedback_records_outcome(market):
    seller, buyer, outsider = _guest(), _guest(), _guest()
    listing = _listing(seller, business_name="헬스 매물")
    wanted = _wanted(buyer)
    pair = {"listing_id": listing["listing_id"], "wanted_id": wanted["wanted_id"]}

    matches = _ok(buyer.get("/api/market/matches"))
    assert matches["count"] == 1 and matches["items"][0]["score"] > 0
    # 다시 조회해도 같은 쌍은 1건으로만 기록된다(결정형 키)
    _ok(buyer.get("/api/market/matches"))
    _ok(seller.get("/api/market/matches"))
    key = f"{listing['listing_id']}|{wanted['wanted_id']}"
    row = market.get(MATCH_LOG, key)
    assert row["recorded_count"] >= 1 and row["outcome"] is None
    assert "가까운" not in str(row) and "헬스 매물" not in str(row)  # 매칭 기록에 내용·연락처 없음

    before = _ok(buyer.get("/api/market/matches/accuracy"))
    assert before["total_matches"] == 1 and before["decided"] == 0 and before["unrated"] == 1
    assert before["positive_rate"] is None and before["sample_sufficient"] is False

    # 제삼자·당사자가 아닌 사람은 결과를 기록할 수 없다
    denied = outsider.post("/api/market/matches/feedback", json={**pair, "outcome": "interested"})
    assert denied.status_code == 404 and denied.json()["error"] == "match_not_found"
    # 잘못된 결과 값은 422
    assert (
        buyer.post("/api/market/matches/feedback", json={**pair, "outcome": "maybe"}).status_code
        == 422
    )

    fb = _ok(
        buyer.post("/api/market/matches/feedback", json={**pair, "outcome": "interested"}),
        200,
    )
    assert fb["outcome"] == "interested" and fb["outcome_source"] == "user_feedback"
    row = market.get(MATCH_LOG, key)
    assert row["outcome"] == "interested" and row["decided_by_identity"]
    after = _ok(buyer.get("/api/market/matches/accuracy"))
    assert after["decided"] == 1 and after["outcomes"]["interested"] == 1
    assert after["positive_rate"] is None  # 표본 5건 미만이면 비율은 내지 않는다

    # 동의를 닫으면 그 쌍의 결과는 더 기록할 수 없다
    _ok(seller.post(f"/api/market/listings/{listing['listing_id']}/close"))
    closed = buyer.post("/api/market/matches/feedback", json={**pair, "outcome": "not_interested"})
    assert closed.status_code in (404, 409)


def test_agreed_negotiation_marks_deal_agreed_in_match_log(market):
    seller, buyer = _guest(), _guest()
    listing = _listing(seller, business_name="합의될 매물")
    wanted = _wanted(buyer)
    pair = {"listing_id": listing["listing_id"], "wanted_id": wanted["wanted_id"]}
    assert _ok(buyer.get("/api/market/matches"))["count"] == 1

    aid = _ok(
        buyer.post(f"/api/market/listings/{listing['listing_id']}/applications", json={}), 201
    )["application_id"]
    _ok(seller.post(f"/api/market/applications/{aid}/accept"))
    start = {
        "listing_id": listing["listing_id"],
        "application_id": aid,
        "wanted_id": wanted["wanted_id"],
    }
    nid = _ok(buyer.post("/api/market/negotiations", json=start), 201)["negotiation_id"]
    approve = f"/api/market/negotiations/{nid}/approve"
    one = _ok(buyer.post(approve, json={"approve": True, "consent": True}))
    assert one["is_final"] is False
    assert market.get(MATCH_LOG, f"{pair['listing_id']}|{pair['wanted_id']}")["outcome"] is None
    done = _ok(seller.post(approve, json={"approve": True, "consent": True}))
    assert done["is_final"] is True

    row = market.get(MATCH_LOG, f"{pair['listing_id']}|{pair['wanted_id']}")
    assert row["outcome"] == "deal_agreed" and row["outcome_source"] == "negotiation_agreed"
    acc = _ok(buyer.get("/api/market/matches/accuracy"))
    assert acc["outcomes"]["deal_agreed"] == 1 and acc["decided"] == 1


def test_accuracy_summary_reports_rates_only_with_enough_samples(market):
    c = _guest()
    rows = [
        ("a", 90, "deal_agreed"),
        ("b", 85, "interested"),
        ("c", 80, "interested"),
        ("d", 70, "not_interested"),
        ("e", 60, "not_interested"),
    ]
    for tag, score, outcome in rows:
        market.put(
            MATCH_LOG,
            f"lst-{tag}|wnt-{tag}",
            {
                "match_id": f"lst-{tag}|wnt-{tag}",
                "listing_id": f"lst-{tag}",
                "wanted_id": f"wnt-{tag}",
                "score": score,
                "outcome": outcome,
                "outcome_source": "user_feedback",
                "recorded_count": 1,
            },
        )
    acc = _ok(c.get("/api/market/matches/accuracy"))
    assert acc["total_matches"] == 5 and acc["decided"] == 5 and acc["unrated"] == 0
    assert acc["outcomes"] == {"interested": 2, "not_interested": 2, "deal_agreed": 1}
    assert acc["positive_rate"] == 0.6 and acc["deal_rate"] == 0.2
    assert acc["sample_sufficient"] is True
    assert acc["average_score"] == 77.0
    assert "user:" not in str(acc) and "guest:" not in str(acc)


def test_deleting_session_removes_its_match_log(market):
    seller = _guest()
    listing = _listing(seller)
    buyer = _guest()
    wanted = _wanted(buyer)
    _ok(buyer.get("/api/market/matches"))
    key = f"{listing['listing_id']}|{wanted['wanted_id']}"
    assert market.get(MATCH_LOG, key) is not None
    assert buyer.delete("/api/session").status_code == 204
    assert market.get(MATCH_LOG, key) is None


def test_record_match_outcome_by_ids_ignores_unknown_pair(market):
    """존재하지 않는 매칭 쌍은 기록하지 않는다(서비스 함수 단위 확인)."""
    from app.market.registry import MarketStore

    sessions = app.state.sessions
    sid, sess_store = sessions.create()
    mstore = MarketStore(market, sessions, sid, sess_store)
    assert (
        market_service.record_match_outcome_by_ids(
            mstore, "lst-none", "wnt-none", outcome="deal_agreed", source="test"
        )
        is None
    )
