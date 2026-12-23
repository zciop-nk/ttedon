"""P0-B OCR 보완: 01-04 쪽 번호·조항 원문, 01-07 계약 버전 비교,

01-11 PII 마스킹, 01-12 비용 한도.
"""

import json

from app.main import app
from app.p0b import ocr_guard
from app.passes.ocr import ParsedDocument, RuleBasedParser
from tests.test_goal_lifecycle import _store

PII_CONTRACT = """--- 1쪽 ---
계약서
업체명: A필라테스 연남점
사업자등록번호: 123-45-67890
상품명: 20회 이용권
총 횟수: 20회
계약 금액: 1,000,000원
계약일: 2026-12-01
결제방식: 카드 할부
결제 금액: 1,000,000원
결제일: 2026-12-01
할부 개월: 3개월
납부 횟수: 1회
다음 청구일: 2027-01-01
사용 횟수: 2회
제8조 (환불) 회원이 운영 종료를 요청하면 남은 이용료를 14일 이내에 환급한다.
제9조 (위약금) 위약금은 총 이용료의 10%로 한다.
--- 페이지 2 ---
제10조 (개인정보) 담당자 연락처 010-1234-5678, 주민등록번호 900101-1234567,
이메일 minsu@example.com, 계좌번호 110-123-456789
""".encode()


def test_upload_preserves_page_numbers_clauses_and_masks_pii(client):
    r = client.post(
        "/api/passes/intake/uploads",
        files={"file": ("contract.pdf", PII_CONTRACT, "application/pdf")},
    )
    assert r.status_code == 201, r.text
    intake = r.json()
    assert intake["page_count"] == 2 and intake["page_source"] == "page_marker"
    assert [p["page"] for p in intake["pages"]] == [1, 2]
    clauses = intake["clauses"]
    assert [c["clause_id"] for c in clauses] == ["p1-c1", "p1-c2", "p2-c1"]
    assert [(c["title"], c["page"]) for c in clauses] == [
        ("환불", 1),
        ("위약금", 1),
        ("개인정보", 2),
    ]
    assert all(c["page_known"] is True for c in clauses)
    assert "14일 이내에 환급한다" in clauses[0]["text"]

    # 01-11 마스킹: 원문 PII가 저장된 어느 곳에도 남지 않는다
    assert intake["privacy"]["masked"] is True
    assert set(intake["privacy"]["kinds"]) == {"rrn", "phone", "email", "account"}
    assert intake["privacy"]["source_stored"] is True
    dumped = json.dumps(intake, ensure_ascii=False)
    for raw in ("900101-1234567", "010-1234-5678", "minsu@example.com", "110-123-456789"):
        assert raw not in dumped
    assert "010-1234-5678" not in intake["source_text_masked"]
    assert "***-****-****" in intake["source_text_masked"]
    assert ocr_guard.scan_pii(intake["source_text_masked"]) == []
    # 사업자등록번호는 공개 정보라 그대로 보존
    assert intake["draft"]["business"]["biz_reg_no"] == "123-45-67890"
    # 조항에도 원문 쪽 번호와 같은 마스킹이 적용된다
    assert "개인정보" in clauses[2]["title"]
    assert "900101-1234567" not in clauses[2]["text"] and "***-****-****" in clauses[2]["text"]

    confirmed = client.post(f"/api/passes/intake/{intake['intake_id']}/confirm")
    assert confirmed.status_code == 201, confirmed.text
    pass_id = confirmed.json()["pass_id"]

    got = client.get(f"/api/passes/{pass_id}/clauses").json()
    assert got["page_count"] == 2
    assert [(c["clause_id"], c["page"]) for c in got["clauses"]] == [
        ("p1-c1", 1),
        ("p1-c2", 1),
        ("p2-c1", 2),
    ]
    verified = client.get(f"/api/passes/{pass_id}/clauses/verify").json()
    assert all(c["quote_verified"] is True for c in verified["clauses"])


def test_parser_without_text_does_not_invent_pages_or_clauses(client):
    class NoTextParser:
        name = "no_text"

        def parse(self, data, content_type, filename):
            return ParsedDocument(
                text="", fields={"business": {"name": "가짜센터"}}, parser="no_text"
            )

    old = app.state.pass_parser
    app.state.pass_parser = NoTextParser()
    try:
        r = client.post(
            "/api/passes/intake/uploads", files={"file": ("photo.png", b"\x89PNG", "image/png")}
        )
    finally:
        app.state.pass_parser = old
    assert r.status_code == 201
    intake = r.json()
    assert intake["page_count"] == 0 and intake["page_source"] == "none"
    assert intake["pages"] == [] and intake["clauses"] == []
    assert intake["clauses"] == [] and intake["draft"] == {"business": {"name": "가짜센터"}}


def test_pass_clauses_without_source_show_page_unknown(client):
    payload = {
        "pass_id": "pass-nopage",
        "business": {"name": "E필라테스"},
        "contract": {
            "product_name": "10회 이용권",
            "total_sessions": 10,
            "price": 500000,
            "signed_on": "2026-12-01",
            "clauses": [{"clause_id": "c7", "title": "환불", "text": "환불 조항 원문"}],
        },
        "payment": {"method": "cash", "amount": 500000, "paid_on": "2026-12-01"},
    }
    r = client.post("/api/passes", json=payload)
    assert r.status_code == 201, r.text
    got = client.get("/api/passes/pass-nopage/clauses").json()
    assert got["clauses"][0]["page"] is None and got["clauses"][0]["page_known"] is False
    assert got["page_source"] == "none"


def test_pii_pattern_counterexamples_and_fail_closed(monkeypatch):
    text = (
        "주민등록번호 900101-1234567\n"
        "휴대전화 010-1234-5678\n"
        "카드번호 1234-5678-9012-3456\n"
        "이메일 minsu@example.com\n"
        "계좌번호 110-123-456789\n"
        "사업자등록번호: 123-45-67890\n"
        "계약일 2026-12-01, 총 횟수 20회\n"
    )
    masked, masks = ocr_guard.mask_pii(text)
    assert "900101-1234567" not in masked
    assert "010-1234-5678" not in masked
    assert "1234-5678-9012-3456" not in masked
    assert "minsu@example.com" not in masked
    assert "110-123-456789" not in masked
    assert "123-45-67890" in masked  # 사업자등록번호는 마스킹하지 않음
    assert "2026-12-01" in masked and "20회" in masked  # 날짜·횟수는 건드리지 않음
    assert {m["kind"] for m in masks} == {"rrn", "phone", "card", "email", "account"}
    assert ocr_guard.scan_pii(masked) == []
    # masks 기록에는 원문 값이 없다
    assert all(set(m.keys()) == {"kind"} for m in masks)

    # 마스킹이 실패하면(패턴이 남으면) 원문을 저장하지 않는다 (fail-closed)
    monkeypatch.setattr(ocr_guard, "mask_pii", lambda t: (t, []))
    record, _draft = ocr_guard.build_source_record(
        text="주민등록번호 900101-1234567", draft={"business": {"name": "X"}}, parser="rule"
    )
    assert record["privacy"]["source_stored"] is False
    assert record["source_text_masked"] is None and record["source_text_sha256"] is None
    assert record["pages"] == [] and record["clauses"] == []
    assert "900101-1234567" not in json.dumps(record, ensure_ascii=False)


def test_pii_phone_mask_skips_hex_ids_and_keeps_real_phones():
    # goal·case·draft ID(UUID hex) 안의 숫자열은 휴대전화가 아니다 — 가리지 않는다
    for text in (
        "goal-7c0196527955",
        "lgoal-c01151258384",
        "case-0196527955",
        "draft-0101234567",
    ):
        masked, masks = ocr_guard.mask_pii(text)
        assert masked == text and masks == []
    # 실제 휴대전화는 하이픈 유무·앞뒤 문장부호와 무관하게 그대로 가린다
    for text in (
        "연락처 01012345678",
        "010-1234-5678로 연락",
        "(010-1234-5678)",
        "연락처:010-1234-5678",
    ):
        masked, masks = ocr_guard.mask_pii(text)
        assert "010" not in masked and "1234" not in masked and "5678" not in masked
        assert masks == [{"kind": "phone"}]
        assert ocr_guard.scan_pii(masked) == []


def test_ocr_cost_limit_charges_only_paid_parser_and_rejects_over_limit(client):
    class PaidVision:
        name = "openai_vision"

        def parse(self, data, content_type, filename):
            return ParsedDocument(text="", fields={}, parser="openai_vision", warnings=[])

    old = app.state.pass_parser
    old_limits = getattr(app.state, "ocr_limits", None)
    app.state.pass_parser = PaidVision()
    app.state.ocr_limits = {"daily": 2, "monthly": 10, "cost_per_call_usd": 0.05}
    try:
        for _ in range(2):
            ok = client.post(
                "/api/passes/intake/uploads", files={"file": ("a.png", b"\x89PNG", "image/png")}
            )
            assert ok.status_code == 201, ok.text
            assert ok.json()["ocr"]["charged"] is True
        third = client.post(
            "/api/passes/intake/uploads", files={"file": ("a.png", b"\x89PNG", "image/png")}
        )
        assert third.status_code == 429
        assert third.json()["error"] == "ocr_budget_exceeded" and third.json()["kind"] == "daily"
        assert third.headers.get("Retry-After") == "3600"
        usage = client.get("/api/ocr/usage").json()
        assert usage["day_calls"] == 2 and usage["day_remaining"] == 0
        assert usage["day_limit"] == 2 and usage["month_calls"] == 2
        assert usage["est_cost_usd"] == 0.1

        # 월 한도: 장부를 새로 두고 월 1회로 막아 본다
        store = _store()
        store.delete_doc("ocr_usage", "ledger")
        app.state.ocr_limits = {"daily": 5, "monthly": 1, "cost_per_call_usd": 0.05}
        first = client.post(
            "/api/passes/intake/uploads", files={"file": ("a.png", b"\x89PNG", "image/png")}
        )
        assert first.status_code == 201
        second = client.post(
            "/api/passes/intake/uploads", files={"file": ("a.png", b"\x89PNG", "image/png")}
        )
        assert second.status_code == 429 and second.json()["kind"] == "monthly"

        # 규칙 stub은 무료 — 한도가 0이어도 올라간다
        store.delete_doc("ocr_usage", "ledger")
        app.state.pass_parser = RuleBasedParser()
        app.state.ocr_limits = {"daily": 0, "monthly": 0, "cost_per_call_usd": 0.05}
        free = client.post(
            "/api/passes/intake/uploads",
            files={"file": ("r.pdf", "업체명: F필라테스".encode(), "application/pdf")},
        )
        assert free.status_code == 201, free.text
        assert free.json()["ocr"]["charged"] is False
        assert client.get("/api/ocr/usage").json()["total_calls"] == 0
    finally:
        app.state.pass_parser = old
        if old_limits is None:
            if hasattr(app.state, "ocr_limits"):
                delattr(app.state, "ocr_limits")
        else:
            app.state.ocr_limits = old_limits


def test_contract_version_compare_diffs_fields_and_clauses(client):
    payload = {
        "pass_id": "pass-ver",
        "business": {"name": "E필라테스", "branch": "강남점"},
        "contract": {
            "product_name": "20회 이용권",
            "total_sessions": 20,
            "price": 1000000,
            "signed_on": "2026-12-01",
            "clauses": [{"clause_id": "c7", "title": "환불", "text": "원래 환불 조항"}],
        },
        "payment": {"method": "cash", "amount": 1000000, "paid_on": "2026-12-01"},
        "usage": {"used_sessions": 2, "last_used_on": "2026-12-10"},
    }
    created = client.post("/api/passes", json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["contract"]["version"] == 1

    patched = client.patch(
        "/api/passes/pass-ver",
        json={
            "expected_version": 1,
            "contract": {
                "price": 900000,
                "clauses": [
                    {"clause_id": "c7", "title": "환불", "text": "바뀐 환불 조항"},
                    {"clause_id": "c9", "title": "휴업", "text": "새 휴업 조항"},
                ],
            },
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["contract"]["version"] == 2

    versions = client.get("/api/passes/pass-ver/versions").json()
    assert [v["version"] for v in versions["versions"]] == [1, 2]

    diff = client.get("/api/passes/pass-ver/versions/compare?from=1&to=2")
    assert diff.status_code == 200, diff.text
    d = diff.json()
    assert d["from_version"] == 1 and d["to_version"] == 2
    assert d["identical"] is False
    assert d["field_changes"] == [{"field": "price", "before": 1000000, "after": 900000}]
    assert [c["clause_id"] for c in d["clauses"]["changed"]] == ["c7"]
    assert d["clauses"]["changed"][0]["before"]["text"] == "원래 환불 조항"
    assert d["clauses"]["changed"][0]["after"]["text"] == "바뀐 환불 조항"
    assert [c["clause_id"] for c in d["clauses"]["added"]] == ["c9"]
    assert d["clauses"]["removed"] == [] and d["clauses"]["unchanged"] == 0

    same = client.get("/api/passes/pass-ver/versions/compare?from=2&to=2").json()
    assert same["identical"] is True and same["field_changes"] == []
    missing = client.get("/api/passes/pass-ver/versions/compare?from=1&to=9")
    assert missing.status_code == 404 and missing.json()["error"] == "version_not_found"
    assert client.get("/api/passes/nope/versions").status_code == 404
