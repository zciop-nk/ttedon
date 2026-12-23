"""PRD 129 Track A — 복합 이용권 · 휴회·연장 · 업체 비교 · 증빙 묶음(ZIP) · 증빙 검색.

실제 API(TestClient)로 서버·화면 연결용 응답을 검증하고, 원문 검색·ZIP은 저장소 단위로도 확인한다.
외부 호출·결제 0건.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.approval.store import KST, InMemoryStore
from app.main import app
from app.market.registry import MarketRegistry
from app.passes import composite
from app.passes import registration as reg
from app.session import SessionCreateLimiter, SessionRegistry
from app.v15 import evidence_bundle as bundle
from app.v15 import evidence_links as ev
from app.v15 import evidence_search as search
from tests.test_flow import notice, user

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 23)  # 이용권 만료일(2026-12-31)보다 앞선 고정된 오늘


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch):
    at = datetime(2026, 12, 23, 9, 0, tzinfo=KST)
    monkeypatch.setattr("app.passes.pauses.now", lambda: at)
    monkeypatch.setattr("app.passes.composite.now_kst", lambda: at)


def _pass_body(pass_id: str, **over) -> dict:
    data = {
        "pass_id": pass_id,
        "member": {"member_id": "me", "display_name": "나"},
        "business": {"business_id": "biz-a", "name": "A필라테스", "branch": "연남점"},
        "contract": {
            "product_name": "20회 · 3개월 복합 이용권",
            "total_sessions": 20,
            "price": 1_000_000,
            "signed_on": "2026-09-01",
            "expires_on": "2026-12-31",
        },
        "payment": {
            "method": "card_lump_sum",
            "amount": 1_000_000,
            "paid_on": "2026-09-01",
        },
        "usage": {"used_sessions": 5, "last_used_on": None},
    }
    for key, value in over.items():
        section, field = key.split("__")
        data[section][field] = value
    return data


def _create_pass(client: TestClient, pass_id: str, **over) -> dict:
    r = client.post("/api/passes", json=_pass_body(pass_id, **over))
    assert r.status_code == 201, r.text
    return r.json()


# ================================================================ F01-04 복합 이용권


def test_hybrid_balance_calculates_counts_period_and_remaining_value(client):
    _create_pass(client, "pass-hybrid")
    r = client.get("/api/passes/pass-hybrid/balance", params={"as_of": "2026-12-23"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["kind"] == "hybrid" and b["is_hybrid"] is True
    assert b["count"]["remaining"] == 15 and b["count"]["used"] == 5
    assert b["count"]["remaining_value"] == 750_000
    assert b["period"]["days_left"] == 8 and b["period"]["expired"] is False
    assert b["status"] == "active"
    assert "15회 남음" in b["headline"] and "8일 남음" in b["headline"]
    assert len(b["rules"]) == 4 and any("먼저 끝나는" in x for x in b["rules"])
    assert b["rule_version"] == composite.RULE_VERSION
    # 이용 기록이 없어(predict_pace insufficient) 먼저 끝나는 조건을 단정하지 않는다
    assert b["limiting"]["factor"] == "unknown"
    assert b["required_per_week"] == round(15 / (8 / 7), 1)


def test_hybrid_balance_limiting_factor_with_given_pace(client):
    _create_pass(client, "pass-hybrid2")
    fast = client.get(
        "/api/passes/pass-hybrid2/balance",
        params={"as_of": "2026-12-23", "pace_per_week": 21},
    ).json()
    assert fast["limiting"]["factor"] == "count"
    assert fast["pace"]["exhaust_on"] == "2026-12-28"
    assert "횟수가 먼저" in fast["limiting"]["label"]

    slow = client.get(
        "/api/passes/pass-hybrid2/balance",
        params={"as_of": "2026-12-23", "pace_per_week": 3.5},
    ).json()
    assert slow["limiting"]["factor"] == "period"
    assert slow["pace"]["projected_unused_sessions"] == pytest.approx(11.0, abs=0.2)
    assert "기간이 먼저" in slow["limiting"]["label"]


def test_hybrid_balance_expired_with_remaining_and_exhausted_with_period(client):
    _create_pass(client, "pass-hybrid3")
    expired = client.get("/api/passes/pass-hybrid3/balance", params={"as_of": "2027-01-05"}).json()
    assert expired["status"] == "expired_with_remaining"
    assert expired["limiting"]["factor"] == "period"
    assert expired["conflicts"][0]["code"] == "expired_with_remaining"
    assert "기간 만료" in expired["status_label"]

    client.post("/api/passes/pass-hybrid3/usage", json={"used_sessions": 20})
    used_up = client.get("/api/passes/pass-hybrid3/balance", params={"as_of": "2026-12-23"}).json()
    assert used_up["count"]["remaining"] == 0
    assert used_up["status"] == "exhausted" and used_up["limiting"]["factor"] == "count"
    assert used_up["conflicts"][0]["code"] == "count_exhausted_with_period_left"


def test_hybrid_balance_marks_paused_period_and_unknown_kind(client):
    _create_pass(client, "pass-hybrid4")
    start = (TODAY - timedelta(days=2)).isoformat()
    r = client.post(
        "/api/passes/pass-hybrid4/pauses",
        json={"kind": "pause", "starts_on": start, "days": 5},
    )
    assert r.status_code == 201, r.text
    b = client.get("/api/passes/pass-hybrid4/balance").json()
    assert b["period"]["paused"] is True and b["status"] == "paused"
    assert "휴회 중" in b["status_label"]
    # 휴회가 끝나는 날 다음부터 만료일까지 실제로 쓸 수 있는 날수
    end = date.fromisoformat(r.json()["pause"]["ends_on"])
    expires = date.fromisoformat(r.json()["pass"]["contract"]["expires_on"])
    assert b["period"]["active_days_left"] == (expires - end).days

    # 횟수도 기간도 없는 이용권은 unknown으로 솔직하게
    only_count = client.get("/api/passes/pass-a/balance").json()
    assert only_count["kind"] == "count" and only_count["is_hybrid"] is False
    assert only_count["limiting"]["factor"] == "unknown"


def test_hybrid_balances_summary_lists_all_with_hybrid_first(client):
    _create_pass(client, "pass-hybrid5")
    r = client.get("/api/hybrid-balances")
    assert r.status_code == 200
    data = r.json()
    assert data["hybrid_count"] >= 1 and data["count"] >= 1
    assert data["items"][0]["kind"] == "hybrid"
    assert client.get("/api/passes/missing/balance").status_code == 404


# ================================================================ F01-07 휴회·연장


def test_pause_records_history_and_moves_expiry(client):
    _create_pass(client, "pass-pause")
    start = (TODAY - timedelta(days=1)).isoformat()
    r = client.post(
        "/api/passes/pass-pause/pauses",
        json={"kind": "pause", "starts_on": start, "days": 14, "note": "시설 공사 휴회"},
    )
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["pass"]["contract"]["expires_on"] == "2027-01-14"
    assert out["pass"]["contract"]["version"] == 2
    assert out["pause"]["status"] == "active" and out["pause"]["days"] == 14
    assert out["pause"]["expires_on_before"] == "2026-12-31"
    assert out["pause"]["expires_on_after"] == "2027-01-14"
    assert out["pause"]["note"] == "시설 공사 휴회"
    assert out["state"]["paused"] is True

    state = client.get("/api/passes/pass-pause/pauses").json()
    assert state["paused"] is True and state["count"] == 1
    assert state["history"][0]["pause_id"] == out["pause"]["pause_id"]
    assert state["pause_days_total"] == 14
    assert "휴회 기간에는" in state["rule"]


def test_pause_validation_overlap_and_stale(client):
    _create_pass(client, "pass-pause2")
    start = TODAY.isoformat()
    first = client.post(
        "/api/passes/pass-pause2/pauses",
        json={"kind": "pause", "starts_on": start, "days": 10, "expected_version": 1},
    )
    assert first.status_code == 201

    overlap = client.post(
        "/api/passes/pass-pause2/pauses",
        json={"kind": "pause", "starts_on": (TODAY + timedelta(days=5)).isoformat(), "days": 10},
    )
    assert overlap.status_code == 409 and overlap.json()["error"] == "pause_overlap"
    assert overlap.json()["pause_id"] == first.json()["pause"]["pause_id"]

    stale = client.post(
        "/api/passes/pass-pause2/pauses",
        json={"kind": "extension", "days": 7, "expected_version": 1},
    )
    assert stale.status_code == 409 and stale.json()["error"] == "stale"
    assert stale.json()["current_version"] == 2

    assert (
        client.post("/api/passes/pass-pause2/pauses", json={"kind": "pause"}).json()["error"]
        == "period_required"
    )
    mismatch = client.post(
        "/api/passes/pass-pause2/pauses",
        json={
            "kind": "pause",
            "starts_on": (TODAY + timedelta(days=30)).isoformat(),
            "ends_on": (TODAY + timedelta(days=32)).isoformat(),
            "days": 5,
        },
    )
    assert mismatch.status_code == 422 and mismatch.json()["error"] == "period_mismatch"
    bad = client.post(
        "/api/passes/pass-pause2/pauses",
        json={
            "kind": "pause",
            "starts_on": (TODAY + timedelta(days=40)).isoformat(),
            "ends_on": (TODAY + timedelta(days=39)).isoformat(),
        },
    )
    assert bad.status_code == 422 and bad.json()["error"] == "invalid_period"
    # 만료일이 없는 이용권(pass-a)은 휴회·연장을 기록할 수 없다
    none_exp = client.post("/api/passes/pass-a/pauses", json={"kind": "extension", "days": 7})
    assert none_exp.status_code == 422 and none_exp.json()["error"] == "expires_on_required"
    assert (
        client.post("/api/passes/ghost/pauses", json={"kind": "extension", "days": 7}).status_code
        == 404
    )


def _pauses(client, pass_id, **body):
    return client.post(f"/api/passes/{pass_id}/pauses", json={"kind": "pause", **body})


def test_canceling_scheduled_pause_returns_every_day(client):
    _create_pass(client, "pass-sched")
    start = (TODAY + timedelta(days=2)).isoformat()
    made = _pauses(client, "pass-sched", starts_on=start, days=14).json()
    assert made["pause"]["status"] == "scheduled"
    url = f"/api/passes/pass-sched/pauses/{made['pause']['pause_id']}/end"
    r = client.post(url, json={})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["pass"]["contract"]["expires_on"] == "2026-12-31"
    assert out["pause"]["returned_days"] == 14 and out["pause"]["ended_on"] is None
    assert out["pause"]["status_label"] == "예정 취소됨"
    assert out["state"]["pause_days_total"] == 0
    assert client.post(url, json={}).status_code == 409
    # 취소한 기간은 다시 쓸 수 있다
    assert _pauses(client, "pass-sched", starts_on=start, days=14).status_code == 201


def test_days_already_paused_cannot_be_credited_twice(client):
    _create_pass(client, "pass-twice")
    start = (TODAY - timedelta(days=6)).isoformat()
    made = _pauses(client, "pass-twice", starts_on=start, days=14).json()
    ended = client.post(
        f"/api/passes/pass-twice/pauses/{made['pause']['pause_id']}/end", json={}
    ).json()
    assert ended["pass"]["contract"]["expires_on"] == "2027-01-07"  # 실제로 쉰 7일만
    assert ended["state"]["pause_days_total"] == 7

    again = _pauses(client, "pass-twice", starts_on=start, days=7)
    assert again.status_code == 409 and again.json()["error"] == "pause_overlap"
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    assert _pauses(client, "pass-twice", starts_on=tomorrow, days=3).status_code == 201


def test_pause_after_expiry_cannot_revive_pass(client):
    _create_pass(client, "pass-dead", contract__expires_on="2026-12-13")
    r = _pauses(client, "pass-dead", starts_on=TODAY.isoformat(), days=28)
    assert r.status_code == 422 and r.json()["error"] == "pause_after_expiry"
    assert client.get("/api/passes/pass-dead/pauses").json()["expires_on"] == "2026-12-13"


def test_extension_applies_and_early_pause_end_returns_unused_days(client):
    _create_pass(client, "pass-pause3")
    start = (TODAY - timedelta(days=1)).isoformat()
    p = client.post(
        "/api/passes/pass-pause3/pauses", json={"kind": "pause", "starts_on": start, "days": 14}
    ).json()
    pid = p["pause"]["pause_id"]
    assert p["pass"]["contract"]["expires_on"] == "2027-01-14"

    ext = client.post("/api/passes/pass-pause3/pauses", json={"kind": "extension", "days": 7})
    assert ext.status_code == 201, ext.text
    assert ext.json()["pass"]["contract"]["expires_on"] == "2027-01-21"
    assert (
        ext.json()["pause"]["kind_label"] == "연장" and ext.json()["pause"]["status"] == "applied"
    )
    assert ext.json()["state"]["extension_days_total"] == 7

    stop = (TODAY + timedelta(days=3)).isoformat()
    ended = client.post(f"/api/passes/pass-pause3/pauses/{pid}/end", json={"ended_on": stop})
    assert ended.status_code == 200, ended.text
    out = ended.json()
    end_on = date.fromisoformat(p["pause"]["ends_on"])
    returned = (end_on - date.fromisoformat(stop)).days
    assert out["pause"]["returned_days"] == returned and returned > 0
    assert out["pause"]["status"] == "canceled"
    expected = date(2027, 1, 21) - timedelta(days=returned)
    assert out["pass"]["contract"]["expires_on"] == expected.isoformat()
    assert out["state"]["paused"] is False
    # 끝난 기록은 이력에 남는다
    assert out["state"]["count"] == 2
    again = client.post(f"/api/passes/pass-pause3/pauses/{pid}/end", json={})
    assert again.status_code == 409 and again.json()["error"] == "pause_not_active"
    # 이미 쉰 날과 겹치면 두 번 더해지므로 거절하고, 끝낸 다음 날부터는 기록할 수 있다
    for offset, expected_status in ((0, 409), (4, 201)):
        fresh = client.post(
            "/api/passes/pass-pause3/pauses",
            json={
                "kind": "pause",
                "starts_on": (TODAY + timedelta(days=offset)).isoformat(),
                "days": 3,
            },
        )
        assert fresh.status_code == expected_status


# ================================================================ F03-07 업체 비교


@pytest.fixture
def market_env():
    old_sessions = app.state.sessions
    old_mr = getattr(app.state, "market_registry", None)
    old_limiter = app.state.session_limiter
    app.state.sessions = SessionRegistry(FIX, ttl_s=3600, max_sessions=100, seed_fixtures=False)
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    app.state.market_registry = MarketRegistry(None)
    try:
        yield
    finally:
        app.state.sessions = old_sessions
        app.state.session_limiter = old_limiter
        if old_mr is None:
            if hasattr(app.state, "market_registry"):
                delattr(app.state, "market_registry")
        else:
            app.state.market_registry = old_mr


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _seed_vendors(c: TestClient) -> dict[str, str]:
    def vendor(name: str, branch: str, industry: str, district: str = "마포구") -> str:
        r = c.post(
            "/api/market/vendors",
            json={
                "name": name,
                "branch": branch,
                "industry": industry,
                "region": f"서울 {district} 연남동",
                "district": district,
                "neighborhood": "연남동",
            },
        )
        assert r.status_code == 201, r.text
        return r.json()["vendor_id"]

    ids = {
        "a": vendor("A필라테스", "연남점", "필라테스"),
        "b": vendor("B필라테스", "합정점", "필라테스"),
        "c": vendor("C요가", "연남점", "요가"),
    }
    return ids


def _sample(c: TestClient, name: str, industry: str, price: int, sessions: int, on: str) -> None:
    r = c.post(
        "/api/market/price-samples",
        json={
            "industry": industry,
            "region": "서울 마포구 연남동",
            "district": "마포구",
            "business_name": name,
            "price": price,
            "remaining_sessions": sessions,
            "observed_on": on,
            "source": "공개 가격표",
        },
    )
    assert r.status_code == 201, r.text


def test_vendor_compare_side_by_side_metrics_and_ranking(market_env):
    c = _guest()
    ids = _seed_vendors(c)
    today = TODAY.isoformat()
    for price, sessions in ((900_000, 30), (1_000_000, 35), (1_100_000, 40)):
        _sample(c, "A필라테스", "필라테스", price, sessions, today)
    _sample(c, "B필라테스", "필라테스", 700_000, 20, today)

    # 같은 세션에 내 이용권(A필라테스 연남점)과 양도 매물을 만든다
    p = c.post(
        "/api/passes",
        json={
            "business": {"name": "A필라테스", "branch": "연남점"},
            "contract": {
                "product_name": "20회 이용권",
                "total_sessions": 20,
                "price": 1_000_000,
                "signed_on": "2026-11-01",
                "expires_on": "2027-06-30",
            },
            "payment": {
                "method": "card_lump_sum",
                "amount": 1_000_000,
                "paid_on": "2026-11-01",
            },
            "usage": {"used_sessions": 4},
        },
    )
    assert p.status_code == 201, p.text
    listing = c.post(
        "/api/market/listings",
        json={
            "industry": "필라테스",
            "region": "서울 마포구 연남동",
            "district": "마포구",
            "neighborhood": "연남동",
            "business_name": "A필라테스",
            "branch": "연남점",
            "remaining_sessions": 12,
            "total_sessions": 20,
            "price": 600_000,
            "expires_on": "2027-06-30",
            "transfer_fee_known": True,
            "transfer_fee": 0,
            "publish_consent": True,
        },
    )
    assert listing.status_code == 201, listing.text

    r = c.get("/api/market/vendors/compare", params={"industry": "필라테스"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["industry"] == "필라테스" and data["count"] == 2
    assert [x["key"] for x in data["criteria"]] == [
        "business_status",
        "sample_count",
        "median_price",
        "median_per_session",
        "listing_count",
        "my_pass_count",
    ]
    by_id = {v["vendor_id"]: v for v in data["vendors"]}
    a, b = by_id[ids["a"]], by_id[ids["b"]]
    assert a["price"]["count"] == 3 and a["price"]["median"] == 1_000_000
    assert a["price"]["median_per_session"] == 28_571
    assert a["price"]["sufficient_for_rank"] is True and a["rankable"] is True
    assert b["price"]["count"] == 1 and b["price"]["sufficient_for_rank"] is False
    assert b["rankable"] is False and any("표본 부족" in x for x in b["badges"])
    assert a["my_pass_count"] == 1 and a["my_passes"][0]["remaining_sessions"] == 16
    assert a["transfer"]["listing_count"] == 1 and a["transfer"]["lowest_price"] == 600_000
    assert a["business_status"] == "unknown" and a["business_status_label"] == "미확인"

    summary = data["summary"]
    assert summary["cheapest"]["vendor_ids"] == [ids["a"]]
    assert summary["cheapest"]["median"] == 1_000_000
    assert summary["comparable_count"] == 1
    assert any("B필라테스" in h and "순위에서 뺐어요" in h for h in summary["highlights"])
    assert "3건 미만" in data["note"]


def test_vendor_compare_selection_and_errors(market_env):
    c = _guest()
    ids = _seed_vendors(c)
    picked = c.get("/api/market/vendors/compare", params=[("vendor_ids", f"{ids['a']},{ids['b']}")])
    assert picked.status_code == 200, picked.text
    assert {v["vendor_id"] for v in picked.json()["vendors"]} == {ids["a"], ids["b"]}

    mixed = c.get("/api/market/vendors/compare", params=[("vendor_ids", f"{ids['a']},{ids['c']}")])
    assert mixed.status_code == 422 and mixed.json()["error"] == "mixed_industries"
    assert c.get("/api/market/vendors/compare").status_code == 422
    assert c.get("/api/market/vendors/compare").json()["error"] == "industry_required"
    missing = c.get("/api/market/vendors/compare", params={"vendor_ids": ["ven-nope"]})
    assert missing.status_code == 404 and missing.json()["error"] == "vendor_not_found"
    none = c.get("/api/market/vendors/compare", params={"industry": "골프"})
    assert none.status_code == 200 and none.json()["count"] == 0
    assert none.json()["summary"]["cheapest"] is None


# ================================================================ F04-08 · F09-07 증빙 묶음


def _add_evidence(client: TestClient, **body) -> dict:
    payload = {"source": "manual", **body}
    r = client.post("/api/evidence-items", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def test_pass_evidence_bundle_zip_contents_and_safety(client):
    item = _add_evidence(
        client,
        kind="receipt",
        filename="../../etc/영수증 2026.pdf",
        text="A필라테스 3개월 이용권 결제 영수증\n결제 금액 1,000,000원",
        identifiers={"business_name": "A필라테스", "amount": 1_000_000},
    )
    eid = item["evidence_id"]
    confirm = client.post(f"/api/evidence-items/{eid}/confirm", json={"pass_id": "pass-a"})
    assert confirm.status_code == 200, confirm.text

    created = client.post("/api/evidence-bundles", json={"pass_id": "pass-a"})
    assert created.status_code == 201, created.text
    b = created.json()
    assert b["scope"] == "pass" and b["item_count"] == 1
    assert b["download_url"] == f"/api/evidence-bundles/{b['bundle_id']}/download"
    assert b["items"][0]["evidence_id"] == eid
    assert b["items"][0]["has_original"] is False and b["items"][0]["has_text"] is True

    listed = client.get("/api/evidence-bundles", params={"pass_id": "pass-a"}).json()
    assert listed["count"] == 1 and listed["items"][0]["bundle_id"] == b["bundle_id"]

    dl = client.get(b["download_url"])
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith("application/zip")
    assert "attachment" in dl.headers["content-disposition"]
    assert dl.headers["x-content-type-options"] == "nosniff"
    zf = zipfile.ZipFile(io.BytesIO(dl.content))
    names = zf.namelist()
    assert "README.txt" in names and "manifest.json" in names
    assert "pass_summary.txt" in names
    ev_files = [n for n in names if n.startswith("evidence/")]
    assert len(ev_files) == 1 and ev_files[0].endswith(".txt")
    assert all(".." not in n and not n.startswith("/") for n in names)
    body = zf.read(ev_files[0]).decode("utf-8")
    assert "A필라테스 3개월 이용권 결제 영수증" in body
    assert "원본 파일 저장 여부: 저장하지 않음" in body
    assert "A필라테스" in zf.read("pass_summary.txt").decode("utf-8")
    import json

    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
    assert manifest["has_original_files"] is False and manifest["item_count"] == 1
    assert manifest["items"][0]["evidence_id"] == eid


def test_case_evidence_bundle_includes_case_and_notice(client):
    acc = notice(client)
    case_id = acc["case_id"]
    item = _add_evidence(
        client,
        kind="contract",
        filename="계약서.txt",
        text="폐업 시 남은 횟수를 환급한다는 조항",
        identifiers={"business_name": "A필라테스"},
    )
    client.post(f"/api/evidence-items/{item['evidence_id']}/confirm", json={"pass_id": "pass-a"})
    created = client.post("/api/evidence-bundles", json={"case_id": case_id})
    assert created.status_code == 201, created.text
    b = created.json()
    assert b["scope"] == "case" and b["case_id"] == case_id and b["pass_id"] == "pass-a"
    assert b["item_count"] >= 1
    zf = zipfile.ZipFile(io.BytesIO(client.get(b["download_url"]).content))
    names = zf.namelist()
    assert "case_summary.txt" in names
    case_txt = zf.read("case_summary.txt").decode("utf-8")
    assert case_id in case_txt and "판단:" in case_txt
    assert any(n.startswith("evidence/") for n in names)


def test_bundle_errors_and_custom_selection(client):
    e1 = _add_evidence(
        client, kind="sms", text="환불 안내 문자입니다", identifiers={"business_name": "A필라테스"}
    )
    e2 = _add_evidence(
        client,
        kind="notice",
        text="휴업 안내 공지입니다",
        identifiers={"business_name": "A필라테스"},
    )
    picked = client.post(
        "/api/evidence-bundles",
        json={"evidence_ids": [e1["evidence_id"], e2["evidence_id"]], "title": "문자·공지 묶음"},
    )
    assert picked.status_code == 201, picked.text
    assert picked.json()["scope"] == "custom" and picked.json()["item_count"] == 2
    assert picked.json()["title"] == "문자·공지 묶음"

    assert client.post("/api/evidence-bundles", json={}).status_code == 422
    assert client.post("/api/evidence-bundles", json={"pass_id": "ghost"}).status_code == 404
    assert client.post("/api/evidence-bundles", json={"case_id": "case-ghost"}).status_code == 404
    missing = client.get("/api/evidence-bundles/bundle-ghost/download")
    assert missing.status_code == 404 and missing.json()["error"] == "bundle_not_found"
    bad_item = client.post("/api/evidence-bundles", json={"evidence_ids": ["evd-ghost"]})
    assert bad_item.status_code == 404


# ================================================================ F09-06 증빙 검색


def test_search_evidence_keyword_with_snippets_and_filters(client):
    long_text = (
        "계약서 본문입니다. "
        + ("일반 조항 내용입니다. " * 40)
        + "중도 해지 시 위약금은 환불금액의 10%로 한다."
    )
    item = _add_evidence(
        client,
        kind="contract",
        filename="계약서_원본.txt",
        text=long_text,
        identifiers={"business_name": "A필라테스"},
    )
    other = _add_evidence(
        client, kind="receipt", text="간단한 영수증 메모", identifiers={"business_name": "B요가"}
    )
    client.post(f"/api/evidence-items/{item['evidence_id']}/confirm", json={"pass_id": "pass-a"})

    r = client.get("/api/evidence-items/search", params={"q": "위약금"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] == 1 and data["items"][0]["evidence_id"] == item["evidence_id"]
    hit = data["items"][0]
    assert hit["text_source"] == "full_text" and hit["text_source_label"] == "원문 전체"
    assert "원문" in hit["matched_in"] and "위약금" in hit["matched_terms"]
    assert hit["snippets"] and "위약금" in hit["snippets"][0]["text"]
    assert hit["snippets"][0]["highlights"]
    s, e = hit["snippets"][0]["highlights"][0]
    assert hit["snippets"][0]["text"][s:e] == "위약금"
    assert hit["linked_pass"]["pass_id"] == "pass-a"

    # 띄어쓰기가 달라도 찾는다 (위약금 → '위 약 금')
    spaced = client.get("/api/evidence-items/search", params={"q": "위 약 금"}).json()
    assert spaced["total"] == 1
    # 여러 키워드는 모두 들어 있어야 한다 (AND)
    both = client.get("/api/evidence-items/search", params={"q": "환불금액 위약금"}).json()
    assert both["total"] == 1
    neither = client.get("/api/evidence-items/search", params={"q": "환불금액 영수증메모"}).json()
    assert neither["total"] == 0
    # 파일 이름으로도 찾는다
    by_name = client.get("/api/evidence-items/search", params={"q": "계약서_원본"}).json()
    assert by_name["total"] == 1 and "파일 이름" in by_name["items"][0]["matched_in"]
    # pass_id·kind 거르기
    assert (
        client.get(
            "/api/evidence-items/search", params={"q": "위약금", "pass_id": "pass-a"}
        ).json()["total"]
        == 1
    )
    assert (
        client.get(
            "/api/evidence-items/search", params={"q": "위약금", "pass_id": "pass-b"}
        ).json()["total"]
        == 0
    )
    assert (
        client.get("/api/evidence-items/search", params={"q": "영수증", "kind": "receipt"}).json()[
            "items"
        ][0]["evidence_id"]
        == other["evidence_id"]
    )
    # 없는 말 / 빈 검색어
    assert (
        client.get("/api/evidence-items/search", params={"q": "존재하지않는단어"}).json()["total"]
        == 0
    )
    empty = client.get("/api/evidence-items/search", params={"q": "   "})
    assert empty.status_code == 422 and empty.json()["error"] == "query_required"


def test_search_reads_intake_full_text_and_masks_manual_pii():
    store = InMemoryStore()
    p = user("pass-intake", contract__expires_on="2027-01-31")
    store.save_pass(p)
    intake = {
        "intake_id": "intake-1",
        "filename": "계약서.pdf",
        "source_text_masked": "제7조 중도 해지 시 위약금은 잔여 기간 요금의 10%로 정산한다. "
        "연락처 010-****-****",
        "draft": {
            "business": {"name": "A필라테스", "branch": "연남점"},
            "contract": {"signed_on": "2026-09-20", "total_sessions": 40},
        },
        "content_type": "application/pdf",
        "size_bytes": 1234,
        "ocr_status": "recognized",
        "ocr_measured": True,
        "ocr_engine": "stub",
        "page_count": 1,
        "clauses": [],
        "privacy": {},
    }
    reg.save_intake(store, intake)
    created = ev.register_evidence(store, intake=intake, source="upload")
    assert created["evidence_id"]
    result = search.search_evidence(store, "위약금")
    assert result["total"] == 1 and result["items"][0]["text_source"] == "full_text"
    assert "위약금" in result["items"][0]["snippets"][0]["text"]

    # 수동 증빙의 긴 원문은 따로 마스킹해 보관하고, 전화번호 원문은 검색되지 않는다
    long_manual = "상담 메모 " + ("가나다 " * 150) + "연락처 010-1234-5678 비밀키워드"
    manual = ev.register_evidence(
        store, source="manual", kind="sms", filename="문자.txt", text=long_manual
    )
    found = search.search_evidence(store, "비밀키워드")
    assert found["total"] == 1 and found["items"][0]["evidence_id"] == manual["evidence_id"]
    stored = store.get_doc(ev.EVIDENCE_TEXT, manual["evidence_id"])[1]["text"]
    assert "010-1234-5678" not in stored
    assert search.search_evidence(store, "010-1234-5678")["total"] == 0


def test_bundle_zip_includes_intake_full_text():
    store = InMemoryStore()
    p = user("pass-intake2", contract__expires_on="2027-01-31")
    store.save_pass(p)
    intake = {
        "intake_id": "intake-2",
        "filename": "영수증.pdf",
        "source_text_masked": "영수증 원문 전체: 결제일 2026-09-20, 금액 2,400,000원, "
        "카드 할부 6개월",
        "draft": {
            "business": {"name": "A필라테스", "branch": "연남점"},
            "payment": {"amount": 2400000, "paid_on": "2026-09-20"},
        },
        "content_type": "application/pdf",
        "size_bytes": 999,
        "ocr_status": "recognized",
        "ocr_measured": True,
        "ocr_engine": "stub",
        "page_count": 1,
        "clauses": [],
        "privacy": {},
    }
    reg.save_intake(store, intake)
    created = ev.register_evidence(store, intake=intake, source="upload")
    ev.confirm_evidence(store, created["evidence_id"], pass_id="pass-intake2")
    b = bundle.create_bundle(store, pass_id="pass-intake2")
    assert b["item_count"] == 1 and b["items"][0]["text_source"] == "full_text"
    data, filename = bundle.build_zip(store, b["bundle_id"])
    assert filename.endswith(".zip")
    zf = zipfile.ZipFile(io.BytesIO(data))
    ev_file = [n for n in zf.namelist() if n.startswith("evidence/")][0]
    text = zf.read(ev_file).decode("utf-8")
    assert "영수증 원문 전체" in text and "2,400,000원" in text
    assert "휴회" not in text


def test_bundle_and_search_hide_contact_details():
    """직접 적은 증빙은 짧아도 가린다. 예전에 가리지 않고 저장한 기록도 내보낼 때 가린다."""
    phone, account = "010-0000-1234", "110-000-456789"
    store = InMemoryStore()
    item = ev.register_evidence(
        store,
        filename=f"영수증_{phone}_01000001234.jpg",
        text=f"환불 문의 {phone} 계좌 {account}",
        kind="receipt",
    )
    old = ev.register_evidence(store, filename="예전 기록.jpg", text="예전 문의", kind="sms")
    _v, row = store.get_doc(ev.EVIDENCE, old["evidence_id"])
    row = {**row, "filename": f"{phone}_예전.jpg", "text_excerpt": f"예전 문의 {phone} {account}"}
    store.put_doc(ev.EVIDENCE, old["evidence_id"], row)

    ids = [item["evidence_id"], old["evidence_id"]]
    made = bundle.create_bundle(store, evidence_ids=ids, title=f"문의 묶음 {phone}")
    raw, _name = bundle.build_zip(store, made["bundle_id"])
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        zipped = "\n".join(zf.namelist()) + "".join(zf.read(n).decode() for n in zf.namelist())
    found = search.search_evidence(store, "문의")
    assert len(found["items"]) == 2
    for out in (str(item), str(made), zipped, str(found)):
        assert "문의" in out
        for secret in (phone, account, "01000001234"):
            assert secret not in out
