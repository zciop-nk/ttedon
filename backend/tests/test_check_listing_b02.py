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


@pytest.mark.parametrize(
    ("text", "amount", "fee"),
    [
        ("필라테스 30회권 양도합니다. 양도가 45만원, 양도비 5만원 별도", 450_000, 50_000),
        ("양도비: 30,000원 (구매자 부담)\n가격: 150,000원", 150_000, 30_000),
        ("가격 50만원 (양도비 5만원 포함)", 500_000, 50_000),
        ("50만원에 양도합니다 양도비 5만원 판매자 부담", 500_000, 50_000),
        ("45만원 양도비 5만원", 450_000, 50_000),
        ("양도비 없음, 판매가 30만원", 300_000, None),
        ("양도비 무료! 25만원에 넘겨요", 250_000, None),
        ("정가 120만원 → 양도가 60만원", 600_000, None),
        ("120만원에 결제했고 60만원에 양도해요. 양도비 3만원은 구매자 부담", 600_000, 30_000),
        ("총 금액 120만원 / 양도 금액 60만원", 600_000, None),
        ("회당 3만원, 총 45만원", 450_000, None),
        ("보증금 5만원, 양도가 20만원", 200_000, None),
        ("30만원 → 25만원 가격 내렸어요", 250_000, None),
        ("가격\n45만5천원", 455_000, None),
        ("가격 1백20만원", 1_200_000, None),
        ("가격: 45만 5,000원", 455_000, None),
        ("가격 1,200,000", 1_200_000, None),
        # 정할 수 없으면 고르지 않고 묻는다
        ("가격 50~60만원", None, None),
        ("정가 120만원", None, None),
        ("60만원 80만원", None, None),
    ],
)
def test_price_and_fee_are_read_from_their_own_words(text, amount, fee):
    out = build_listing(text)
    assert (out["amount"], out["transfer_fee"]) == (amount, fee)
    assert ("amount" in out["missing"]) is (amount is None)


def test_parse_amount_text_mixed_units_and_ranges():
    assert parse_amount_text("45만5천원") == 455_000
    assert parse_amount_text("5천원") == 5_000
    assert parse_amount_text("50~60만원") is None


def test_filling_missing_fields_keeps_same_check_and_earlier_answers():
    c = _guest()
    body = _analyze(c, LISTING_NO_VENDOR_AMOUNT)
    url = f"/api/check/{body['check_id']}/listing"
    first = c.post(url, json={"vendor": "민지 필라테스"})
    assert first.status_code == 200, first.text
    assert first.json()["check_id"] == body["check_id"]
    assert first.json()["listing"]["missing"] == ["amount"]

    bad = c.post(url, json={"amount": "모르겠어요"}).json()["listing"]
    assert bad["missing"] == ["amount"] and "amount" in bad["override_errors"]

    done = c.post(url, json={"amount": "15만원"}).json()
    assert done["listing"]["missing"] == [] and done["listing"]["amount"] == 150_000
    assert done["listing"]["vendor"] == "민지 필라테스"
    assert done["items"] == body["items"] and done["summary"] == body["summary"]
    assert c.get(f"/api/check/{body['check_id']}").json()["listing"] == done["listing"]

    # 적은 칸의 연락처는 가린다
    assert "010-1234-5678" not in c.post(url, json={"vendor": "홍길동 010-1234-5678"}).text

    # 남의 점검에는 채울 수 없다
    assert _guest().post(url, json={"amount": "1만원"}).status_code == 404
