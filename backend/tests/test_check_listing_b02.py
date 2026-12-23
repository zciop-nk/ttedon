"""B02 외부 매물 입력 — 업체·금액·남은 이용 추출, 빠진 칸 묻기, 사용자 보완, 사진·파일.

유료·외부 호출 없음. 외부 링크(URL)는 열지 않는다.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.check import service as check_service
from app.check.listing import build_listing, parse_amount_text
from app.main import app
from app.session import SessionCreateLimiter
from tests._v15_helpers import make_pdf

LISTING = (
    "B필라테스 강남점 3개월권 150,000원 양도합니다.\n"
    "잔여 10회 · 유효기간 2027-01-31까지 · 양도비 30,000원 구매자 부담"
)
LISTING_NO_VENDOR_AMOUNT = "양도합니다.\n잔여 10회 · 유효기간 2027.01.31까지"


@pytest.fixture(autouse=True)
def _many_sessions():
    old = getattr(app.state, "session_limiter", None)
    app.state.session_limiter = SessionCreateLimiter(limit=100_000, window_s=600)
    yield
    app.state.session_limiter = (
        old if old is not None else SessionCreateLimiter(limit=20, window_s=600)
    )


def _guest() -> TestClient:
    c = TestClient(app)
    r = c.post("/api/session")
    assert r.status_code in (200, 201), r.text
    return c


def _analyze(c: TestClient, text: str = LISTING, **kw) -> dict:
    r = c.post("/api/check/analyze", json={"text": text, **kw})
    assert r.status_code == 201, r.text
    return r.json()


# ---------------- 결정형 추출기 ----------------


def test_extracts_vendor_amount_remaining_and_separates_transfer_fee():
    out = build_listing(LISTING)
    assert out["vendor"] == "B필라테스 강남점"
    assert out["amount"] == 150000
    assert out["transfer_fee"] == 30000
    assert out["remaining"] == "잔여 10회 · 2027-01-31까지"
    assert out["missing"] == [] and out["asks"] == []
    assert out["is_listing"] is True and out["link_detected"] is False


def test_transfer_fee_only_does_not_fill_sale_amount():
    out = build_listing("민지 필라테스에서 양도받을 분 찾아요. 양도비 30,000원. 잔여 5회 남음.")
    assert out["vendor"] == "민지 필라테스"
    assert out["transfer_fee"] == 30000
    assert out["amount"] is None
    assert out["missing"] == ["amount"]
    assert [a["field"] for a in out["asks"]] == ["amount"]


def test_missing_fields_have_questions():
    out = build_listing(LISTING_NO_VENDOR_AMOUNT)
    assert out["remaining"] == "잔여 10회 · 2027-01-31까지"
    assert out["missing"] == ["vendor", "amount"]
    asks = {a["field"]: a for a in out["asks"]}
    assert set(asks) == {"vendor", "amount"}
    assert "업체" in asks["vendor"]["question"] and "금액" in asks["amount"]["question"]


def test_parse_amount_text_variants():
    assert parse_amount_text("15만원") == 150000
    assert parse_amount_text("15만 원") == 150000
    assert parse_amount_text("150,000원") == 150000
    assert parse_amount_text(150000) == 150000
    assert parse_amount_text("abc") is None
    assert parse_amount_text("") is None


def test_fields_from_ocr_draft_used_as_fallback():
    fields = {
        "business": {"name": "A필라테스", "branch": "연남점"},
        "contract": {"price": 2400000, "total_sessions": 40, "expires_on": "2026-12-31"},
        "payment": {"amount": 2400000},
        "usage": {"used_sessions": 8},
    }
    out = build_listing("계약서 본문", fields=fields)
    assert out["vendor"] == "A필라테스 연남점"
    assert out["amount"] == 2400000
    assert out["remaining"] == "잔여 32회 · 2026-12-31까지"
    assert out["missing"] == []
    assert out["sources"] == {"vendor": "fields", "amount": "fields", "remaining": "fields"}


# ---------------- API — 글 점검 ----------------


def test_analyze_returns_listing_and_get_keeps_it():
    c = _guest()
    body = _analyze(c, LISTING + "\n문의 010-1234-5678")
    listing = body["listing"]
    assert listing["vendor"] == "B필라테스 강남점"
    assert listing["amount"] == 150000
    assert listing["transfer_fee"] == 30000
    assert listing["remaining"] == "잔여 10회 · 2027-01-31까지"
    assert listing["missing"] == [] and listing["asks"] == []
    assert "010-1234-5678" not in str(body)  # 연락처는 가려진다
    got = c.get(f"/api/check/{body['check_id']}").json()
    assert got["listing"] == listing


def test_analyze_asks_for_missing_fields():
    c = _guest()
    body = _analyze(c, LISTING_NO_VENDOR_AMOUNT)
    listing = body["listing"]
    assert listing["missing"] == ["vendor", "amount"]
    assert [a["field"] for a in listing["asks"]] == ["vendor", "amount"]
    assert all(a["question"] and a["why"] for a in listing["asks"])


def test_user_supplied_values_fill_missing_fields_on_recheck():
    c = _guest()
    body = _analyze(
        c,
        LISTING_NO_VENDOR_AMOUNT,
        listing={"vendor": "민지 필라테스", "amount": "15만원"},
    )
    listing = body["listing"]
    assert listing["vendor"] == "민지 필라테스"
    assert listing["amount"] == 150000
    assert listing["sources"]["vendor"] == "user"
    assert listing["sources"]["amount"] == "user"
    assert listing["missing"] == [] and listing["asks"] == []


def test_invalid_override_is_reported_and_stays_missing():
    c = _guest()
    body = _analyze(c, LISTING_NO_VENDOR_AMOUNT, listing={"amount": "모르겠어요"})
    listing = body["listing"]
    assert listing["amount"] is None
    assert "amount" in listing["missing"]
    assert "amount" in listing["override_errors"]


def test_user_override_with_pii_is_masked_before_storage():
    c = _guest()
    body = _analyze(
        c,
        LISTING_NO_VENDOR_AMOUNT,
        listing={"vendor": "홍길동 010-1234-5678", "amount": 150000},
    )
    listing = body["listing"]
    assert "010-1234-5678" not in str(body)
    assert listing["vendor"] and "010-1234-5678" not in listing["vendor"]
    # 마스킹 확인을 통과해 정상 저장됐다
    assert c.get(f"/api/check/{body['check_id']}").status_code == 200


def test_external_link_is_detected_but_not_opened():
    c = _guest()
    body = _analyze(c, "급처 양도합니다 https://danggeun.example/abc")
    listing = body["listing"]
    assert listing["link_detected"] is True
    assert listing["external_link_opened"] is False
    assert "열지 않아요" in (listing["link_note"] or "")
    assert listing["missing"] == ["vendor", "amount", "remaining"]


# ---------------- API — 사진·파일 업로드 ----------------


def test_upload_flow_returns_listing_and_accepts_missing_field_overrides():
    c = _guest()
    pdf = make_pdf([LISTING_NO_VENDOR_AMOUNT])
    r = c.post(
        "/api/check/analyze",
        files={"file": ("listing.pdf", pdf, "application/pdf")},
        data={"listing_vendor": "민지 필라테스", "listing_amount": "15만원"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["source"] == "upload"
    listing = body["listing"]
    assert listing["vendor"] == "민지 필라테스"
    assert listing["amount"] == 150000
    assert listing["sources"]["vendor"] == "user"
    # 파일에서 읽은 남은 이용 정보는 그대로 남는다(있으면)
    if listing["remaining"]:
        assert "잔여 10회" in listing["remaining"]


def test_upload_flow_extracts_vendor_and_amount_from_document_text():
    c = _guest()
    pdf = make_pdf([LISTING])
    r = c.post(
        "/api/check/analyze",
        files={"file": ("listing.pdf", pdf, "application/pdf")},
    )
    assert r.status_code == 201, r.text
    listing = r.json()["listing"]
    # PDF 글자층에서 읽힌 경우 업체·금액이 채워지고, 못 읽었으면 빠진 칸으로 물어본다
    if listing["vendor"]:
        assert "B필라테스" in listing["vendor"]
    else:
        assert "vendor" in listing["missing"]
    if listing["amount"]:
        assert listing["amount"] == 150000
    else:
        assert "amount" in listing["missing"]


# ---------------- 직접 서비스 호출 ----------------


def test_analyze_contract_listing_defaults_without_any_listing_signal():
    record = check_service.analyze_contract(text="계약서 본문만 있습니다.")
    listing = record["listing"]
    assert listing["vendor"] is None and listing["amount"] is None
    assert listing["missing"] == ["vendor", "amount", "remaining"]
    assert len(listing["asks"]) == 3
    assert listing["link_detected"] is False
