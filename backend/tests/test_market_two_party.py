"""장터 두 사람 거래: 공개 범위·역할 권한·동시 승인·계정 정리.

서로 다른 세션(판매자·구매자·제삼자)으로 실제 API를 호출한다. 같은 규칙을 메모리 저장소와
(TEST_DATABASE_URL이 있으면) Postgres에서 모두 확인한다. 유료 호출 0건.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.models import OAuthIdentity
from app.main import app
from app.market.registry import LISTING, MarketRegistry
from app.session import COOKIE, PgSessionRegistry, SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"
NEW_LISTING = {
    "industry": "헬스",
    "region": "서울 금천구",
    "remaining_sessions": 20,
    "price": 400_000,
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


def _error(response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]


def _publish(seller: TestClient, **over) -> str:
    made = _ok(seller.post("/api/market/listings", json={**NEW_LISTING, **over}), 201)
    return made["listing_id"]


def _apply(buyer: TestClient, lid: str, **body) -> str:
    made = _ok(buyer.post(f"/api/market/listings/{lid}/applications", json=body), 201)
    return made["application_id"]


def _deal() -> tuple[TestClient, TestClient, str, str, str]:
    seller, buyer = _guest(), _guest()
    lid = _publish(seller)
    aid = _apply(buyer, lid)
    chat = _ok(seller.post(f"/api/market/applications/{aid}/accept"))["chat"]
    return seller, buyer, lid, aid, chat["chat_id"]


def _codes(c: TestClient) -> list[str]:
    return [n["code"] for n in _ok(c.get("/api/notifications"))["items"]]


def test_only_consented_rows_are_public_and_only_owner_can_change(market):
    seller, other = _guest(), _guest()
    draft = _publish(seller, publish_consent=False)
    assert _ok(other.get("/api/market/listings", params={"status": "all"}))["count"] == 0
    assert (
        other.post(f"/api/market/listings/{draft}/publish", json={"consent": True}).status_code
        == 404
    )

    _ok(seller.post(f"/api/market/listings/{draft}/publish", json={"consent": True}))
    assert _ok(other.get("/api/market/listings"))["count"] == 1
    for action, body in (("publish", {"consent": True}), ("close", None)):
        denied = other.post(f"/api/market/listings/{draft}/{action}", json=body)
        assert _error(denied) == (403, "not_owner")

    # 올린 사람이 공개를 멈추면 바로 사라진다
    assert _ok(seller.post(f"/api/market/listings/{draft}/close"))["is_public"] is False
    assert _ok(other.get("/api/market/listings", params={"status": "all"}))["count"] == 0


def test_public_fields_reject_contacts_before_saving(market):
    seller = _guest()
    for bad in (
        {"business_name": "문의 010-1234-5678"},
        {"branch": "카톡 아이디 hong123"},
        {"description": "공일공 일이삼사 오육칠팔로 연락 주세요"},
    ):
        assert seller.post("/api/market/listings", json={**NEW_LISTING, **bad}).status_code == 422
    assert _ok(seller.get("/api/market/listings", params={"status": "all"}))["count"] == 0
    lid = _publish(seller)
    hidden = _guest().post(
        f"/api/market/listings/{lid}/applications", json={"message": "카톡 아이디 hong123"}
    )
    assert _error(hidden) == (422, "masking_failed")


def test_application_reaches_seller_and_only_seller_decides(market):
    seller, buyer, outsider = _guest(), _guest(), _guest()
    lid = _publish(seller)
    assert _error(seller.post(f"/api/market/listings/{lid}/applications")) == (409, "own_listing")
    aid = _apply(buyer, lid, message="평일 저녁에 만날 수 있어요")
    # 다른 구매자의 신청은 서로 막지 않는다
    _apply(outsider, lid)

    got = _ok(seller.get("/api/market/applications"))["items"]
    assert len(got) == 2 and {a["my_role"] for a in got} == {"seller"}
    mine = _ok(buyer.get("/api/market/applications"))["items"]
    assert [a["application_id"] for a in mine] == [aid] and mine[0]["my_role"] == "buyer"
    assert "MARKET_APPLICATION" in _codes(seller)

    assert _error(buyer.post(f"/api/market/applications/{aid}/accept")) == (403, "seller_only")
    assert outsider.post(f"/api/market/applications/{aid}/accept").status_code == 404
    _ok(seller.post(f"/api/market/applications/{aid}/accept"))
    assert _ok(seller.post(f"/api/market/applications/{aid}/accept"))["idempotent"] is True
    assert "MARKET_APPLICATION" in _codes(buyer)


def test_chat_is_private_and_sender_cannot_be_forged(market):
    seller, buyer, _lid, _aid, chat = _deal()
    url = f"/api/market/chats/{chat}/messages"
    _ok(buyer.post(url, json={"body": "주말에 센터에서 볼까요?"}), 201)
    _ok(seller.post(url, json={"body": "토요일 좋아요"}), 201)
    forged = buyer.post(url, json={"body": "제가 판매자예요", "sender": "seller"})
    assert _error(forged) == (403, "party_mismatch")

    seen = _ok(seller.get(url))
    assert [(m["sender"], m["is_mine"]) for m in seen["items"]] == [
        ("buyer", False),
        ("seller", True),
    ]
    outsider = _guest()
    assert outsider.get(url).status_code == 404
    assert outsider.post(url, json={"body": "안녕하세요"}).status_code == 404

    _ok(buyer.post(f"/api/market/chats/{chat}/block"))
    assert _error(seller.post(url, json={"body": "여보세요"})) == (409, "chat_blocked")
    assert _ok(seller.get(url))["chat"]["blocked_by_me"] is False


def test_one_person_cannot_approve_or_confirm_for_both(market):
    seller, buyer, lid, aid, _chat = _deal()
    start = {"listing_id": lid, "application_id": aid, "buyer_max_budget": 350_000}
    assert _error(seller.post("/api/market/negotiations", json=start)) == (403, "buyer_only")
    nid = _ok(buyer.post("/api/market/negotiations", json=start), 201)["negotiation_id"]
    again = buyer.post("/api/market/negotiations", json=start)
    assert _error(again) == (409, "negotiation_exists")

    approve = f"/api/market/negotiations/{nid}/approve"
    one = _ok(buyer.post(approve, json={"approve": True, "consent": True}))
    assert one["is_final"] is False
    fake = buyer.post(approve, json={"party": "seller", "approve": True, "consent": True})
    assert _error(fake) == (403, "party_mismatch")
    assert _ok(buyer.post(approve, json={}))["is_final"] is False
    done = _ok(seller.post(approve, json={"approve": True, "consent": True}))
    assert done["is_final"] is True and done["agreed_price"] == one["agreement"]["proposed_price"]

    hand = {"listing_id": lid, "application_id": aid}
    hid = _ok(seller.post("/api/market/handover", json=hand), 201)["handover_id"]
    # 구매자가 따로 열어도 같은 기록이다
    assert _ok(buyer.post("/api/market/handover", json=hand), 201)["handover_id"] == hid
    confirm = f"/api/market/handover/{hid}/confirm"
    fake = seller.post(confirm, json={"party": "buyer", "consent": True})
    assert _error(fake) == (403, "party_mismatch")
    assert _ok(seller.post(confirm, json={}))["waiting_for"] == ["buyer"]
    assert _ok(buyer.post(confirm, json={}))["completed"] is True
    # 끝난 매물은 장터에서 내려가고 당사자만 계속 볼 수 있다
    everything = {"status": "all"}
    assert _ok(_guest().get("/api/market/listings", params=everything))["count"] == 0
    assert _ok(buyer.get("/api/market/listings", params=everything))["count"] == 1


def test_deals_need_an_accepted_application(market):
    seller, buyer = _guest(), _guest()
    lid = _publish(seller)
    for path in ("negotiations", "handover"):
        assert _error(buyer.post(f"/api/market/{path}", json={"listing_id": lid})) == (
            409,
            "application_required",
        )


def test_approval_rechecks_listing_and_other_agreements(market):
    seller, first, second = _guest(), _guest(), _guest()
    lid = _publish(seller)
    nids = []
    for buyer in (first, second):
        aid = _apply(buyer, lid)
        _ok(seller.post(f"/api/market/applications/{aid}/accept"))
        body = {"listing_id": lid, "buyer_max_budget": 380_000}
        nids.append(_ok(buyer.post("/api/market/negotiations", json=body), 201)["negotiation_id"])
        _ok(buyer.post(f"/api/market/negotiations/{nids[-1]}/approve", json={}))
    _ok(seller.post(f"/api/market/negotiations/{nids[0]}/approve", json={}))
    late = seller.post(f"/api/market/negotiations/{nids[1]}/approve", json={})
    assert _error(late) == (409, "listing_already_agreed")

    other_lid = _publish(seller)
    aid = _apply(second, other_lid)
    _ok(seller.post(f"/api/market/applications/{aid}/accept"))
    body = {"listing_id": other_lid, "buyer_max_budget": 380_000}
    nid = _ok(second.post("/api/market/negotiations", json=body), 201)["negotiation_id"]
    _ok(seller.post(f"/api/market/listings/{other_lid}/close"))
    closed = second.post(f"/api/market/negotiations/{nid}/approve", json={})
    assert _error(closed) == (422, "listing_not_active")


def test_simultaneous_confirmations_are_both_kept(market):
    for _ in range(5):
        seller, buyer, lid, aid, _chat = _deal()
        hand = {"listing_id": lid, "application_id": aid}
        with ThreadPoolExecutor(4) as pool:
            made = list(
                pool.map(
                    lambda c, body=hand: _ok(c.post("/api/market/handover", json=body), 201),
                    [seller, buyer],
                )
            )
        assert len({h["handover_id"] for h in made}) == 1
        hid = made[0]["handover_id"]
        with ThreadPoolExecutor(4) as pool:
            list(
                pool.map(
                    lambda c, h=hid: _ok(c.post(f"/api/market/handover/{h}/confirm", json={})),
                    [seller, buyer],
                )
            )
        assert _ok(buyer.get(f"/api/market/handover/{hid}"))["completed"] is True


def test_responses_never_expose_session_or_identity(market):
    seller, buyer, _lid, _aid, chat = _deal()
    secrets = [c.cookies.get(COOKIE) for c in (seller, buyer)]
    for path in ("listings", "applications", "chats", f"chats/{chat}/messages", "negotiations"):
        text = buyer.get(f"/api/market/{path}").text + seller.get(f"/api/market/{path}").text
        assert "mku-" not in text and not any(s in text for s in secrets)
    assert "mku-" not in buyer.get("/api/notifications").text


def test_ended_session_hides_listing_and_removes_own_data(market):
    seller, buyer, _lid, _aid, chat = _deal()
    url = f"/api/market/chats/{chat}/messages"
    _ok(seller.post(url, json={"body": "판매자 메시지"}), 201)
    _ok(buyer.post(url, json={"body": "구매자 메시지"}), 201)
    assert seller.delete("/api/session").status_code == 204
    assert market.list(LISTING) == []
    left = _ok(buyer.get(url))
    assert [m["body"] for m in left["items"]] == ["구매자 메시지"] and left["chat"]["blocked"]

    # 정리 없이 세션만 사라져도(만료) 매물은 남에게 보이지 않는다
    gone = _guest()
    _publish(gone)
    assert _ok(buyer.get("/api/market/listings"))["count"] == 1
    app.state.sessions.drop(gone.cookies.get(COOKIE))
    assert _ok(buyer.get("/api/market/listings"))["count"] == 0


def test_guest_listing_follows_login_into_existing_account(market):
    identity = OAuthIdentity(provider="stub", subject="seller-1", email=None, name=None)
    _user, token = app.state.sessions.login_with_oauth(None, identity)
    account = TestClient(app, cookies={COOKIE: token})
    first = _publish(account)

    guest = _guest()
    second = _publish(guest)
    _user, token = app.state.sessions.login_with_oauth(guest.cookies.get(COOKIE), identity)
    merged = TestClient(app, cookies={COOKIE: token})
    mine = _ok(merged.get("/api/market/listings"))["items"]
    assert {x["listing_id"] for x in mine} == {first, second} and all(x["is_mine"] for x in mine)
    assert _ok(_guest().get("/api/market/listings"))["count"] == 2


def test_old_session_listing_moves_as_private_draft(market):
    seller, other = _guest(), _guest()
    store = app.state.sessions.get(seller.cookies.get(COOKIE))
    store.put_doc(
        LISTING,
        "lst-old",
        {
            "listing_id": "lst-old",
            "status": "active",
            "publish_consent": True,
            "industry": "헬스",
            "region": "서울 금천구",
            "price": 100_000,
        },
    )
    drafts = _ok(seller.get("/api/market/listings", params={"status": "draft"}))["items"]
    assert [d["listing_id"] for d in drafts] == ["lst-old"]
    assert drafts[0]["publish_consent"] is False
    assert _ok(other.get("/api/market/listings", params={"status": "all"}))["count"] == 0
