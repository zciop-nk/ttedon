"""F07-06 이용권·양도 화면의 사업자 상태 배지 (GET /api/passes/{id}/business-status).

- 상태 조회만 하고 사건·알림을 만들지 않는다 (POST /api/bizstatus/scan 과 분리)
- 정상 영업·폐업·휴업·조회 실패·번호 없음을 구분하고, 사업자번호는 가려서 돌려준다
- 가짜 명부는 live_lookup=false 로 표시한다
"""

from __future__ import annotations

import pytest

from app.bizstatus.lookup import FakeStatusProvider
from app.main import app


@pytest.fixture
def fake_status():
    old = getattr(app.state, "status_provider", None)
    app.state.status_provider = FakeStatusProvider()
    try:
        yield
    finally:
        app.state.status_provider = old


def _pass(client, pass_id: str, biz_reg_no: str | None) -> None:
    business: dict = {"business_id": f"biz-{pass_id}", "name": "B필라테스", "branch": "강남점"}
    if biz_reg_no is not None:
        business["biz_reg_no"] = biz_reg_no
    body = {
        "pass_id": pass_id,
        "business": business,
        "contract": {
            "product_name": "20회 이용권",
            "total_sessions": 20,
            "price": 1_000_000,
            "signed_on": "2026-12-01",
        },
        "payment": {"method": "bank_transfer", "amount": 1_000_000, "paid_on": "2026-12-01"},
        "usage": {"used_sessions": 2},
    }
    r = client.post("/api/passes", json=body)
    assert r.status_code == 201, r.text


def test_badge_active_business(client, fake_status):
    _pass(client, "pass-badge-active", "000-00-00001")
    r = client.get("/api/passes/pass-badge-active/business-status", params={"as_of": "2026-12-23"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["checked"] is True and body["lookup_ok"] is True
    assert body["status"] == "active" and body["label"] == "정상 영업"
    assert body["biz_reg_no_masked"] == "000-**-***01"
    assert "0000000001" not in r.text
    assert body["source"] == "fake" and body["live_lookup"] is False
    assert body["verdict"]["decision"] == "SILENT"
    assert body["as_of"] == "2026-12-23"


def test_badge_closed_and_suspended(client, fake_status):
    _pass(client, "pass-badge-closed", "000-00-00002")
    _pass(client, "pass-badge-suspended", "000-00-00003")

    closed = client.get("/api/passes/pass-badge-closed/business-status").json()
    assert closed["status"] == "closed" and closed["label"] == "폐업"
    assert closed["closed_on"] == "2026-12-10"
    assert closed["verdict"]["decision"] == "ACTION"
    assert closed["verdict"]["reason"] == "status_closed_no_notice"

    suspended = client.get("/api/passes/pass-badge-suspended/business-status").json()
    assert suspended["status"] == "suspended" and suspended["label"] == "휴업"
    assert suspended["verdict"]["decision"] == "HOLD"


def test_badge_lookup_failure_and_missing_number(client, fake_status):
    _pass(client, "pass-badge-fail", "000-00-00009")
    fail = client.get("/api/passes/pass-badge-fail/business-status").json()
    assert fail["checked"] is True and fail["lookup_ok"] is False
    assert fail["status"] is None and fail["label"] == "확인하지 못했어요"
    assert "조회" in fail["message"]

    _pass(client, "pass-badge-none", None)
    none = client.get("/api/passes/pass-badge-none/business-status").json()
    assert none["checked"] is False and none["status"] is None
    assert none["label"] == "사업자등록번호 없음"
    assert none["biz_reg_no_masked"] is None


def test_badge_is_read_only_and_404_for_unknown_pass(client, fake_status):
    _pass(client, "pass-badge-readonly", "000-00-00002")
    before = len(client.get("/api/cases").json())
    client.get("/api/passes/pass-badge-readonly/business-status")
    assert len(client.get("/api/cases").json()) == before  # 사건을 만들지 않는다

    missing = client.get("/api/passes/no-such-pass/business-status")
    assert missing.status_code == 404


def test_practice_registry_never_speaks_as_tax_office(client, fake_status):
    for pid, no in (("a", "000-00-00001"), ("b", "123-45-67890"), ("c", "000-00-00009")):
        _pass(client, f"pass-demo-{pid}", no)
        body = client.get(f"/api/passes/pass-demo-{pid}/business-status").json()
        assert body["live_lookup"] is False
        for said in (body["message"], body["label"], body["verdict"]["message"]):
            assert "국세청 기준" not in said and "국세청에 없는" not in said
    assert client.get("/api/passes/pass-demo-b/business-status").json()["label"] == (
        "확인하지 못했어요"
    )


def test_real_lookup_still_names_tax_office(client, monkeypatch):
    from app.bizstatus.lookup import BizStatus, StatusLookup

    class Real:
        source = "nts"

        def lookup(self, no):
            return StatusLookup(biz_reg_no=no, ok=True, status=BizStatus.ACTIVE, source="nts")

    monkeypatch.setitem(app.state._state, "status_provider", Real())
    _pass(client, "pass-real", "000-00-00001")
    body = client.get("/api/passes/pass-real/business-status").json()
    assert body["live_lookup"] is True and "국세청 기준" in body["message"]
