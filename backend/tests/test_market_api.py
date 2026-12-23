"""Track C: 양도·양수 장터·역방향 매칭·지역 시세 기반(사용자 격리·마스킹·결정형).

P0/P1 보강: 매물 기본 draft(비공개) + 명시적 공개 동의 후 active, 양측 동의 전 매칭 비노출,
역방향 매칭 알림(멱등), 희망가·정가·실거래가 구분, 회당·월당 단가와 계산 근거, KST 자정 경계.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.check.store import CheckRegistry
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry
from app.v15.common import KST

FIX = Path(__file__).parent / "fixtures"
AS_OF = "2026-12-22"
AS_OF_DATE = date(2026, 12, 22)
EXPIRES_ON = date(2027, 3, 31)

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
    old_cache = getattr(app.state, "guest_check_cache", None)
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=100, window_s=600)
    app.state.check_registry = CheckRegistry()
    app.state.guest_check_cache = None
    try:
        yield reg
    finally:
        app.state.sessions, app.state.session_limiter = old_sessions, old_lim
        if old_registry is None:
            app.state.check_registry = CheckRegistry()
        else:
            app.state.check_registry = old_registry
        app.state.guest_check_cache = old_cache


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _listing_payload(**overrides) -> dict:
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
        "publish_consent": True,  # 명시적 공개 동의
    }
    payload.update(overrides)
    return payload


def _listing(c: TestClient, as_of: str | None = AS_OF, **overrides) -> dict:
    params = {"as_of": as_of} if as_of else None
    r = c.post("/api/market/listings", params=params, json=_listing_payload(**overrides))
    assert r.status_code == 201, r.text
    return r.json()


def _wanted(c: TestClient, as_of: str | None = AS_OF, **overrides) -> dict:
    payload = {
        "industry": "필라테스",
        "region": "마포구 연남동",
        "district": "마포구",
        "neighborhood": "연남동",
        "max_budget": 1_000_000,
        "min_remaining_sessions": 10,
        "match_consent": True,
    }
    payload.update(overrides)
    params = {"as_of": as_of} if as_of else None
    r = c.post("/api/market/wanted", params=params, json=payload)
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
    # QA: 하드코딩 99 대신 고정 기준일(as_of)로 상대 계산 — 자정 경계와 무관하게 결정적
    expected_days = (EXPIRES_ON - AS_OF_DATE).days
    assert made["days_left"] == expected_days
    assert made["price_per_month"] == round(900_000 / (expected_days / 30))
    assert made["price_basis"]["formula_per_session"] == "asking_price / remaining_sessions"
    assert made["price_basis"]["formula_per_month"] == "asking_price / (days_left / 30)"
    assert made["price_basis"]["as_of"] == AS_OF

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

    # 공개에 동의한 매물은 다른 사용자에게도 보인다. 점검 원본 번호는 올린 사람만 본다
    seen = b.get("/api/market/listings").json()
    assert seen["count"] == 1
    assert seen["items"][0]["is_mine"] is False and made["is_mine"] is True
    assert "check_id" not in seen["items"][0]["check"] and made["check"]["check_id"] == cid
    # 내 매물도 희망도 없으면 매칭은 없다
    assert b.get("/api/market/matches").json()["count"] == 0
    assert b.get("/api/market/prices").json()["sample_count"] == 1

    # 양수 희망 등록(별칭 gu/dong/budget 허용, 매칭 동의 포함)
    w = a.post(
        "/api/market/wanted",
        params={"as_of": AS_OF},
        json={
            "category": "필라테스",
            "region": "마포구 연남동",
            "gu": "마포구",
            "dong": "연남동",
            "budget": 1_000_000,
            "min_sessions": 10,
            "match_consent": True,
            "description": "연락처는 앱 밖에서 주고받아요",
        },
    )
    assert w.status_code == 201, w.text
    assert w.json()["max_budget"] == 1_000_000
    assert w.json()["budget"] == 1_000_000
    assert a.get("/api/market/wanted", params={"industry": "필라테스"}).json()["count"] == 1
    assert b.get("/api/market/wanted").json()["items"][0]["is_mine"] is False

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


def test_listing_default_draft_and_explicit_consent_publish_flow(market_env):
    a = _guest()
    # 동의 없이 등록 → 기본 비공개(draft). 공개 목록·매칭·시세에 나오지 않는다
    draft = a.post("/api/market/listings", json=_listing_payload(publish_consent=False))
    assert draft.status_code == 201, draft.text
    d = draft.json()
    assert d["status"] == "draft" and d["is_public"] is False and d["publish_consent"] is False
    assert a.get("/api/market/listings").json()["count"] == 0
    assert a.get("/api/market/listings", params={"status": "draft"}).json()["count"] == 1

    # status=active를 동의 없이 보내면 422 consent_required
    bad = a.post(
        "/api/market/listings",
        json=_listing_payload(publish_consent=False, status="active"),
    )
    assert bad.status_code == 422 and bad.json()["error"] == "consent_required"

    # 동의 없는 publish(빈 본문/false)는 422 consent_required — 공개되지 않는다
    lid = d["listing_id"]
    for payload in (None, {}, {"consent": False}):
        no = a.post(
            f"/api/market/listings/{lid}/publish",
            params={"as_of": AS_OF},
            json=payload,
        )
        assert no.status_code == 422 and no.json()["error"] == "consent_required"
    assert a.get("/api/market/listings").json()["count"] == 0

    # 명시적 동의 → active(공개) 전환, consent·published_at 기록
    pub = a.post(
        f"/api/market/listings/{lid}/publish",
        params={"as_of": AS_OF},
        json={"consent": True},
    )
    assert pub.status_code == 200, pub.text
    pb = pub.json()
    assert pb["status"] == "active" and pb["is_public"] is True
    assert pb["publish_consent"] is True and pb["consent_given_at"] and pb["published_at"]
    assert pb["published"] is True
    assert a.get("/api/market/listings").json()["count"] == 1

    # 없는 매물은 404
    assert (
        a.post("/api/market/listings/lst-none/publish", json={"consent": True}).status_code == 404
    )

    # 양수 희망은 내 목록에 보이지만 매칭 동의 전에는 남에게 보이거나 매칭되지 않는다
    buyer = _guest()
    w = buyer.post(
        "/api/market/wanted",
        params={"as_of": AS_OF},
        json={
            "industry": "필라테스",
            "region": "마포구 연남동",
            "district": "마포구",
            "neighborhood": "연남동",
            "max_budget": 1_000_000,
            "min_remaining_sessions": 10,
        },
    ).json()
    assert w["status"] == "active" and w["match_consent"] is False
    assert buyer.get("/api/market/wanted").json()["count"] == 1
    assert a.get("/api/market/wanted").json()["count"] == 0
    assert a.get("/api/market/matches", params={"as_of": AS_OF}).json()["count"] == 0
    bad_w = buyer.post(f"/api/market/wanted/{w['wanted_id']}/publish", json={"consent": False})
    assert bad_w.status_code == 422 and bad_w.json()["error"] == "consent_required"

    # 양쪽 동의 완료 → 매칭 성립 + 역방향 매칭 알림 생성(멱등)
    pw = buyer.post(
        f"/api/market/wanted/{w['wanted_id']}/publish",
        params={"as_of": AS_OF},
        json={"consent": True},
    )
    assert pw.status_code == 200 and pw.json()["status"] == "active"
    matches = a.get("/api/market/matches", params={"as_of": AS_OF}).json()
    assert matches["count"] == 1
    assert matches["items"][0]["consent"]["both_consented"] is True
    assert matches["items"][0]["listing_id"] == lid

    notes = a.get("/api/notifications").json()["items"]
    match_notes = [n for n in notes if n["code"] == "MARKET_MATCH"]
    assert len(match_notes) == 1
    assert match_notes[0]["notification_id"] == f"ntf-market-match-{lid}-{w['wanted_id']}"
    assert match_notes[0]["target"]["type"] == "market_match"
    # 알림에는 상대 설명·연락처가 없다
    assert "010-" not in match_notes[0]["body"] and "성명" not in match_notes[0]["body"]

    # 희망을 올린 사람에게도 같은 알림이 한 번 간다
    buyer_notes = buyer.get("/api/notifications").json()["items"]
    assert [n["code"] for n in buyer_notes].count("MARKET_MATCH") == 1

    # 매칭·publish를 반복해도 알림은 중복 생성되지 않는다 (결정형 멱등키)
    again = a.get("/api/market/matches", params={"as_of": AS_OF}).json()
    assert again["match_notifications"]["created"] == 0
    assert again["match_notifications"]["existing"] == 1
    assert (
        len([n for n in a.get("/api/notifications").json()["items"] if n["code"] == "MARKET_MATCH"])
        == 1
    )


def test_matches_use_deterministic_score_and_hard_constraints(market_env):
    a, buyer = _guest(), _guest()
    listing = _listing(
        a,
        expires_on="2027-02-01",  # as_of 2026-12-22 → 41일 남음 (>30)
        remaining_sessions=18,
        price=900_000,
    )
    wanted = _wanted(
        buyer,
        min_days_left=20,
    )
    r = a.get("/api/market/matches", params={"as_of": AS_OF})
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
    assert a.get("/api/market/matches", params={"as_of": AS_OF}).json() == r.json()

    # 예산 초과·업종 불일치·잔여 부족·지역 불일치는 매칭하지 않는다
    for payload in (
        {"max_budget": 500_000},
        {"industry": "요가"},
        {"min_remaining_sessions": 20},
        {
            "region": "성동구 성수동",
            "district": "성동구",
            "neighborhood": "성수동",
        },
    ):
        assert _wanted(buyer, **payload)["wanted_id"]
    matches = a.get("/api/market/matches", params={"as_of": AS_OF}).json()
    assert matches["count"] == 1
    assert matches["items"][0]["wanted_id"] == wanted["wanted_id"]

    # 같은 구(다른 동)는 지역 15점으로 매칭된다
    same_gu = _wanted(
        buyer,
        region="마포구 합정동",
        district="마포구",
        neighborhood="합정동",
    )
    got = a.get(
        "/api/market/matches",
        params={"wanted_id": same_gu["wanted_id"], "as_of": AS_OF},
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
    # 닫힌 매물은 시세 표본에서 뺀다 (같은 세션의 비공개 draft는 집계 표본에 포함)
    _listing(a, price=500_000, remaining_sessions=10, status="closed")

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
    # 월당 단가 필드 + 계산 근거
    assert g["price_per_month"]["sample_count"] == 3
    assert g["median_price_per_month"] == g["price_per_month"]["median"]
    assert g["calculation_basis"]["formula_per_month"] == "asking_price / (days_left / 30)"
    assert g["calculation_basis"]["formula_per_session"] == "asking_price / remaining_sessions"
    # 실거래가(actual)는 별도 통계 칸으로 두되 희망가 통계에 합산하지 않는다
    assert g["actual_price"]["sample_count"] == 0
    assert g["actual_price"]["median"] is None
    assert "실거래" not in body["note"]

    all_body = a.get("/api/market/prices").json()
    assert all_body["sample_count"] == 4
    assert {g["industry"] for g in all_body["groups"]} == {"필라테스", "요가"}
    none = a.get("/api/market/prices", params={"industry": "골프"}).json()
    assert none["status"] == "insufficient_data" and none["sample_count"] == 0


def test_price_fields_asking_original_actual_are_separated(market_env):
    a = _guest()
    made = _listing(a, price=900_000, original_price=1_200_000, actual_price=850_000)
    assert made["asking_price"] == 900_000
    assert made["original_price"] == 1_200_000
    assert made["actual_price"] == 850_000
    assert made["price_fields"] == {
        "asking_price": 900_000,
        "original_price": 1_200_000,
        "actual_price": 850_000,
    }
    # 실거래 별칭도 받는다
    alias = _listing(a, price=500_000, sold_price=480_000)
    assert alias["actual_price"] == 480_000

    r = a.get("/api/market/prices", params={"as_of": AS_OF}).json()
    g = r["groups"][0]
    assert g["actual_price"]["sample_count"] == 2
    assert g["actual_price"]["median"] == 665_000  # (850,000 + 480,000) / 2
    # 희망가 통계에는 실거래가를 합산하지 않는다
    assert g["asking_price"]["sample_count"] == 2
    assert g["asking_price"]["min"] == 500_000 and g["asking_price"]["max"] == 900_000


def test_days_left_switches_at_kst_midnight_boundary(monkeypatch, market_env):
    """KST 자정 경계: 23:59:59 KST는 그날, 00:00:00 KST는 다음 날 기준으로 남은 일수가 줄어든다."""
    from app.market import service as market_service

    a = _guest()
    base = _listing_payload(publish_consent=True, expires_on="2027-03-31")

    def at(moment: datetime) -> dict:
        monkeypatch.setattr(market_service, "now_kst", lambda: moment.astimezone(KST))
        r = a.post("/api/market/listings", json=base)
        assert r.status_code == 201, r.text
        return r.json()

    before = at(datetime(2026, 12, 22, 23, 59, 59, tzinfo=KST))
    after = at(datetime(2026, 12, 23, 0, 0, 0, tzinfo=KST))
    day1 = (EXPIRES_ON - date(2026, 12, 22)).days
    day2 = (EXPIRES_ON - date(2026, 12, 23)).days
    assert before["days_left"] == day1 and before["price_basis"]["as_of"] == "2026-12-22"
    assert after["days_left"] == day2 and after["price_basis"]["as_of"] == "2026-12-23"
    # 같은 순간의 UTC(2026-12-22 15:00 UTC)도 KST 날짜(12-23)로 계산돼야 한다
    utc_moment = datetime(2026, 12, 22, 15, 0, 0, tzinfo=UTC)
    same = at(utc_moment)
    assert same["days_left"] == day2 and same["price_basis"]["as_of"] == "2026-12-23"
    assert utc_moment.astimezone(KST).date() == date(2026, 12, 23)
    assert utc_moment.astimezone(KST) - datetime(2026, 12, 22, 23, 59, 59, tzinfo=KST) == (
        timedelta(seconds=1)
    )
    # 월당 단가도 기준일이 바뀌면 함께 바뀐다
    assert before["price_per_month"] == round(900_000 / (day1 / 30))
    assert after["price_per_month"] == round(900_000 / (day2 / 30))
