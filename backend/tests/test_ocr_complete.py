"""계약서 OCR 보완 12항목 (2026-12-22): Vision 원문 반환·촬영/전처리·probe·bbox·

멀티페이지 PDF·PaddleOCR 어댑터·개인정보 동의 게이트·수정 이력·정확도 하네스.
"""

from __future__ import annotations

import io
import json

import pytest
from PIL import Image, ImageDraw, ImageFilter

from app.main import app
from app.p0b import ocr_guard
from app.passes import image_prep, ocr, vision_probe
from app.passes.ocr import (
    OCR_FAILED,
    OCR_PENDING,
    OCR_RECOGNIZED,
    OCR_TEXT_LAYER,
    OCR_UNAVAILABLE,
    OpenAIVisionParser,
    PaddleOcrParser,
    RuleBasedParser,
)
from app.passes.vision_probe import probe_vision
from tests.test_goal_lifecycle import _store

CONTRACT_TEXT = """--- 1쪽 ---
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
연락처 010-1234-5678
"""


def _png(size=(400, 260), text: str | None = None, bg=(255, 255, 255)) -> bytes:
    img = Image.new("RGB", size, bg)
    draw = ImageDraw.Draw(img)
    if text:
        draw.text((20, 20), text, fill=(10, 10, 10))
    for i in range(12):
        draw.line((20, 60 + i * 12, size[0] - 20, 60 + i * 12), fill=(40, 40, 40), width=1)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


class _FakeResp:
    def __init__(self, payload: dict, status: int = 200):
        self._data = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _vision_response(text: str, fields: dict) -> _FakeResp:
    content = json.dumps({"text": text, "fields": fields}, ensure_ascii=False)
    return _FakeResp({"choices": [{"message": {"content": content}}]})


class _FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def __call__(self, req, timeout=30):
        self.calls.append({"url": req.full_url, "body": req.data})
        item = self.responses.pop(0) if self.responses else _FakeResp({"error": "no response"})
        if isinstance(item, Exception):
            raise item
        return item


# ---------------------------------------------------------------- 1. Vision 원문 text 보존


def test_vision_success_preserves_full_text_pages_and_fields(client):
    fields = {
        "business": {"name": "A필라테스", "branch": "연남점", "biz_reg_no": "123-45-67890"},
        "contract": {
            "product_name": "20회 이용권",
            "total_sessions": 20,
            "price": 1000000,
            "signed_on": "2026-12-01",
        },
        "payment": {"method": "card_installment", "amount": 1000000, "paid_on": "2026-12-01"},
    }
    opener = _FakeOpener([_vision_response(CONTRACT_TEXT, fields)])
    parser = OpenAIVisionParser("sk-test", opener=opener)
    parsed = parser.parse(_png(), "image/png", "contract.png")
    assert parsed.ocr_status == OCR_RECOGNIZED and parsed.measured is True
    assert parsed.text.strip() and "제8조 (환불)" in parsed.text  # 옛 버그: text="" 였다
    assert parsed.pages[0]["text"] == parsed.text
    assert parsed.fields["contract"]["price"] == 1000000
    # 원본 이미지 요청에는 동의 게이트가 있지만 파서 자체는 플래그만 갖는다
    assert parser.external is True and parser.paid is True

    old = app.state.pass_parser
    app.state.pass_parser = OpenAIVisionParser(
        "sk-test", opener=_FakeOpener([_vision_response(CONTRACT_TEXT, fields)])
    )
    try:
        r = client.post(
            "/api/passes/intake/uploads",
            files={"file": ("contract.png", _png(), "image/png")},
            data={"consent_external": "true"},
        )
    finally:
        app.state.pass_parser = old
    assert r.status_code == 201, r.text
    intake = r.json()
    assert intake["ocr_status"] == OCR_RECOGNIZED and intake["ocr_measured"] is True
    assert intake["ocr_engine"] == "openai_vision"
    assert "제8조 (환불)" in intake["source_text_masked"]
    assert intake["pages"][0]["text"] == intake["source_text_masked"]
    assert intake["clauses"] and intake["clauses"][0]["title"] == "환불"
    # PII 마스킹은 Vision 성공 결과에도 적용된다
    assert "010-1234-5678" not in json.dumps(intake, ensure_ascii=False)
    assert intake["ocr"]["real_ocr"] is True and intake["ocr"]["charged"] is True
    # 필드 근거가 원문 위치(쪽·문자 범위)와 연결된다
    ev = {e["field"]: e for e in intake["field_evidence"]}
    assert ev["contract.price"]["page"] == 1
    assert "1,000,000" in ev["contract.price"]["matched_text"]
    assert ev["contract.price"]["char_start"] < ev["contract.price"]["char_end"]
    assert intake["field_meta"]["contract.price"]["uncertain"] is False
    assert intake["field_meta"]["payment.method"]["uncertain"] is False


def test_vision_text_only_response_is_kept(client):
    """Vision이 JSON 문자열만 돌려줘도 원문 text가 버려지지 않는다 (옛 버그 회귀 방지)."""
    fields = {"business": {"name": "B요가"}, "contract": {"product_name": "10회 수강권"}}
    text = "업체명: B요가\n상품명: 10회 수강권\n총 횟수: 10회"
    opener = _FakeOpener([_vision_response(text, fields)])
    parsed = OpenAIVisionParser("sk-test", opener=opener).parse(_png(), "image/png", "a.png")
    assert parsed.text == text
    assert parsed.pages[0]["text"] == text
    assert parsed.fields["contract"]["product_name"] == "10회 수강권"


def test_vision_failure_is_marked_failed_not_success(client):
    import urllib.error

    def boom(req, timeout=30):
        raise urllib.error.URLError("network down")

    parsed = OpenAIVisionParser("sk-test", opener=boom).parse(_png(), "image/png", "a.png")
    assert parsed.ocr_status == OCR_FAILED and parsed.measured is False
    assert parsed.text == "" and parsed.fields == {}
    assert any("Vision 호출 실패" in w for w in parsed.warnings)

    old = app.state.pass_parser
    app.state.pass_parser = OpenAIVisionParser("sk-test", opener=boom)
    try:
        r = client.post(
            "/api/passes/intake/uploads",
            files={"file": ("a.png", _png(), "image/png")},
            data={"consent_external": "true"},
        )
    finally:
        app.state.pass_parser = old
    assert r.status_code == 201
    intake = r.json()
    assert intake["ocr_status"] == OCR_FAILED and intake["ocr_measured"] is False
    assert intake["draft"] == {}
    assert intake["ocr"]["real_ocr"] is False


# ---------------------------------------------------------------- 2·3. 이미지 전처리


def test_image_preprocess_exif_rotate_resize_blur_and_crop():
    # EXIF orientation 6 (세로로 찍힌 사진) → 픽셀 회전으로 가로/세로가 바뀐다
    img = Image.new("RGB", (300, 500), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(40, 460, 14):
        draw.line((20, y, 280, y), fill=(20, 20, 20), width=2)
    exif = img.getexif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif, quality=95)
    out, q = image_prep.preprocess_image(buf.getvalue(), "image/jpeg")
    assert q["exif_rotated"] is True and "exif_transpose" in q["applied"]
    assert q["original_size"] == [300, 500]
    assert q["processed_size"] == [500, 300]
    assert q["is_blurry"] is False
    assert q["retake_recommended"] is False
    assert Image.open(io.BytesIO(out)).size == (500, 300)

    # 큰 이미지는 긴 변 기준으로 줄인다
    big = Image.new("RGB", (3000, 1000), (255, 255, 255))
    b = io.BytesIO()
    big.save(b, format="PNG")
    _, q2 = image_prep.preprocess_image(b.getvalue(), "image/png", max_dim=1200)
    assert q2["resized"] is True and max(q2["processed_size"]) == 1200

    # 흐린 사진은 blur 점수가 낮고 재촬영을 권한다
    sharp = Image.open(io.BytesIO(_png(size=(600, 400))))
    blurred = sharp.filter(ImageFilter.GaussianBlur(radius=6))
    bb = io.BytesIO()
    blurred.save(bb, format="PNG")
    _, q3 = image_prep.preprocess_image(bb.getvalue(), "image/png")
    _, q4 = image_prep.preprocess_image(_png(size=(600, 400)), "image/png")
    assert q3["blur_score"] < q4["blur_score"]
    assert q3["is_blurry"] is True and q3["retake_recommended"] is True
    assert q3["warnings"] and "흐려" in q3["warnings"][0]

    # 가장자리까지 글자가 닿으면 잘렸을 수 있다고 본다
    cut = Image.new("RGB", (400, 300), (255, 255, 255))
    d = ImageDraw.Draw(cut)
    for x in range(0, 400):
        d.point((x, 0), fill=(0, 0, 0))
        d.point((x, 1), fill=(0, 0, 0))
    cb = io.BytesIO()
    cut.save(cb, format="PNG")
    _, q5 = image_prep.preprocess_image(cb.getvalue(), "image/png")
    assert q5["possibly_cropped"] is True
    assert any("잘렸" in w for w in q5["warnings"])


def test_rule_parser_on_photo_does_not_pretend_ocr_success(client):
    parsed = RuleBasedParser().parse(_png(), "image/png", "photo.png")
    assert parsed.ocr_status == OCR_PENDING and parsed.measured is False
    assert parsed.text == "" and parsed.fields == {}
    assert any("실제 OCR 엔진이 실행되지 않아" in w for w in parsed.warnings)

    r = client.post(
        "/api/passes/intake/uploads", files={"file": ("photo.png", _png(), "image/png")}
    )
    assert r.status_code == 201, r.text
    intake = r.json()
    assert intake["ocr_status"] == OCR_PENDING and intake["ocr_measured"] is False
    assert intake["parser"] == "rule" and intake["draft"] == {}
    assert intake["ocr"]["real_ocr"] is False and intake["ocr"]["charged"] is False
    # 품질 정보는 별도로 남는다 (OCR 성공 여부와 섞지 않는다)
    assert intake["quality"]["processed_size"]
    assert intake["field_meta"]["contract.product_name"]["uncertain"] is True
    assert intake["field_meta"]["contract.product_name"]["reason"] == "missing"


# ---------------------------------------------------------------- 10. 동의 게이트


def test_external_vision_requires_consent_before_send_and_charge(client):
    fields = {"business": {"name": "A필라테스"}}
    opener = _FakeOpener([_vision_response("업체명: A필라테스", fields)])
    old = app.state.pass_parser
    app.state.pass_parser = OpenAIVisionParser("sk-test", opener=opener)
    try:
        blocked = client.post(
            "/api/passes/intake/uploads", files={"file": ("a.png", _png(), "image/png")}
        )
        assert blocked.status_code == 428
        assert blocked.json()["error"] == "external_ocr_consent_required"
        assert opener.calls == []  # 네트워크 호출 0
        assert client.get("/api/ocr/usage").json()["total_calls"] == 0  # 비용 차감 0

        ok = client.post(
            "/api/passes/intake/uploads",
            files={"file": ("a.png", _png(), "image/png")},
            data={"consent_external": "true"},
        )
        assert ok.status_code == 201, ok.text
        assert len(opener.calls) == 1
        assert ok.json()["ocr"]["consent_external"] is True
        assert client.get("/api/ocr/usage").json()["total_calls"] == 1
    finally:
        app.state.pass_parser = old


# ---------------------------------------------------------------- 5·6. 멀티페이지 PDF·bbox


def _make_pdf(pages: list[dict]) -> bytes:
    """pages: [{"text": str} | {"blank": True}] — 공용 생성기로 실제 텍스트층 PDF를 만든다."""
    from tests._v15_helpers import make_pdf as _make_text_pdf

    return _make_text_pdf([None if spec.get("blank") else spec["text"] for spec in pages])


def test_multipage_pdf_splits_text_layer_and_pending_scan(client):
    data = _make_pdf([{"text": CONTRACT_TEXT}, {"blank": True}])
    parsed = RuleBasedParser().parse(data, "application/pdf", "multi.pdf")
    assert len(parsed.pages) == 2
    assert parsed.pages[0]["ocr_status"] == OCR_TEXT_LAYER
    assert parsed.pages[0]["source"] == "text_layer"
    assert parsed.pages[0]["width"] == 595 and parsed.pages[0]["height"] == 842
    assert parsed.pages[0]["lines"] and parsed.pages[0]["lines"][0]["bbox"]
    assert parsed.pages[1]["ocr_status"] == OCR_PENDING and parsed.pages[0]["text"]
    assert parsed.ocr_status == OCR_TEXT_LAYER and parsed.measured is False
    assert any("2쪽은 스캔" in w for w in parsed.warnings)

    r = client.post(
        "/api/passes/intake/uploads", files={"file": ("multi.pdf", data, "application/pdf")}
    )
    assert r.status_code == 201, r.text
    intake = r.json()
    assert intake["page_count"] == 2 and intake["page_source"] == "document_pages"
    assert [p["ocr_status"] for p in intake["pages"]] == [OCR_TEXT_LAYER, OCR_PENDING]
    # 텍스트층 줄 bbox가 실제 좌표로 보존된다
    line = intake["pages"][0]["lines"][0]
    assert line["bbox"] and len(line["bbox"]) == 4
    clause = intake["clauses"][0]
    assert clause["title"] == "환불"
    assert clause["bbox"] is not None and clause["page_width"] == 595
    assert clause["char_start"] < clause["char_end"]
    # PDF 폰트가 비분리 하이픈(U+2011)을 써도 날짜·전화번호를 정상 인식·마스킹한다
    assert intake["draft"]["contract"]["signed_on"] == "2026-12-01"
    assert "2026‑12‑01" not in json.dumps(intake, ensure_ascii=False)
    assert (
        "010-1234-5678" not in json.dumps(intake, ensure_ascii=False)
        or "*" in intake["source_text_masked"]
    )


def test_vision_pdf_ocrs_only_scanned_pages(client):
    data = _make_pdf(
        [
            {"text": "업체명: A필라테스\n상품명: 20회 이용권\n제1조 (목적) 계약 내용"},
            {"blank": True},
        ]
    )
    page2_text = "총 횟수: 20회\n계약 금액: 1,000,000원\n제8조 (환불) 남은 이용료를 환급한다."
    page2_fields = {
        "contract": {"total_sessions": 20, "price": 1000000},
    }
    opener = _FakeOpener([_vision_response(page2_text, page2_fields)])
    parsed = OpenAIVisionParser("sk-test", opener=opener, dpi=72).parse(
        data, "application/pdf", "scan.pdf"
    )
    assert len(opener.calls) == 1  # 텍스트 있는 1쪽은 Vision으로 보내지 않는다
    assert [p["ocr_status"] for p in parsed.pages] == [OCR_TEXT_LAYER, OCR_RECOGNIZED]
    assert parsed.pages[1]["source"] == "ocr" and parsed.pages[1]["text"] == page2_text
    assert parsed.ocr_status == OCR_RECOGNIZED and parsed.measured is True
    assert parsed.fields["contract"]["total_sessions"] == 20
    assert parsed.fields["contract"]["price"] == 1000000
    assert "제1조 (목적)" in parsed.text and "제8조 (환불)" in parsed.text


# ---------------------------------------------------------------- 7. PaddleOCR 어댑터


def test_paddle_adapter_missing_is_unavailable_not_success(monkeypatch):
    monkeypatch.setattr(PaddleOcrParser, "available", staticmethod(lambda: False))
    parsed = PaddleOcrParser().parse(_png(), "image/png", "a.png")
    assert parsed.ocr_status == OCR_UNAVAILABLE and parsed.measured is False
    assert parsed.text == "" and parsed.fields == {}
    assert "pip install paddleocr paddlepaddle" in parsed.warnings[0]
    assert "Apache-2.0" in parsed.warnings[0]


class _FakePaddleEngine:
    def __init__(self):
        self.called = 0

    def ocr(self, arr, cls=True):
        self.called += 1
        return [
            [
                [[[20, 20], [220, 20], [220, 45], [20, 45]], ["업체명: A필라테스 연남점", 0.98]],
                [[[20, 55], [260, 55], [260, 80], [20, 80]], ["상품명: 20회 이용권", 0.91]],
                [[[20, 90], [300, 90], [300, 115], [20, 115]], ["총 횟수: 20회", 0.42]],
                [
                    [[20, 125], [400, 125], [400, 150], [20, 150]],
                    ["제8조 (환불) 남은 이용료를 환급한다.", 0.95],
                ],
            ]
        ]


def test_paddle_fake_installed_preserves_bbox_lines_and_low_confidence(client):
    engine = _FakePaddleEngine()
    parser = PaddleOcrParser(engine_factory=lambda: engine)
    old = app.state.pass_parser
    app.state.pass_parser = parser
    try:
        r = client.post(
            "/api/passes/intake/uploads",
            files={"file": ("contract.png", _png(size=(500, 300)), "image/png")},
        )
    finally:
        app.state.pass_parser = old
    assert r.status_code == 201, r.text
    intake = r.json()
    assert engine.called == 1
    assert intake["ocr_status"] == OCR_RECOGNIZED and intake["ocr_measured"] is True
    assert intake["ocr_engine"] == "paddleocr"
    assert intake["ocr"]["charged"] is False and intake["ocr"]["external"] is False
    page = intake["pages"][0]
    assert page["lines"][0]["bbox"] == [20.0, 20.0, 220.0, 45.0]
    assert page["lines"][2]["confidence"] == 0.42
    assert intake["draft"]["business"]["name"] == "A필라테스"
    assert intake["draft"]["contract"]["total_sessions"] == 20
    # 낮은 신뢰(0.42 < 0.75) 필드는 불확실로 표시
    meta = intake["field_meta"]["contract.total_sessions"]
    assert meta["uncertain"] is True and meta["reason"] == "low_confidence"
    ev = {e["field"]: e for e in intake["field_evidence"]}
    assert (
        ev["contract.total_sessions"]["bbox"]
        and ev["contract.total_sessions"]["confidence"] == 0.42
    )
    # 조항 bbox는 줄 bbox의 합집합
    clause = intake["clauses"][0]
    assert clause["title"] == "환불" and clause["bbox"][0] == 20.0


# ---------------------------------------------------------------- 4. probe 계약


def test_vision_probe_dry_run_and_live_contract():
    # 키 없음 → 호출 없음, 미검증
    no_key = probe_vision("", "gpt-6-luna", live=True)
    assert no_key["status"] == "unverified" and no_key["live_call"] is False

    # dry-run → 네트워크 없음, 미검증
    opener = _FakeOpener([])
    dry = probe_vision("sk-test", "gpt-6-luna", live=False, opener=opener)
    assert dry["status"] == "unverified" and dry["verified"] is False
    assert dry["live_call"] is False and opener.calls == []
    assert dry["dry_run"]["request_contract"]["model"] == "gpt-6-luna"

    # live: 모델 목록 + 최소 Vision 요청 성공 → supported
    ok_opener = _FakeOpener(
        [
            _FakeResp({"data": [{"id": "gpt-6-luna"}]}),
            _FakeResp({"choices": [{"message": {"content": '{"ok": true}'}}]}),
        ]
    )
    ok = probe_vision("sk-test", "gpt-6-luna", live=True, opener=ok_opener)
    assert ok["status"] == "supported" and ok["verified"] is True and ok["live_call"] is True
    assert len(ok_opener.calls) == 2

    # 모델 목록에 없음 → unsupported
    miss = probe_vision(
        "sk-test",
        "gpt-6-luna",
        live=True,
        opener=_FakeOpener([_FakeResp({"data": [{"id": "other"}]})]),
    )
    assert miss["status"] == "unsupported" and miss["verified"] is False

    # Vision 요청 거절(400) → unsupported
    rej = probe_vision(
        "sk-test",
        "gpt-6-luna",
        live=True,
        opener=_FakeOpener(
            [
                _FakeResp({"data": [{"id": "gpt-6-luna"}]}),
                _FakeResp({"error": {"message": "vision not supported"}}, status=400),
            ]
        ),
    )
    assert rej["status"] == "unsupported"

    # 인증 실패 → error
    auth = probe_vision(
        "sk-bad",
        "gpt-6-luna",
        live=True,
        opener=_FakeOpener([_FakeResp({"error": "bad key"}, status=401)]),
    )
    assert auth["status"] == "error"


def test_vision_probe_sends_max_completion_tokens_not_max_tokens():
    """gpt-6-luna 같은 최신 모델은 max_tokens를 400으로 거절할 수 있다 (#113 남은 점검)."""
    opener = _FakeOpener(
        [
            _FakeResp({"data": [{"id": "gpt-6-luna"}]}),
            _FakeResp({"choices": [{"message": {"content": '{"ok": true}'}}]}),
        ]
    )
    ok = probe_vision("sk-test", "gpt-6-luna", live=True, opener=opener)
    assert ok["status"] == "supported" and ok["verified"] is True
    sent = json.loads(opener.calls[1]["body"])
    assert "max_tokens" not in sent and "temperature" not in sent
    assert sent["max_completion_tokens"] == vision_probe.VISION_MAX_OUTPUT_TOKENS
    # 생각 토큰도 이 한도에 들어가므로 16처럼 답이 나오기 전에 끊길 값은 쓰지 않는다
    assert sent["max_completion_tokens"] >= 256
    assert ok["steps"][-1]["token_field"] == "max_completion_tokens"


def test_vision_probe_falls_back_to_max_tokens_for_older_models():
    opener = _FakeOpener(
        [
            _FakeResp({"data": [{"id": "gpt-4o-mini"}]}),
            _FakeResp(
                {
                    "error": {
                        "message": (
                            "Unsupported parameter: 'max_completion_tokens' is not supported "
                            "with this model. Use 'max_tokens' instead."
                        )
                    }
                },
                status=400,
            ),
            _FakeResp({"choices": [{"message": {"content": '{"ok": true}'}}]}),
        ]
    )
    got = probe_vision("sk-test", "gpt-4o-mini", live=True, opener=opener)
    assert got["status"] == "supported" and len(opener.calls) == 3
    first = json.loads(opener.calls[1]["body"])
    second = json.loads(opener.calls[2]["body"])
    assert "max_completion_tokens" in first and "max_tokens" not in first
    assert second["max_tokens"] == vision_probe.VISION_MAX_OUTPUT_TOKENS
    assert "max_completion_tokens" not in second
    assert got["steps"][-1]["token_field"] == "max_tokens"


def test_vision_probe_does_not_retry_on_other_400_errors():
    opener = _FakeOpener(
        [
            _FakeResp({"data": [{"id": "gpt-6-luna"}]}),
            _FakeResp({"error": {"message": "model does not support image input"}}, status=400),
        ]
    )
    rej = probe_vision("sk-test", "gpt-6-luna", live=True, opener=opener)
    assert rej["status"] == "unsupported" and len(opener.calls) == 2


def test_ocr_capability_endpoint_is_honest_about_unverified(client):
    r = client.get("/api/ocr/capability")
    assert r.status_code == 200
    cap = r.json()
    assert cap["vision"]["verified"] is False and cap["vision"]["status"] == "unverified"
    assert cap["rule_stub"]["is_real_ocr"] is False
    assert cap["paddleocr"]["license"] == "Apache-2.0"
    assert "installed" in cap["paddleocr"]
    assert cap["privacy"]["consent_gate"] is True
    assert cap["consent_required_for_external"] is True
    # 실제 키가 없는 테스트 환경에서는 Vision을 고르지 않는다
    assert cap["parser"] in {"rule", "paddleocr"}
    assert cap["external"] is False


# ---------------------------------------------------------------- 9. 불확실 표시·수정 이력·API


def test_uncertain_fields_user_edits_and_ocr_record_api(client):
    # 상품명·가격이 빠진 짧은 계약서
    text = (
        "업체명: D필라테스\n총 횟수: 15회\n계약일: 2026-12-05\n결제방식: 현금\n"
        "납부 금액: 300,000원\n결제일: 2026-12-05\n제3조 (환불) 7일 이내 환급.\n"
    )
    up = client.post(
        "/api/passes/intake/uploads",
        files={"file": ("short.pdf", text.encode(), "application/pdf")},
    )
    assert up.status_code == 201, up.text
    intake = up.json()
    meta = intake["field_meta"]
    assert meta["contract.product_name"]["uncertain"] is True
    assert meta["contract.product_name"]["reason"] == "missing"
    assert meta["contract.price"]["reason"] == "missing"
    # 규칙 텍스트층에서 읽은 값은 실제 OCR이 아니므로 확인 필요로 표시
    assert meta["business.name"]["uncertain"] is True
    assert meta["business.name"]["reason"] == "unverified_not_ocr"

    confirmed = client.post(
        f"/api/passes/intake/{intake['intake_id']}/confirm",
        json={
            "contract": {"product_name": "15회 이용권", "price": 300000},
        },
    )
    assert confirmed.status_code == 201, confirmed.text
    pass_id = confirmed.json()["pass_id"]

    rec = client.get(f"/api/passes/{pass_id}/ocr-record").json()
    assert rec["has_record"] is True and rec["ocr"]["measured"] is False
    assert rec["ocr"]["status"] in {OCR_TEXT_LAYER, "stub_text"}
    assert rec["source_text_masked"] and "제3조 (환불)" in rec["source_text_masked"]
    edits = {e["field"]: e for e in rec["edits"]}
    assert edits["contract.product_name"]["before"] is None
    assert edits["contract.product_name"]["after"] == "15회 이용권"
    assert edits["contract.price"]["after"] == 300000
    assert all(e["via"] == "intake_confirm" for e in rec["edits"])
    assert rec["revisions"] and rec["revisions"][0]["edits"]

    # 등록 뒤 수정도 이력에 남는다
    patch = client.patch(
        f"/api/passes/{pass_id}",
        json={"expected_version": 1, "contract": {"price": 280000}},
    )
    assert patch.status_code == 200, patch.text
    rec2 = client.get(f"/api/passes/{pass_id}/ocr-record").json()
    via_patch = [e for e in rec2["edits"] if e.get("via") == "pass_patch"]
    assert via_patch and via_patch[-1]["field"] == "contract.price"
    assert via_patch[-1]["before"] == 300000 and via_patch[-1]["after"] == 280000


# ---------------------------------------------------------------- 11. 정확도 하네스


def test_accuracy_harness_cer_exact_match_and_honest_flags():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "ocr_accuracy.py"
    spec = importlib.util.spec_from_file_location("ocr_accuracy", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.edit_distance("abc", "abd") == 1
    assert mod.cer("abc", "abd") == round(1 / 3, 6)
    assert mod.cer("가 나", "가  나") == 0.0
    assert mod.cer("", "x") == 1.0

    gold = {"contract.price": 1000000, "business.name": "A필라테스"}
    exact = mod.field_exact_match(
        gold, {"contract": {"price": 1000000}, "business": {"name": "A필라테스"}}
    )
    assert exact["matched"] == 2 and exact["accuracy"] == 1.0
    wrong = mod.field_exact_match(gold, {"contract": {"price": 900000}, "business": {"name": "B"}})
    assert wrong["matched"] == 0 and wrong["per_field"]["business.name"] is False

    report = mod.evaluate("rule_text")
    assert report["samples_synthetic"] is True
    assert report["real_ocr_executed"] is False and report["measured"] is False
    assert report["mode"] == "sample_text_extraction_rule_stub"
    assert report["summary"]["samples"] == 3 and report["summary"]["ran"] == 3
    assert report["summary"]["field_exact_total"] > 10
    # 샘플 1의 금액·할부는 규칙 추출로 정확히 맞는다
    s1 = next(s for s in report["samples"] if s["sample_id"] == "ko-syn-01")
    assert s1["field_exact"]["per_field"]["contract.price"] is True
    assert s1["field_exact"]["per_field"]["payment.installment.months"] is True

    # PaddleOCR 미설치 환경이면 실제 측정을 하지 않고 not_run으로 남긴다
    if not PaddleOcrParser.available():
        missing = mod.evaluate("paddleocr")
        assert missing["real_ocr_executed"] is False
        assert all(s["status"] == "not_run" for s in missing["samples"])
        assert "paddleocr" in missing["samples"][0]["reason"].lower()
    # Vision은 옵션 없이 절대 호출하지 않는다
    no_vision = mod.evaluate("openai_vision")
    assert no_vision["real_ocr_executed"] is False
    assert all(s["status"] == "not_run" for s in no_vision["samples"])


def test_bbox_helpers_and_fail_closed_still_hold():
    record, draft = ocr_guard.build_source_record(
        text="", draft={"business": {"name": "X"}}, parser="no_text"
    )
    assert record["page_count"] == 0 and record["pages"] == []
    assert record["field_meta"]["business.name"]["uncertain"] is True
    assert record["field_meta"]["business.name"]["reason"] == "unverified_not_located"
    record2, _ = ocr_guard.build_source_record(
        text="업체명: X",
        draft={"business": {"name": "X"}},
        parser="rule",
        ocr_status="stub_text",
        measured=False,
    )
    assert record2["ocr"]["measured"] is False and record2["ocr"]["verified"] is False
    assert record2["field_meta"]["business.name"]["reason"] == "unverified_not_ocr"


def test_diff_draft_only_reports_real_changes():
    before = {"business": {"name": "A"}, "contract": {"price": None, "total_sessions": 10}}
    after = {"business": {"name": "A"}, "contract": {"price": 0, "total_sessions": 12}}
    changes = ocr_guard.diff_draft(before, after)
    by_field = {c["field"]: c for c in changes}
    assert set(by_field) == {"contract.price", "contract.total_sessions"}
    assert by_field["contract.price"]["before"] is None and by_field["contract.price"]["after"] == 0
    assert ocr_guard.diff_draft(before, before) == []


def test_parser_meta_and_make_parser_rule_when_no_key():
    class S:
        openai_api_key = ""
        ocr_engine = "auto"
        openai_vision_model = "gpt-6-luna"
        ocr_paddle_lang = "korean"

    parser = ocr.make_parser(S())
    assert isinstance(parser, PaddleOcrParser if PaddleOcrParser.available() else RuleBasedParser)
    meta = ocr.parser_meta(parser)
    assert meta["external"] is False


def test_vision_pdf_parse_fallback_on_broken_pdf():
    parsed = OpenAIVisionParser("sk-test", opener=_FakeOpener([])).parse(
        "업체명: Z필라테스".encode(), "application/pdf", "fake.pdf"
    )
    assert parsed.parser == "rule_pdf"
    assert parsed.fields["business"]["name"] == "Z필라테스"
    assert parsed.measured is False


@pytest.mark.parametrize("content_type", ["image/jpeg", "image/png", "image/webp"])
def test_rule_parser_never_returns_fields_for_images(content_type):
    parsed = RuleBasedParser().parse(b"\xff\xd8\xff\xe0garbage", content_type, "x")
    assert parsed.fields == {} and parsed.ocr_status == OCR_PENDING


def test_upload_intake_quality_warnings_flow_to_frontend_fields(client):
    blurry = Image.open(io.BytesIO(_png(size=(600, 400)))).filter(
        ImageFilter.GaussianBlur(radius=8)
    )
    b = io.BytesIO()
    blurry.save(b, format="PNG")
    r = client.post(
        "/api/passes/intake/uploads", files={"file": ("blur.png", b.getvalue(), "image/png")}
    )
    assert r.status_code == 201, r.text
    intake = r.json()
    assert intake["quality"]["is_blurry"] is True
    assert intake["quality"]["retake_recommended"] is True
    assert intake["quality_warnings"] and any("흐려" in w for w in intake["quality_warnings"])
    assert any("흐려" in w for w in intake["warnings"])
    # 품질 경고가 있어도 OCR 성공으로 바뀌지는 않는다
    assert intake["ocr_measured"] is False and intake["ocr_status"] == OCR_PENDING
    # finally: 사용하지 않은 helper 경고 정리
    assert _store() is not None


def test_pii_masking_catches_unicode_hyphens_and_digits_only_phone():
    text = (
        "연락처 010\u20111234\u20115678 / 주민 900101\u20101234567 / 계좌 110\u2011123\u2011456789"
    )
    masked, masks = ocr_guard.mask_pii(text)
    assert "010\u20111234\u20115678" not in masked
    assert "900101\u20101234567" not in masked
    assert "110\u2011123\u2011456789" not in masked
    assert {m["kind"] for m in masks} == {"phone", "rrn", "account"}
    assert ocr_guard.scan_pii(masked) == []
    plain, _ = ocr_guard.mask_pii("연락처 01012345678")
    assert "01012345678" not in plain
