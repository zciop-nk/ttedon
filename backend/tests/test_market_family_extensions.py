"""양도·양수 확장(F06-03/05/06/08) + 시세·가족·커뮤니티 확장(F07/F08/B14/B17/B09).

실제 API를 호출해 서비스 로직을 검증한다(가짜 스텁 없음, 유료 호출 0건).
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.billing.store import BillingRegistry
from app.bizstatus.lookup import FakeStatusProvider
from app.config import get_settings
from app.family.store import FamilyRegistry
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry
from app.support.store import SupportRegistry

FIX = Path(__file__).parent / "fixtures"


def _fresh_registry() -> SessionRegistry:
    return SessionRegistry(FIX, ttl_s=3600, max_sessions=100, seed_fixtures=False)


@pytest.fixture
def env(monkeypatch):
    reg = _fresh_registry()
    old = (
        app.state.sessions,
        app.state.session_limiter,
        app.state.family_registry,
        app.state.billing_registry,
        app.state.support_registry,
        getattr(app.state, "status_provider", None),
    )
    app.state.sessions = reg
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    app.state.family_registry = FamilyRegistry()
    app.state.billing_registry = BillingRegistry()
    app.state.support_registry = SupportRegistry()
    app.state.status_provider = FakeStatusProvider()
    monkeypatch.setattr(get_settings(), "usage_admin_token", "test-admin-token")
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    try:
        yield reg
    finally:
        (
            app.state.sessions,
            app.state.session_limiter,
            app.state.family_registry,
            app.state.billing_registry,
            app.state.support_registry,
            app.state.status_provider,
        ) = old


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _listing_payload(**over) -> dict:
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
        "publish_consent": True,
    }
    payload.update(over)
    return payload


def _accepted_deal(**over) -> tuple[TestClient, TestClient, str, dict]:
    """서로 다른 두 사용자: 판매자가 올린 매물에 구매자가 신청하고 판매자가 수락한 상태."""
    seller, buyer = _guest(), _guest()
    lid = seller.post("/api/market/listings", json=_listing_payload(**over)).json()["listing_id"]
    applied = buyer.post(f"/api/market/listings/{lid}/applications", json={})
    assert applied.status_code == 201, applied.text
    aid = applied.json()["application_id"]
    accepted = seller.post(f"/api/market/applications/{aid}/accept")
    assert accepted.status_code == 200, accepted.text
    return seller, buyer, lid, accepted.json()


def _notifications(c: TestClient) -> list[dict]:
    r = c.get("/api/notifications")
    assert r.status_code == 200, r.text
    return r.json().get("items", [])


# ================================================================ 양도·양수 확장 (F06)


def test_favorites_save_remove_and_sync(env):
    c = _guest()
    a = c.post("/api/market/listings", json=_listing_payload()).json()
    b = c.post("/api/market/listings", json=_listing_payload(price=800_000)).json()

    r = c.post("/api/market/favorites", json={"listing_id": a["listing_id"]})
    assert r.status_code == 201, r.text
    assert r.json()["created"] is True
    # 같은 요청은 멱등(중복 저장 0)
    again = c.post("/api/market/favorites", json={"listing_id": a["listing_id"]})
    assert again.status_code == 201 and again.json()["idempotent_replay"] is True

    got = c.get("/api/market/favorites").json()
    assert got["count"] == 1 and got["sync_version"]
    v1 = got["sync_version"]

    synced = c.post(
        "/api/market/favorites/sync",
        json={"add": [b["listing_id"]], "remove": [a["listing_id"]], "client_version": v1},
    )
    assert synced.status_code == 200, synced.text
    sb = synced.json()
    assert sb["count"] == 1
    assert sb["items"][0]["listing_id"] == b["listing_id"]
    assert sb["applied_add"] == [b["listing_id"]]
    assert sb["applied_remove"] == [a["listing_id"]]
    assert sb["sync_version"] != v1
    # 같은 동기화를 다시 보내도 결과 동일(멱등)
    synced2 = c.post(
        "/api/market/favorites/sync",
        json={"add": [b["listing_id"]], "remove": [a["listing_id"]]},
    ).json()
    assert synced2["count"] == 1 and synced2["sync_version"] == sb["sync_version"]

    removed = c.delete(f"/api/market/favorites/{b['listing_id']}")
    assert removed.status_code == 200 and removed.json()["removed"] is True
    assert c.get("/api/market/favorites").json()["count"] == 0


def test_application_chat_masking_fail_closed_and_block(env):
    seller, c = _guest(), _guest()
    listing = seller.post("/api/market/listings", json=_listing_payload()).json()
    lid = listing["listing_id"]

    app_r = c.post(
        f"/api/market/listings/{lid}/applications",
        json={"message": "관심 있어요. 연락 010-7777-8888로 주세요"},
    )
    assert app_r.status_code == 201, app_r.text
    app_row = app_r.json()
    assert "010-7777-8888" not in str(app_row)
    # 중복 신청은 409
    assert c.post(f"/api/market/listings/{lid}/applications", json={}).status_code == 409

    acc = seller.post(f"/api/market/applications/{app_row['application_id']}/accept")
    assert acc.status_code == 200, acc.text
    chat_id = acc.json()["chat"]["chat_id"]

    sent = c.post(
        f"/api/market/chats/{chat_id}/messages",
        json={"body": "연락처는 010-9999-8888 이에요", "sender": "buyer"},
    )
    assert sent.status_code == 201, sent.text
    msg = sent.json()
    assert msg["masked"] is True
    assert "010-9999-8888" not in str(msg) and "9999" not in msg["body"]
    assert "****" in msg["body"]

    # 마스킹으로 안전하게 가릴 수 없는 형태는 저장하지 않고 422로 차단(fail-closed)
    blocked1 = c.post(
        f"/api/market/chats/{chat_id}/messages",
        json={"body": "내 번호는 공일공 일이삼사 오육칠팔 이야", "sender": "buyer"},
    )
    assert blocked1.status_code == 422 and blocked1.json()["error"] == "masking_failed"
    blocked2 = seller.post(
        f"/api/market/chats/{chat_id}/messages",
        json={"body": "카톡 아이디 hong123 추가해", "sender": "seller"},
    )
    assert blocked2.status_code == 422 and blocked2.json()["error"] == "masking_failed"

    msgs = c.get(f"/api/market/chats/{chat_id}/messages").json()
    assert msgs["count"] == 1 and msgs["all_masked"] is True

    # 차단한 대화방은 새 메시지를 거부한다
    assert c.post(f"/api/market/chats/{chat_id}/block", json={}).status_code == 200
    after = c.post(
        f"/api/market/chats/{chat_id}/messages",
        json={"body": "안녕하세요", "sender": "buyer"},
    )
    assert after.status_code == 409 and after.json()["error"] == "chat_blocked"


def test_a2a_negotiation_requires_both_human_approvals(env):
    seller, c, lid, _deal = _accepted_deal(price=900_000)
    r = c.post(
        "/api/market/negotiations",
        json={"listing_id": lid, "buyer_max_budget": 700_000, "rounds": 3},
    )
    assert r.status_code == 201, r.text
    neg = r.json()
    nid = neg["negotiation_id"]
    assert neg["status"] == "pending_human_approval"
    assert neg["is_final"] is False
    assert neg["requires_human_approval"] is True
    agents = {m["from"] for m in neg["messages"]}
    assert {"seller_agent", "buyer_agent", "facilitator"} <= agents
    proposed = neg["agreement"]["proposed_price"]
    assert 700_000 <= proposed <= 900_000
    assert neg["agreement"]["final"] is False

    # 한쪽(판매자)만 승인 → 아직 확정 아님
    one = seller.post(
        f"/api/market/negotiations/{nid}/approve",
        json={"party": "seller", "approve": True, "consent": True},
    ).json()
    assert one["status"] == "pending_human_approval"
    assert one["is_final"] is False and one["both_approved"] is False
    assert one["agreed_price"] is None

    # consent 없이 승인 시도 → 422
    no_consent = c.post(
        f"/api/market/negotiations/{nid}/approve",
        json={"party": "buyer", "approve": True, "consent": False},
    )
    assert no_consent.status_code == 422

    both = c.post(
        f"/api/market/negotiations/{nid}/approve",
        json={"party": "buyer", "approve": True, "consent": True},
    ).json()
    assert both["status"] == "agreed"
    assert both["is_final"] is True and both["both_approved"] is True
    assert both["agreed_price"] == proposed
    assert both["agreement"]["final"] is True
    # 다시 승인해도 같은 결과(멱등)
    replay = c.post(
        f"/api/market/negotiations/{nid}/approve",
        json={"party": "buyer", "approve": True, "consent": True},
    ).json()
    assert replay["idempotent"] is True and replay["agreed_price"] == proposed


def test_handover_completes_only_when_both_sides_confirm(env):
    seller, c, lid, _deal = _accepted_deal()
    r = c.post("/api/market/handover", json={"listing_id": lid})
    assert r.status_code == 201, r.text
    h = r.json()
    hid = h["handover_id"]
    assert h["status"] == "PENDING_CONFIRMATION" and h["completed"] is False
    assert sorted(h["waiting_for"]) == ["buyer", "seller"]

    # consent=false는 거부
    bad = seller.post(
        f"/api/market/handover/{hid}/confirm",
        json={"party": "seller", "consent": False},
    )
    assert bad.status_code == 422

    # 한쪽만 확인 → 완료 아님
    one = seller.post(
        f"/api/market/handover/{hid}/confirm",
        json={"party": "seller", "consent": True, "note": "입금 확인했어요"},
    ).json()
    assert one["status"] == "PENDING_CONFIRMATION"
    assert one["completed"] is False
    assert one["waiting_for"] == ["buyer"]
    assert one["confirmations"]["seller"]["confirmed"] is True
    assert one["confirmations"]["buyer"]["confirmed"] is False
    # 매물도 아직 열려 있음
    still = c.get("/api/market/listings", params={"status": "all"}).json()
    assert next(x for x in still["items"] if x["listing_id"] == lid)["status"] == "active"

    both = c.post(
        f"/api/market/handover/{hid}/confirm",
        json={"party": "buyer", "consent": True},
    ).json()
    assert both["status"] == "COMPLETED" and both["completed"] is True
    assert both["completed_at"] and both["waiting_for"] == []
    after = c.get("/api/market/listings", params={"status": "all"}).json()
    assert next(x for x in after["items"] if x["listing_id"] == lid)["status"] == "closed"
    # 다시 확인해도 멱등
    replay = c.post(
        f"/api/market/handover/{hid}/confirm",
        json={"party": "buyer", "consent": True},
    ).json()
    assert replay["idempotent"] is True and replay["status"] == "COMPLETED"


def test_market_search_collects_minimal_pii(env):
    c = _guest()
    c.post("/api/market/listings", json=_listing_payload())
    ok = c.get("/api/market/search", params={"industry": "필라테스", "region": "마포구"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["count"] == 1
    assert body["privacy"]["pii_collected"] == []
    assert body["privacy"]["contact_fields_exposed"] == []
    assert body["privacy"]["raw_query_logged"] is False
    blob = str(body).lower()
    assert "phone" not in blob and "email" not in blob

    # 검색 조건에 개인정보가 섞이면 거부하고 수집하지 않는다
    bad = c.get("/api/market/search", params={"phone": "010-1234-5678"})
    assert bad.status_code == 422 and bad.json()["error"] == "pii_not_allowed"
    bad2 = c.get("/api/market/search", params={"region": "010-9999-8888"})
    assert bad2.status_code == 422 and bad2.json()["error"] == "pii_not_allowed"
    bad3 = c.get("/api/market/search", params={"q": "홍길동"})
    assert bad3.status_code == 422 and bad3.json()["error"] == "filter_not_allowed"


# ================================================================ 시세·업체·제휴 (F07 · B14)


def test_public_price_sample_requires_source_and_shows_basis(env):
    c = _guest()
    no_source = c.post(
        "/api/market/price-samples",
        json={
            "industry": "필라테스",
            "region": "마포구",
            "price": 900_000,
            "remaining_sessions": 18,
            "observed_on": "2026-12-20",
        },
    )
    assert no_source.status_code == 422 and no_source.json()["error"] == "source_required"

    future = c.post(
        "/api/market/price-samples",
        json={
            "industry": "필라테스",
            "region": "마포구",
            "price": 900_000,
            "observed_on": "2099-01-01",
            "source": "공개 홈페이지",
        },
    )
    assert future.status_code == 422 and future.json()["error"] == "invalid_observed_on"

    ok = c.post(
        "/api/market/price-samples",
        json={
            "industry": "필라테스",
            "region": "마포구",
            "district": "마포구",
            "business_name": "A필라테스",
            "price": 900_000,
            "remaining_sessions": 18,
            "observed_on": "2026-12-20",
            "source": "공개 홈페이지 가격표",
            "source_url": "https://example.com/price",
        },
    )
    assert ok.status_code == 201, ok.text
    s = ok.json()
    assert s["source"] == "공개 홈페이지 가격표"
    assert s["observed_on"] == "2026-12-20" and s["basis_date"] == "2026-12-20"

    lst = c.get("/api/market/price-samples").json()
    assert lst["count"] == 1 and lst["items"][0]["source"]

    pr = c.get("/api/market/prices", params={"as_of": "2026-12-22"}).json()
    assert pr["sample_count"] == 1
    grp = pr["groups"][0]
    assert "공개 홈페이지 가격표" in grp["sources"]
    assert grp["basis_date"] == "2026-12-20"
    assert grp["comparison_allowed"] is False
    assert pr["sources"] == ["공개 홈페이지 가격표"]


def test_price_report_validation_duplicate_and_fraud_flag(env):
    c = _guest()
    base = {
        "industry": "필라테스",
        "region": "마포구",
        "district": "마포구",
        "business_name": "A필라테스",
        "price": 1_000_000,
        "observed_on": "2026-12-20",
    }
    # 출처 없는 값 거부
    r0 = c.post("/api/market/price-reports", json={**base})
    assert r0.status_code == 422 and r0.json()["error"] == "source_required"
    r0b = c.post("/api/market/price-reports", json={**base, "source": "   "})
    assert r0b.status_code == 422

    # 출처는 있으나 증빙 없음 → 확인 대기(집계 미포함)
    pending = c.post("/api/market/price-reports", json={**base, "source": "직접 방문"}).json()
    assert pending["verification_status"] == "pending_review"
    assert pending["included_in_stats"] is False

    # 증빙 첨부 → 검증됨
    verified = c.post(
        "/api/market/price-reports",
        json={**base, "source": "영수증", "evidence": "receipt", "price": 1_010_000},
    ).json()
    assert verified["verification_status"] == "verified"
    assert verified["included_in_stats"] is True

    # 같은 제보 중복 → 409
    dup = c.post(
        "/api/market/price-reports",
        json={**base, "source": "영수증", "evidence": "receipt", "price": 1_010_000},
    )
    assert dup.status_code == 409 and dup.json()["error"] == "duplicate_report"

    # 검증 표본이 3건 이상일 때 크게 벗어난 제보는 flagged(허위 의심)
    for i, price in enumerate((990_000, 1_020_000)):
        rr = c.post(
            "/api/market/price-reports",
            json={
                **base,
                "source": "영수증",
                "evidence": "screenshot",
                "price": price,
                "business_name": f"B{i}",
            },
        ).json()
        assert rr["verification_status"] == "verified", rr
    flagged = c.post(
        "/api/market/price-reports",
        json={
            **base,
            "source": "영수증",
            "evidence": "receipt",
            "price": 100_000,
            "business_name": "C",
        },
    ).json()
    assert flagged["verification_status"] == "flagged" and flagged["flagged"] is True
    assert flagged["included_in_stats"] is False

    # 집계에는 검증된 제보만 들어간다(flagged·pending 제외)
    pr = c.get("/api/market/prices").json()
    assert pr["sample_count"] == 3


def test_price_sample_comment_masks_pii(env):
    c = _guest()
    s = c.post(
        "/api/market/price-samples",
        json={
            "industry": "필라테스",
            "region": "마포구",
            "price": 900_000,
            "observed_on": "2026-12-20",
            "source": "공개 홈페이지",
        },
    ).json()
    sid = s["sample_id"]
    r = c.post(
        f"/api/market/price-samples/{sid}/comments",
        json={"body": "전화 010-1234-5678 이메일 hong@example.com 으로 문의했어요"},
    )
    assert r.status_code == 201, r.text
    cbody = r.json()["body"]
    assert "010-1234-5678" not in cbody and "hong@example.com" not in cbody
    assert "****" in cbody
    lst = c.get(f"/api/market/price-samples/{sid}/comments").json()
    assert lst["count"] == 1
    assert "1234" not in str(lst)


def test_price_alert_fires_once_only_when_target_reached(env):
    c = _guest()
    # 표본 없음 → 알림 없음
    watching = c.post(
        "/api/market/price-alerts",
        json={
            "industry": "필라테스",
            "region": "마포구",
            "district": "마포구",
            "target_price": 900_000,
            "unit": "asking_price",
        },
    ).json()
    assert watching["created"] is True
    assert watching["status"] == "watching"
    assert watching["evaluation"]["notifications_created"] == 0

    # 같은 조건 중복 등록 → 새 알림 0(멱등)
    dup = c.post(
        "/api/market/price-alerts",
        json={
            "industry": "필라테스",
            "region": "마포구",
            "district": "마포구",
            "target_price": 900_000,
            "unit": "asking_price",
        },
    ).json()
    assert dup["created"] is False and dup["deduplicated"] is True

    # 목표가 미도달(시세 1,000,000 > 목표 900,000) → 알림 0
    c.post(
        "/api/market/price-samples",
        json={
            "industry": "필라테스",
            "region": "마포구",
            "district": "마포구",
            "price": 1_000_000,
            "observed_on": "2026-12-20",
            "source": "공개 홈페이지",
        },
    )
    not_reached = c.post("/api/market/price-alerts/evaluate").json()
    assert not_reached["notifications_created"] == 0
    assert not [n for n in _notifications(c) if n.get("code") == "MARKET_PRICE_ALERT"]

    # 목표가 도달(표본 1,000,000 + 800,000 → 중앙값 900,000 ≤ 900,000) → 알림 1회
    c.post(
        "/api/market/price-samples",
        json={
            "industry": "필라테스",
            "region": "마포구",
            "district": "마포구",
            "price": 800_000,
            "observed_on": "2026-12-21",
            "source": "공개 홈페이지",
        },
    )
    alerts = c.get("/api/market/price-alerts").json()["items"]
    assert alerts[0]["status"] == "triggered"
    assert alerts[0]["triggered_price"] == 900_000
    fired = [n for n in _notifications(c) if n.get("code") == "MARKET_PRICE_ALERT"]
    assert len(fired) == 1
    assert fired[0]["notification_id"] == f"ntf-market-price-alert-{alerts[0]['alert_id']}"

    # 다시 평가해도 중복 발송 0
    again = c.post("/api/market/price-alerts/evaluate").json()
    assert again["notifications_created"] == 0
    fired2 = [n for n in _notifications(c) if n.get("code") == "MARKET_PRICE_ALERT"]
    assert len(fired2) == 1


def test_vendor_master_filters_and_business_status(env):
    c = _guest()
    v1 = c.post(
        "/api/market/vendors",
        json={
            "name": "A필라테스",
            "branch": "연남점",
            "industry": "필라테스",
            "region": "서울 마포구",
            "district": "마포구",
            "neighborhood": "연남동",
            "business_number": "000-00-00001",
        },
    )
    assert v1.status_code == 201, v1.text
    assert v1.json()["business_status"] == "active"
    assert v1.json()["business_status_checked"] is True
    assert "000000001" not in str(v1.json())  # 사업자번호 원문 비노출

    closed = c.post(
        "/api/market/vendors",
        json={
            "name": "B필라테스",
            "industry": "필라테스",
            "region": "서울 마포구",
            "district": "마포구",
            "business_number": "000-00-00002",
        },
    ).json()
    assert closed["business_status"] == "closed"

    unknown = c.post(
        "/api/market/vendors",
        json={
            "name": "C요가",
            "industry": "요가",
            "region": "서울 성동구",
            "district": "성동구",
        },
    ).json()
    assert unknown["business_status"] == "unknown"

    pilates_mapo = c.get(
        "/api/market/vendors", params={"industry": "필라테스", "district": "마포구"}
    ).json()
    assert pilates_mapo["count"] == 2
    yoga = c.get("/api/market/vendors", params={"industry": "요가", "district": "성동구"}).json()
    assert yoga["count"] == 1
    assert c.get("/api/market/vendors", params={"district": "강남구"}).json()["count"] == 0


def test_affiliate_label_forced_hidden_excluded_and_price_sort(env, monkeypatch):
    monkeypatch.setattr(get_settings(), "usage_admin_token", "test-admin-token")
    c = _guest()
    c.headers["x-admin-token"] = "test-admin-token"
    c.post("/api/market/listings", json=_listing_payload(price=700_000))

    # 제휴 라벨 없는 링크 → 차단
    bad = c.post(
        "/api/market/partner-offers",
        json={
            "vendor_name": "제휴센터",
            "title": "체험권",
            "industry": "필라테스",
            "region": "마포구",
            "district": "마포구",
            "price": 500_000,
            "link": "https://partner.example.com/x",
            "affiliate": False,
        },
    )
    assert bad.status_code == 422 and bad.json()["error"] == "affiliate_label_required"
    bad2 = c.post(
        "/api/market/partner-offers",
        json={
            "vendor_name": "제휴센터",
            "title": "체험권",
            "industry": "필라테스",
            "region": "마포구",
            "price": 500_000,
            "link": "https://partner.example.com/x",
            "affiliate": True,
            "label": "광고",
        },
    )
    assert bad2.status_code == 422

    p = c.post(
        "/api/market/partner-offers",
        json={
            "vendor_name": "제휴센터",
            "title": "체험권",
            "industry": "필라테스",
            "region": "마포구",
            "district": "마포구",
            "price": 500_000,
            "link": "https://partner.example.com/x",
            "affiliate": True,
            "label": "제휴",
        },
    )
    assert p.status_code == 201, p.text
    assert p.json()["affiliate_label"] == "제휴" and p.json()["is_affiliate"] is True

    hidden = c.post(
        "/api/market/partner-offers",
        json={
            "vendor_name": "숨김센터",
            "title": "숨김 체험권",
            "industry": "필라테스",
            "region": "마포구",
            "price": 100_000,
            "link": "https://partner.example.com/hidden",
            "affiliate": True,
            "hidden": True,
        },
    )
    assert hidden.status_code == 201

    offers = c.get(
        "/api/market/offers", params={"industry": "필라테스", "district": "마포구"}
    ).json()
    prices = [i["price"] for i in offers["items"]]
    assert prices == sorted(prices)  # 제휴 여부와 무관하게 가격 오름차순
    assert offers["items"][0]["price"] == 500_000  # 숨김(100,000) 항목은 빠짐
    assert all(i["offer_id"] != hidden.json()["offer_id"] for i in offers["items"])
    aff = [i for i in offers["items"] if i["is_affiliate"]]
    assert aff and all(i["affiliate_label"] == "제휴" for i in aff)
    organic = [i for i in offers["items"] if not i["is_affiliate"]]
    assert organic and all(i["affiliate_label"] is None for i in organic)
    assert offers["affiliate_count"] == 1

    # include_hidden으로는 숨김 항목도 확인 가능
    all_offers = c.get("/api/market/partner-offers", params={"include_hidden": "true"}).json()
    assert all_offers["count"] == 2


def test_price_comparison_blocks_ratio_when_under_three_samples(env):
    c = _guest()
    for price in (900_000, 800_000):
        c.post(
            "/api/market/price-samples",
            json={
                "industry": "필라테스",
                "region": "마포구",
                "district": "마포구",
                "price": price,
                "remaining_sessions": 20,
                "observed_on": "2026-12-20",
                "source": "공개 홈페이지",
            },
        )
    small = c.get(
        "/api/market/prices/comparison",
        params={"asking_price": 750_000, "industry": "필라테스", "district": "마포구"},
    ).json()
    assert small["status"] == "sample_too_small"
    assert small["sample_count"] == 2
    assert small["ratio_permitted"] is False and small["ratio_suppressed"] is True
    assert small["ratio"] is None and small["position"] is None

    c.post(
        "/api/market/price-samples",
        json={
            "industry": "필라테스",
            "region": "마포구",
            "district": "마포구",
            "price": 850_000,
            "remaining_sessions": 20,
            "observed_on": "2026-12-21",
            "source": "공개 홈페이지",
        },
    )
    ok = c.get(
        "/api/market/prices/comparison",
        params={"asking_price": 750_000, "industry": "필라테스", "district": "마포구"},
    ).json()
    assert ok["status"] == "ok" and ok["sample_count"] == 3
    assert ok["median"] == 850_000
    assert ok["position"] == "below_median"
    assert ok["ratio_permitted"] is True and ok["ratio"] == pytest.approx(-11.8, abs=0.1)


def test_price_investigation_pdf_report(env):
    c = _guest()
    for i in range(3):
        c.post(
            "/api/market/price-samples",
            json={
                "industry": "필라테스",
                "region": "마포구",
                "district": "마포구",
                "business_name": f"센터{i}",
                "price": 900_000 + i * 50_000,
                "remaining_sessions": 20,
                "observed_on": "2026-12-20",
                "source": "공개 홈페이지",
            },
        )
    r = c.get("/api/market/price-report/pdf", params={"industry": "필라테스", "district": "마포구"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.content[:5] == b"%PDF-"
    assert len(r.content) > 1000
    assert r.headers.get("x-report-sample-count") == "3"


# ================================================================ 가족 확장 (F08)


def _family_with_member(owner: TestClient, member: TestClient, **member_kw):
    g = owner.post("/api/family/groups", json={"name": "우리 가족", "alias": "엄마"}).json()
    fid = g["family_id"]
    inv = owner.post(f"/api/family/groups/{fid}/invites", json={}).json()
    acc = member.post(
        f"/api/family/invites/{inv['token']}/accept", json={"alias": "딸", **member_kw}
    )
    assert acc.status_code == 200, acc.text
    return {
        "family_id": fid,
        "owner_member_id": g["my_member_id"],
        "member_id": acc.json()["member_id"],
        "accept": acc.json(),
    }


def _create_pass(c: TestClient, pass_id: str = "pass-ext-1", **over):
    expires = (date.today() + timedelta(days=10)).isoformat()
    body = {
        "pass_id": pass_id,
        "business": {"name": "A필라테스", "branch": "연남점"},
        "contract": {
            "product_name": "20회 이용권",
            "total_sessions": 20,
            "price": 1_000_000,
            "signed_on": "2026-12-01",
            "expires_on": expires,
        },
        "payment": {
            "method": "card_lump_sum",
            "amount": 1_000_000,
            "paid_on": "2026-12-01",
            "card_label": "가상카드",
        },
        "usage": {"used_sessions": 19, "last_used_on": "2026-12-10"},
    }
    body.update(over)
    r = c.post("/api/passes", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_minor_family_policy_requires_guardian_consent_and_read_only(env):
    owner, member = _guest(), _guest()
    fam = _family_with_member(owner, member, birth_year=2012)
    assert fam["accept"]["is_minor"] is True
    assert fam["accept"]["guardian_member_id"] == fam["owner_member_id"]
    assert fam["accept"]["guardian_consent_required"] is True

    _create_pass(owner)
    fid, mid = fam["family_id"], fam["member_id"]
    base = {"pass_id": "pass-ext-1", "member_id": mid, "permission": "read_only"}

    # 법정대리인 동의 없이 공유 → 422
    r = owner.post(f"/api/family/groups/{fid}/shares", json=base)
    assert r.status_code == 422 and r.json()["error"] == "guardian_consent_required"
    # 미성년에게 사용 기록 권한 → 422
    r2 = owner.post(
        f"/api/family/groups/{fid}/shares",
        json={**base, "permission": "read_usage", "guardian_consent": True},
    )
    assert r2.status_code == 422 and r2.json()["error"] == "minor_usage_not_allowed"
    # 동의 + 읽기 전용 → 허용
    ok = owner.post(f"/api/family/groups/{fid}/shares", json={**base, "guardian_consent": True})
    assert ok.status_code == 201, ok.text
    assert ok.json()["guardian_consent"] is True and ok.json()["permission"] == "read_only"

    # 미성년은 가족 대표가 될 수 없다
    minor_client = _guest()
    g = minor_client.post("/api/family/groups", json={"name": "혼자", "birth_year": 2012})
    assert g.status_code == 403 and g.json()["error"] == "minor_cannot_own_family"

    # 대표가 미성년 정책을 바꾸면 정책에 어긋나는 공유는 즉시 철회된다
    adult_owner, adult_member = _guest(), _guest()
    fam2 = _family_with_member(adult_owner, adult_member)
    _create_pass(adult_owner, pass_id="pass-ext-2")
    sh = adult_owner.post(
        f"/api/family/groups/{fam2['family_id']}/shares",
        json={"pass_id": "pass-ext-2", "member_id": fam2["member_id"], "permission": "read_usage"},
    ).json()
    patch = adult_owner.patch(
        f"/api/family/groups/{fam2['family_id']}/members/{fam2['member_id']}/minor-policy",
        json={"birth_year": 2011},
    )
    assert patch.status_code == 200, patch.text
    assert patch.json()["is_minor"] is True
    assert sh["share_id"] in patch.json()["revoked_shares"]
    assert adult_member.get(f"/api/family/shares/{sh['share_id']}").status_code == 403


def test_family_alerts_aggregate_schedule_and_expiry_idempotently(env):
    owner, member = _guest(), _guest()
    fam = _family_with_member(owner, member)
    _create_pass(owner, pass_id="pass-ext-3")  # 10일 뒤 만료, 남은 1회
    fid, mid = fam["family_id"], fam["member_id"]
    sh = owner.post(
        f"/api/family/groups/{fid}/shares",
        json={
            "pass_id": "pass-ext-3",
            "member_id": mid,
            "permission": "read_only",
            "scopes": ["business_name", "expires_on", "remaining_sessions"],
        },
    )
    assert sh.status_code == 201, sh.text

    r = owner.get(f"/api/family/groups/{fid}/alerts")
    assert r.status_code == 200, r.text
    body = r.json()
    types = {i["type"] for i in body["items"]}
    assert "expiring_soon" in types and "sessions_low" in types
    assert body["notifications_created"] >= 1
    assert body["consent_only"] is True
    # 동의하지 않은 항목(가격 등)은 응답에 없다
    assert "1,000,000" not in str(body) and "price" not in str(body)

    # 다시 불러도 중복 알림 0
    again = owner.get(f"/api/family/groups/{fid}/alerts").json()
    assert again["notifications_created"] == 0
    notifs = [n for n in _notifications(owner) if n.get("code") == "FAMILY_EXPIRY"]
    assert len(notifs) == len({n["notification_id"] for n in notifs}) >= 1

    # 철회 후 즉시 빠진다
    owner.delete(f"/api/family/shares/{sh.json()['share_id']}")
    after = owner.get(f"/api/family/groups/{fid}/alerts").json()
    assert after["count"] == 0
    # 타인(가족 아님)은 403
    stranger = _guest()
    assert stranger.get(f"/api/family/groups/{fid}/alerts").status_code == 403


def test_family_optimization_uses_only_consented_scopes(env):
    owner, member = _guest(), _guest()
    fam = _family_with_member(owner, member)
    _create_pass(owner, pass_id="pass-ext-4")
    fid, mid = fam["family_id"], fam["member_id"]
    sh = owner.post(
        f"/api/family/groups/{fid}/shares",
        json={
            "pass_id": "pass-ext-4",
            "member_id": mid,
            "permission": "read_only",
            "scopes": ["business_name", "expires_on", "remaining_sessions"],
        },
    ).json()

    r = owner.get(f"/api/family/groups/{fid}/optimization")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["consent_only"] is True
    assert body["total_shared_passes"] == 1
    assert body["total_remaining_sessions"] == 1
    assert body["priority_order"][0]["pass_id"] == "pass-ext-4"
    assert any("만료" in s for s in body["suggestions"])
    assert sorted(body["included_scopes"]) == ["business_name", "expires_on", "remaining_sessions"]
    assert "price" not in str(body) and "1,000,000" not in str(body)
    assert len(body["members"]) == 2

    # 철회 후 즉시 제외
    owner.delete(f"/api/family/shares/{sh['share_id']}")
    after = owner.get(f"/api/family/groups/{fid}/optimization").json()
    assert after["total_shared_passes"] == 0
    assert after["total_remaining_sessions"] == 0
    assert any("공유 동의된 이용권이 없어요" in s for s in after["suggestions"])
    assert _guest().get(f"/api/family/groups/{fid}/optimization").status_code == 403


def test_family_billing_attribution_links_subscription_and_usage(env):
    owner, member = _guest(), _guest()
    fam = _family_with_member(owner, member)
    fid, mid = fam["family_id"], fam["member_id"]
    _create_pass(owner, pass_id="pass-ext-5")

    # 가족 구독 생성(테스트 모드)
    sub = owner.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_family", "idempotency_key": "fam-sub-1"},
    )
    assert sub.status_code == 201, sub.text
    sub_id = sub.json()["subscription_id"]

    # 구성원은 결제 연결 불가
    assert (
        member.post(
            f"/api/family/groups/{fid}/billing", json={"subscription_id": sub_id}
        ).status_code
        == 403
    )

    attached = owner.post(f"/api/family/groups/{fid}/billing", json={"subscription_id": sub_id})
    assert attached.status_code == 201, attached.text
    assert attached.json()["subscription_id"] == sub_id
    assert attached.json()["attribution"]["family_subscription"] is True
    assert attached.json()["attribution"]["paid_by"]["member_id"] == fam["owner_member_id"]
    # 같은 연결은 멱등
    replay = owner.post(
        f"/api/family/groups/{fid}/billing", json={"subscription_id": sub_id}
    ).json()
    assert replay["idempotent"] is True

    # 개인 구독은 가족에 연결 불가
    personal = owner.post(
        "/api/billing/subscriptions",
        json={"plan_id": "subscription_personal", "idempotency_key": "per-sub-1"},
    ).json()
    wrong = owner.post(
        f"/api/family/groups/{fid}/billing",
        json={"subscription_id": personal["subscription_id"]},
    )
    assert wrong.status_code == 422 and wrong.json()["error"] == "family_plan_required"

    # 사용 기록 귀속 → 가족 구독에 귀속
    sh = owner.post(
        f"/api/family/groups/{fid}/shares",
        json={"pass_id": "pass-ext-5", "member_id": mid, "permission": "read_usage"},
    ).json()
    usage = member.post(
        f"/api/family/shares/{sh['share_id']}/usage",
        json={"used_sessions": 10, "on": date.today().isoformat()},
    )
    assert usage.status_code == 200, usage.text
    assert usage.json()["recorded_via"] == "family_share"
    assert usage.json()["billing_attribution"]["attributed_to"] == "family_subscription"
    assert usage.json()["billing_attribution"]["subscription_id"] == sub_id

    summary = owner.get(f"/api/family/groups/{fid}/billing")
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["family_subscription"]["subscription_id"] == sub_id
    assert body["family_subscription"]["subscription_status"] == "active"
    assert body["attribution"]["family_subscription"] is True
    used = body["attribution"]["used_by"]
    assert used and used[0]["member_id"] == mid and used[0]["used_record_count"] == 1
    assert used[0]["attributed_to"] == "family_subscription"
    assert body["hypothesis"] is True and body["real_payment"] is False


# ================================================================ 고객 문의·신고 (B17)


def test_support_ticket_flow_and_reply_notification(env):
    c = _guest()
    r = c.post(
        "/api/support/tickets",
        json={
            "category": "inquiry",
            "subject": "결제 문의",
            "body": "연락처 010-5555-6666 으로 답변 주세요",
        },
    )
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["status"] == "received" and t["sla_due_at"] and t["sla_hours"] == 24
    assert "010-5555-6666" not in str(t)
    tid = t["ticket_id"]

    assert c.get("/api/support/tickets").json()["count"] == 1
    assert c.get(f"/api/support/tickets/{tid}").status_code == 200
    assert _guest().get(f"/api/support/tickets/{tid}").status_code == 403
    received = [n for n in _notifications(c) if n.get("code") == "SUPPORT_RECEIVED"]
    assert len(received) == 1

    # 관리자 토큰 없이는 상태 변경 불가
    assert (
        c.post(f"/api/support/tickets/{tid}/status", json={"status": "answered"}).status_code == 403
    )

    reply = c.post(
        f"/api/support/tickets/{tid}/status",
        json={"status": "answered", "reply": "확인했어요. 영업일 내 처리됩니다"},
        headers={"x-admin-token": "test-admin-token"},
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "answered"
    assert reply.json()["notification_created"] is True
    replies = [n for n in _notifications(c) if n.get("code") == "SUPPORT_REPLY"]
    assert len(replies) == 1 and replies[0]["target"]["ticket_id"] == tid


def test_abuse_report_and_dispute_flow_with_sla_notifications(env):
    c = _guest()
    rep = c.post(
        "/api/reports",
        json={
            "target_type": "listing",
            "target_id": "lst-abc",
            "reason": "허위 매물 같아요",
            "details": "연락처 010-2222-3333 로 유도함",
        },
    )
    assert rep.status_code == 201, rep.text
    r = rep.json()
    assert r["accepted"] is True and r["status"] == "received"
    assert r["sla_hours"] == 48 and r["sla_due_at"]
    assert "010-2222-3333" not in str(r)
    assert r["always_open"] is True
    rid = r["report_id"]

    # 거래 분쟁은 별도 상태·24시간 SLA
    disp = c.post(
        "/api/market/reports",
        json={
            "target_type": "transaction",
            "transaction_id": "trx-1",
            "category": "dispute",
            "reason": "입금했는데 인계가 안 돼요",
        },
    )
    assert disp.status_code == 201, disp.text
    d = disp.json()
    assert d["status"] == "dispute_received" and d["sla_hours"] == 24 and d["flow"] == "dispute"
    assert d["steps"][0] == "dispute_received"

    assert c.get("/api/reports").json()["count"] == 2
    assert _guest().get(f"/api/reports/{rid}").status_code == 403
    assert any(n.get("code") == "REPORT_RECEIVED" for n in _notifications(c))

    # 상태 변경은 관리자만, 바뀌면 알림
    assert c.post(f"/api/reports/{rid}/status", json={"status": "reviewing"}).status_code == 403
    upd = c.post(
        f"/api/reports/{rid}/status",
        json={"status": "resolved", "resolution": "매물 비공개 처리했어요"},
        headers={"x-admin-token": "test-admin-token"},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["status"] == "resolved" and upd.json()["resolved_at"]
    assert upd.json()["notification_created"] is True
    assert any(n.get("code") == "REPORT_STATUS" for n in _notifications(c))

    upd2 = c.post(
        f"/api/reports/{d['report_id']}/status",
        json={"status": "reviewing"},
        headers={"x-admin-token": "test-admin-token"},
    ).json()
    assert upd2["status"] == "reviewing"


def _watch_price(c) -> None:
    body = {"industry": "필라테스", "region": "마포구", "target_price": 900_000}
    assert c.post("/api/market/price-alerts", json=body).json()["created"] is True


def test_tick_checks_price_alerts_once(env, monkeypatch):
    from datetime import datetime

    from app.market import community
    from app.scheduler import tick
    from app.scheduler.tick import KST

    as_of = datetime(2026, 12, 23, 10, 0, tzinfo=KST)
    c = _guest()
    _watch_price(c)
    assert tick.run_tick(app.state.sessions, as_of=as_of)["price_alerts_new"] == 0
    # 사용자가 화면을 열지 않아도, 시세가 내려간 뒤의 tick이 한 번만 알린다
    monkeypatch.setattr(community, "_observed_price", lambda *a, **k: (800_000, 3))
    first = tick.run_tick(app.state.sessions, as_of=as_of)
    assert first["price_alerts_new"] == 1 and first["notifications_new"] >= 1
    assert tick.run_tick(app.state.sessions, as_of=as_of)["price_alerts_new"] == 0
    assert c.get("/api/market/price-alerts").json()["items"][0]["status"] == "triggered"


def test_tick_survives_price_alert_failure(env, monkeypatch):
    from datetime import datetime

    from app.market import community
    from app.scheduler import tick
    from app.scheduler.tick import KST

    _watch_price(_guest())

    def boom(*_a, **_k):
        raise RuntimeError("시세 계산 실패")

    monkeypatch.setattr(community, "_observed_price", boom)
    rep = tick.run_tick(app.state.sessions, as_of=datetime(2026, 12, 23, 10, 0, tzinfo=KST))
    assert rep["price_alerts_new"] == 0
    assert all("error" not in d for d in rep["details"])
