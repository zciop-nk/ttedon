"""B14 제휴 표시 · B15 제휴 클릭·예약 기록 — 공개 노출·라벨 강제·중복 0·전환율."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.market.registry import MarketRegistry
from app.session import SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def partner_env(monkeypatch):
    """장터 저장소를 새로 만들어 테스트끼리 제휴 항목·이벤트가 섞이지 않게 한다."""
    old_sessions = app.state.sessions
    old_limiter = app.state.session_limiter
    old_market = getattr(app.state, "market_registry", None)
    app.state.sessions = SessionRegistry(FIX, ttl_s=3600, max_sessions=100, seed_fixtures=False)
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    registry = MarketRegistry()
    app.state.market_registry = registry
    monkeypatch.setattr(get_settings(), "usage_admin_token", "test-admin-token")
    try:
        yield registry
    finally:
        app.state.sessions = old_sessions
        app.state.session_limiter = old_limiter
        app.state.market_registry = old_market


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _offer(c: TestClient, *, hidden: bool = False, title: str = "필라테스 20회 체험권"):
    r = c.post(
        "/api/market/partner-offers",
        headers={"x-admin-token": "test-admin-token"},
        json={
            "vendor_name": "연남 필라테스",
            "title": title,
            "industry": "필라테스",
            "region": "마포구",
            "district": "마포구",
            "neighborhood": "연남동",
            "price": 500_000,
            "link": "https://partner.example.com/offer",
            "affiliate": True,
            "label": "제휴",
            "hidden": hidden,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_partner_offer_is_public_with_affiliate_label_and_disclosure(partner_env):
    owner, viewer = _guest(), _guest()
    offer = _offer(owner)
    assert offer["affiliate_label"] == "제휴" and offer["is_affiliate"] is True

    # 다른 사람(다른 세션)에게도 보이고 '제휴' 라벨이 강제로 붙는다
    listed = viewer.get("/api/market/partner-offers").json()
    assert listed["count"] == 1
    item = listed["items"][0]
    assert item["offer_id"] == offer["offer_id"]
    assert item["label"] == "제휴" and item["affiliate_label"] == "제휴"
    assert "제휴" in listed["disclosure"] and "수수료" in listed["disclosure"]
    assert listed["api_only"] is False

    # 숨김 항목은 다른 사람 목록에서 빠지고, 등록한 사람만 include_hidden으로 본다
    hidden = _offer(owner, hidden=True, title="숨김 체험권")
    assert viewer.get("/api/market/partner-offers").json()["count"] == 1
    own_all = owner.get("/api/market/partner-offers", params={"include_hidden": "true"}).json()
    assert {i["offer_id"] for i in own_all["items"]} == {offer["offer_id"], hidden["offer_id"]}


def test_partner_clicks_are_recorded_and_deduplicated_per_visitor_and_day(partner_env):
    owner, viewer = _guest(), _guest()
    offer = _offer(owner)
    url = f"/api/market/partner-offers/{offer['offer_id']}/clicks"

    first = viewer.post(url, json={"visitor_id": "v-1", "source": "market_partners"})
    assert first.status_code == 201, first.text
    assert first.json()["created"] is True and first.json()["event_type"] == "click"
    assert first.json()["affiliate_label"] == "제휴"

    twice = viewer.post(url, json={"visitor_id": "v-1", "source": "market_partners"})
    assert twice.status_code == 200 and twice.json()["duplicate"] is True
    another = viewer.post(url, json={"visitor_id": "v-2", "source": "market_partners"})
    assert another.status_code == 201 and another.json()["event_id"] != first.json()["event_id"]

    stats = viewer.get(f"/api/market/partner-offers/{offer['offer_id']}/stats").json()
    assert stats["clicks"] == 2 and stats["unique_click_visitors"] == 2
    assert stats["bookings"] == 0 and stats["conversion_rate"] == 0.0
    assert stats["last_click_at"] and "events" not in stats

    # 없는 제휴 항목은 404, 알 수 없는 필드는 422
    missing = viewer.post("/api/market/partner-offers/pof-nope/clicks", json={})
    assert missing.status_code == 404 and missing.json()["error"] == "partner_offer_not_found"
    bad = viewer.post(url, json={"visitor_id": "v-1", "phone": "010-1234-5678"})
    assert bad.status_code == 422


def test_partner_bookings_count_conversion_and_respect_idempotency(partner_env):
    owner, viewer = _guest(), _guest()
    offer = _offer(owner)
    oid = offer["offer_id"]
    viewer.post(f"/api/market/partner-offers/{oid}/clicks", json={"visitor_id": "v-1"})
    viewer.post(f"/api/market/partner-offers/{oid}/clicks", json={"visitor_id": "v-2"})

    book = f"/api/market/partner-offers/{oid}/bookings"
    first = viewer.post(
        book, json={"visitor_id": "v-1", "idempotency_key": "bk-1", "note": "토요일 오전 예약"}
    )
    assert first.status_code == 201, first.text
    assert first.json()["event_type"] == "booking" and first.json()["note"] == "토요일 오전 예약"
    again = viewer.post(book, json={"visitor_id": "v-1", "idempotency_key": "bk-1"})
    assert again.status_code == 200 and again.json()["duplicate"] is True
    second = viewer.post(book, json={"visitor_id": "v-2", "idempotency_key": "bk-2"})
    assert second.status_code == 201 and second.json()["event_id"] != first.json()["event_id"]

    stats = owner.get(f"/api/market/partner-offers/{oid}/stats").json()
    assert stats["clicks"] == 2 and stats["bookings"] == 2
    assert stats["conversion_rate"] == 1.0
    assert stats["last_booking_at"] is not None

    # 숨김 항목은 다른 사람이 클릭·예약을 남길 수 없다(404)
    hidden = _offer(owner, hidden=True)
    blocked = viewer.post(f"/api/market/partner-offers/{hidden['offer_id']}/clicks", json={})
    assert blocked.status_code == 404


def test_only_admin_can_register_partner_offer(partner_env, monkeypatch):
    guest = _guest()
    body = {"vendor_name": "가짜", "title": "t", "industry": "헬스", "region": "강남구", "price": 0}
    url = "/api/market/partner-offers"
    assert guest.post(url, json=body).status_code == 403
    assert guest.post(url, json=body, headers={"x-admin-token": "wrong"}).status_code == 403
    monkeypatch.setattr(get_settings(), "usage_admin_token", "")
    assert guest.post(url, json=body, headers={"x-admin-token": ""}).status_code == 503
    assert guest.get(url).json()["count"] == 0


def test_booking_note_stays_private_and_is_erased_with_my_data(partner_env):
    owner, booker, other = _guest(), _guest(), _guest()
    oid = _offer(owner)["offer_id"]
    book = f"/api/market/partner-offers/{oid}/bookings"
    key = {"visitor_id": "v-1", "idempotency_key": "bk-1"}
    mine = booker.post(book, json={**key, "note": "토요일 010-0000-0000"}).json()
    assert mine["note"].startswith("토요일") and "0000" not in mine["note"]
    assert "owner_id" not in mine

    assert "토요일" not in other.get(f"/api/market/partner-offers/{oid}/stats").text
    assert other.post(book, json=key).json()["note"] is None
    assert booker.post(book, json=key).json()["note"] == mine["note"]

    assert booker.delete("/api/session").status_code < 300
    [(_key, row)] = partner_env.list("market_partner_event")
    assert (row["note"], row["owner_id"], row["idempotency_key"]) == (None, None, None)
    assert row["visitor_id"] != "v-1"
    stats = other.get(f"/api/market/partner-offers/{oid}/stats").json()
    assert stats["bookings"] == 1  # 건수는 남는다
