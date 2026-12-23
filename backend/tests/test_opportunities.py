"""F12-03 거래 기회 · E09 기회 탐색 — GET /api/opportunities.

결정형 규칙으로 양도·환불·가격 기회를 먼저 찾고, 찾은 기회를 알림함에 한 번만 저장한다.
- 양도: 만료 60일 안 + 남은 횟수 3회 이상 → 남은 가치(계약 단가)·양도 화면 링크
- 환불: 기한 지난 이용권에 남은 횟수 · 환불 예정금이 남은 확인 건
- 가격: 목표 가격에 닿은 알림 · 시세 중앙값보다 20% 이상 싼 공개 매물(표본 3건 이상)
- 두 번 불러도 알림은 한 번만(결정형 ID) · notify=false면 알림을 만들지 않는다
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.session import COOKIE, SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"
AS_OF = "2027-01-01"


@pytest.fixture
def env():
    reg = SessionRegistry(FIX, ttl_s=3600, max_sessions=100, seed_fixtures=False)
    old = (
        app.state.sessions,
        app.state.session_limiter,
        getattr(app.state, "market_registry", None),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    from app.market.registry import MarketRegistry

    app.state.market_registry = MarketRegistry()
    try:
        yield reg
    finally:
        app.state.sessions, app.state.session_limiter, old_market = old
        app.state.market_registry = MarketRegistry() if old_market is None else old_market


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _pass(
    client: TestClient,
    pass_id: str,
    *,
    name: str = "T필라테스",
    product: str = "20회 이용권",
    total: int | None = 20,
    used: int | None = 5,
    price: int = 600_000,
    expires_on: str | None = None,
) -> dict:
    contract: dict = {
        "product_name": product,
        "total_sessions": total,
        "price": price,
        "signed_on": "2026-12-01",
    }
    if expires_on is not None:
        contract["expires_on"] = expires_on
    body = {
        "pass_id": pass_id,
        "business": {"business_id": f"biz-{pass_id}", "name": name, "branch": "역삼점"},
        "contract": contract,
        "payment": {"method": "bank_transfer", "amount": price, "paid_on": "2026-12-01"},
        "usage": {"used_sessions": used},
    }
    r = client.post("/api/passes", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _listing(client: TestClient, **over) -> dict:
    payload = {
        "industry": "헬스",
        "region": "강남구 역삼동",
        "district": "강남구",
        "neighborhood": "역삼동",
        "business_name": "H헬스",
        "branch": "역삼점",
        "remaining_sessions": 18,
        "total_sessions": 40,
        "price": 900_000,
        "transfer_fee_known": True,
        "transfer_fee": 50_000,
        "publish_consent": True,
    }
    payload.update(over)
    r = client.post("/api/market/listings", params={"as_of": AS_OF}, json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _opps(client: TestClient, **params) -> dict:
    r = client.get("/api/opportunities", params={"as_of": AS_OF, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_transfer_opportunity_and_single_notification(env):
    c = _guest()
    _pass(c, "pass-tr", used=5, total=20, price=600_000, expires_on="2027-01-10")  # 9일 남음
    _pass(c, "pass-far", used=5, total=20, expires_on="2027-06-30")  # 60일 밖
    _pass(c, "pass-few", used=19, total=20, expires_on="2027-01-05")  # 남은 1회

    body = _opps(c)
    assert body["counts"]["transfer"] == 1
    item = next(x for x in body["items"] if x["kind"] == "transfer")
    assert item["pass_id"] == "pass-tr"
    assert item["href"] == "/transfers?pass=pass-tr"
    assert item["priority"] == 1  # 14일 안
    assert item["amount"] == 450_000  # 600,000 ÷ 20 × 15
    assert "9일" in item["title"] and "15회" in item["title"]
    assert item["basis"]["remaining_sessions"] == 15 and item["basis"]["days_left"] == 9
    assert body["notified"] == 1

    # 알림함에 기회 알림이 한 번 들어간다
    notes = c.get("/api/notifications").json()["items"]
    opp = next(n for n in notes if n.get("code") == "OPP_TRANSFER")
    assert opp["target"]["route"] == "/transfers?pass=pass-tr"
    assert opp["route"] == "/transfers?pass=pass-tr"
    assert opp["action_label"] == "양도 기회 보기"
    assert opp["notification_id"] == f"ntf-{item['opportunity_id']}"

    # 다시 불러도 알림은 늘지 않는다
    before = len(c.get("/api/notifications").json()["items"])
    again = _opps(c)
    assert again["notified"] == 0 and again["notifications_existing"] >= 1
    assert len(c.get("/api/notifications").json()["items"]) == before

    # notify=false 면 알림을 만들지 않는다
    c2 = _guest()
    _pass(c2, "pass-tr2", used=5, total=20, expires_on="2027-01-10")
    quiet = _opps(c2, notify="false")
    assert quiet["notified"] == 0
    assert all(
        n.get("code") != "OPP_TRANSFER" for n in c2.get("/api/notifications").json()["items"]
    )
    assert quiet["counts"]["transfer"] == 1


def test_refund_opportunities_for_expired_pass_and_open_refund_check(env):
    c = _guest()
    _pass(c, "pass-exp", used=6, total=10, price=500_000, expires_on="2026-12-20")
    # 환불 확인 문서: 예상 300,000 · 받은 100,000 · 남은 200,000
    store = app.state.sessions.get(c.cookies.get(COOKIE))
    store.put_doc(
        "refund_check",
        "case-refund-1",
        {
            "case_id": "case-refund-1",
            "pass_id": "pass-exp",
            "expected_refund_on": "2027-01-15",
            "status": "partial",
            "created_at": datetime(2026, 12, 20, tzinfo=UTC).isoformat(),
            "updated_at": datetime(2026, 12, 22, tzinfo=UTC).isoformat(),
            "expected_refund_amount": 300_000,
            "received_amount": 100_000,
            "remaining_amount": 200_000,
        },
    )

    body = _opps(c)
    refunds = [x for x in body["items"] if x["kind"] == "refund"]
    assert body["counts"]["refund"] == 2

    check_item = next(x for x in refunds if x["case_id"] == "case-refund-1")
    assert check_item["amount"] == 200_000 and check_item["priority"] == 1
    assert check_item["href"] == "/cases/case-refund-1/refund"
    assert "200,000원" in check_item["title"]

    expired = next(x for x in refunds if x["pass_id"] == "pass-exp" and x["case_id"] is None)
    assert expired["amount"] == 200_000  # 500,000 ÷ 10 × 4
    assert expired["href"] == "/passes/pass-exp"
    assert expired["basis"]["days_past"] == 12
    assert "4회" in expired["title"]

    codes = {n.get("code") for n in c.get("/api/notifications").json()["items"]}
    assert "OPP_REFUND" in codes


def test_price_opportunities_for_cheap_listing_and_reached_alert(env):
    c = _guest()
    # 헬스 1회 가격: 50,000 × 3 + 싼 매물 30,000(40% 싸다)
    _listing(c, price=900_000, remaining_sessions=18)
    _listing(c, price=900_000, remaining_sessions=18)
    _listing(c, price=900_000, remaining_sessions=18)
    cheap = _listing(c, price=540_000, remaining_sessions=18)

    # 목표 가격 알림: 1회 60,000원 이하 → 지금 중앙값 50,000원이라 바로 도달
    buyer = _guest()
    alert = buyer.post(
        "/api/market/price-alerts",
        params={"as_of": AS_OF},
        json={
            "industry": "헬스",
            "region": "강남구 역삼동",
            "target_price": 60_000,
            "unit": "price_per_session",
            "direction": "below",
        },
    )
    assert alert.status_code == 201, alert.text

    # 판 사람에게는 자기 매물을 싸다고 권하지 않는다
    assert all(x["listing_id"] != cheap["listing_id"] for x in _opps(c)["items"])
    c = buyer
    body = _opps(c)
    prices = [x for x in body["items"] if x["kind"] == "price"]
    assert body["counts"]["price"] >= 2

    cheap_item = next(x for x in prices if x["listing_id"] == cheap["listing_id"])
    assert cheap_item["basis"]["rule"] == "listing_below_market_median"
    assert cheap_item["basis"]["discount_pct"] == 40.0
    assert cheap_item["href"] == f"/market/listings/{cheap['listing_id']}/detail"
    assert "40%" in cheap_item["title"]

    alert_item = next(x for x in prices if x["alert_id"] == alert.json()["alert_id"])
    assert alert_item["basis"]["rule"] == "price_alert_reached"
    assert alert_item["amount"] == 50_000
    assert alert_item["href"] == "/market/prices"
    # 가격 알림은 기존 evaluate_price_alerts가 만든 알림을 그대로 가리킨다
    assert alert_item["existing_notification_id"] == (
        f"ntf-market-price-alert-{alert.json()['alert_id']}"
    )
    notes = c.get("/api/notifications").json()["items"]
    codes = [n.get("code") for n in notes]
    assert "MARKET_PRICE_ALERT" in codes
    assert codes.count("OPP_PRICE") == 1  # 싼 매물 알림만 새로 생긴다


def test_opportunities_empty_state(env):
    c = _guest()
    body = _opps(c)
    assert body["count"] == 0 and body["items"] == []
    assert body["counts"] == {"refund": 0, "transfer": 0, "price": 0}
    assert body["rules"]["transfer"] and body["note"]


def _cheap_ids(client: TestClient) -> set[str]:
    return {x["listing_id"] for x in _opps(client)["items"] if x["listing_id"]}


def test_long_session_pass_or_expired_listing_is_not_called_cheap(env):
    seller, buyer = _guest(), _guest()
    for _ in range(3):
        _listing(seller, remaining_sessions=10, expires_on="2027-02-01")
    longer = _listing(seller, remaining_sessions=10, expires_on="2027-12-31")
    cheap = _listing(seller, remaining_sessions=10, price=500_000, expires_on="2027-02-01")
    assert _cheap_ids(buyer) == {cheap["listing_id"]}
    assert longer["listing_id"] not in _cheap_ids(buyer)

    # 등록한 뒤 기한이 지나면 싸도 권하지 않는다
    r = buyer.get("/api/opportunities", params={"as_of": "2027-02-02"})
    assert all(x["listing_id"] != cheap["listing_id"] for x in r.json()["items"])


def test_transfer_is_not_suggested_for_pass_with_open_problem(env):
    from app.schemas import Case, Decision, ReasonCode

    c = _guest()
    for pid in ("pass-closed", "pass-refund", "pass-fine"):
        _pass(c, pid, used=5, total=20, expires_on="2027-01-20")
    store = app.state.sessions.get(c.cookies.get(COOKIE))
    at = datetime(2026, 12, 22, tzinfo=UTC)
    store.cases["case-closed"] = Case(
        case_id="case-closed",
        pass_id="pass-closed",
        notice_id="notice-1",
        decision=Decision.ACTION,
        reasons=[ReasonCode.STATUS_CLOSED_NO_NOTICE],
        summary="조회상 폐업",
        created_at=at,
    )
    store.put_doc(
        "refund_check",
        "case-refund",
        {
            "case_id": "case-refund",
            "pass_id": "pass-refund",
            "expected_refund_on": "2027-01-15",
            "status": "partial",
            "created_at": at.isoformat(),
            "updated_at": at.isoformat(),
            "expected_refund_amount": 300_000,
            "received_amount": 100_000,
            "remaining_amount": 200_000,
        },
    )
    assert [x["pass_id"] for x in _opps(c)["items"] if x["kind"] == "transfer"] == ["pass-fine"]
