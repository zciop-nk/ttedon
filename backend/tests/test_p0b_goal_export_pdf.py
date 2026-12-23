"""E04 · 수행 기록 PDF 실제 파일 생성·다운로드 검증.

생성한 PDF를 pypdf로 다시 열어 한글·섹션·금액/날짜·마스킹·쪽 번호·페이지 넘김을 확인한다.
"""

import io
import re
import types
import uuid

from pypdf import PdfReader

from app.p0b import goal_tools as gt
from app.tasks import lifecycle as lc
from tests.test_flow import CLOSURE
from tests.test_goal_lifecycle import _action_case, _goal, _store


def _pdf_text(content: bytes) -> tuple[list[str], str]:
    reader = PdfReader(io.BytesIO(content))
    pages = [p.extract_text() or "" for p in reader.pages]
    return pages, "\n".join(pages)


def _make_pdf_goal(client):
    case = _action_case(client)
    g = _goal(client, case["case_id"])
    return g["goal_id"], case["case_id"]


def test_pdf_export_returns_real_korean_pdf_with_all_sections(client):
    gid, _ = _make_pdf_goal(client)
    store = _store()
    ver, doc = lc.get_goal(store, gid)
    doc["history"].append(
        {
            "at": "2026-12-22T09:00:00+09:00",
            "message": "연락처 010-1234-5678, 주민등록번호 900101-1234567",
        }
    )
    store.put_doc(lc.KIND, gid, doc, expected_version=ver)

    r = client.get(f"/api/goals/{gid}/export?format=pdf")
    assert r.status_code == 200, r.text[:300]
    assert r.headers["content-type"] == "application/pdf"
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment;") and cd.endswith(f'ttedon-record-{gid}.pdf"')
    assert r.headers["cache-control"] == "no-store"
    assert int(r.headers["content-length"]) == len(r.content)
    assert r.content.startswith(b"%PDF-") and len(r.content) > 20_000

    pages, text = _pdf_text(r.content)
    assert len(pages) >= 1
    assert re.search(r"[가-힣]{4,}", text)  # 한글이 extract 가능하게 임베드됐다
    for needle in (
        "선결제 이용권 환불 끝까지 챙기기",
        "수행 기록 · 승인 대기",
        "요약",
        "사건 정보",
        "금액·날짜",
        "진행 단계",
        "승인 이력",
        "처리 기록",
        "타임라인",
        "A필라테스",
        "1,920,000원",
        "1,600,000원",
        "2,400,000원",
        "2026-12-25",
        "installment_act 제16조 제2항",
        "승인 대기",
    ):
        assert needle in text, needle
    # 쪽 번호는 실제 전체 쪽 수로 채워진다 (None·{nb}가 남지 않음)
    assert f"1/{len(pages)}쪽" in pages[0]
    assert f"{len(pages)}/{len(pages)}쪽" in pages[-1]
    assert "None쪽" not in text and "{nb}" not in text
    # 개인정보 원문은 PDF 어디에도 없다 (마스킹만 남음)
    assert "010-1234-5678" not in text and "900101-1234567" not in text
    assert "***-****-****" in text and "******-*******" in text
    assert "개인정보 마스킹 적용" in pages[0]


def test_pdf_amounts_and_dates_match_stored_records(client):
    gid, cid = _make_pdf_goal(client)
    out = client.get(f"/api/goals/{gid}/export").json()
    doc = out["document"]
    assert doc["goal_id"] == gid and doc["cases"] and doc["cases"][0]["case_id"] == cid
    case = _store().get_case(cid)
    got_amounts = {(a["label"], a["value"]) for a in doc["amounts"]}
    assert ("남은 이용권 환산액", case.money.unused_value) in got_amounts
    assert ("남은 할부 원금", case.money.remaining_installment_principal) in got_amounts
    assert ("계약 금액", 2_400_000) in got_amounts
    assert all(int(a["value"]) >= 0 for a in doc["amounts"])

    pdf = client.get(f"/api/goals/{gid}/export?format=pdf").content
    _, text = _pdf_text(pdf)
    for a in doc["amounts"]:
        assert f"{int(a['value']):,}원" in text
    for d in doc["dates"]:
        assert str(d["date"])[:10] in text


def test_export_goal_id_that_looks_like_phone_is_not_masked(client, monkeypatch):
    # UUID hex 12자리에 019-652-7955처럼 보이는 숫자열이 와도 goal_id는 개인정보가 아니다
    case = _action_case(client)
    fixed = uuid.UUID(hex="7c0196527955" + "0" * 20)
    monkeypatch.setattr(lc, "uuid", types.SimpleNamespace(uuid4=lambda: fixed))
    g = _goal(client, case["case_id"])
    gid = g["goal_id"]
    assert gid == "goal-7c0196527955"

    doc = client.get(f"/api/goals/{gid}/export").json()["document"]
    assert doc["goal_id"] == gid
    assert doc["cases"] and doc["cases"][0]["case_id"] == case["case_id"]

    pdf = client.get(f"/api/goals/{gid}/export?format=pdf").content
    _, text = _pdf_text(pdf)
    assert gid in text


def test_pdf_contains_evidence_and_approval_history(client):
    gid, cid = _make_pdf_goal(client)
    out = client.get(f"/api/goals/{gid}/export").json()["document"]
    ev_tools = {e["tool"] for e in out["evidence"]}
    assert {"get_contract", "get_payments", "get_usage", "search_rules", "read_source"} <= ev_tools
    assert any(
        e.get("tool") == "citation" and "art" in str(e.get("detail")) for e in out["evidence"]
    )
    assert len(out["approvals"]) == 2
    assert {a["route"] for a in out["approvals"]} == {"card_company", "business"}
    assert all(a["status"] == "pending_approval" for a in out["approvals"])
    assert out["records"] and {r["kind"] for r in out["records"]} >= {"notice_received", "decided"}

    # 승인 뒤에는 승인 이력·모의 발송함 시각이 기록에 반영된다
    g = client.get(f"/api/goals/{gid}").json()
    first = g["approval"]["draft_ids"][0]
    assert client.post(f"/api/drafts/{first}/approve").status_code in (200, 201)
    after = client.get(f"/api/goals/{gid}/export").json()["document"]
    approved = next(a for a in after["approvals"] if a["draft_id"] == first)
    assert approved["status"] == "mock_sent" and approved["outbox_saved_at"]
    pdf = client.get(f"/api/goals/{gid}/export?format=pdf").content
    _, text = _pdf_text(pdf)
    assert first in text and "모의 발송함" in text


def test_pdf_flows_to_multiple_pages_and_repeats_header_footer(client):
    gid, _ = _make_pdf_goal(client)
    store = _store()
    ver, doc = lc.get_goal(store, gid)
    for i in range(70):
        doc["history"].append(
            {
                "at": f"2026-12-22T10:{i // 60:02d}:{i % 60:02d}+09:00",
                "message": f"반복 타임라인 기록 {i:03d} — 페이지 넘김 확인용 긴 문장입니다",
            }
        )
    store.put_doc(lc.KIND, gid, doc, expected_version=ver)
    r = client.get(f"/api/goals/{gid}/export?format=pdf")
    assert r.status_code == 200
    pages, text = _pdf_text(r.content)
    assert len(pages) >= 3
    assert f"1/{len(pages)}쪽" in pages[0]
    assert f"2/{len(pages)}쪽" in pages[1]
    assert "선결제 이용권 환불 끝까지 챙기기 · 수행 기록" in pages[1]  # 페이지 머리글 반복
    assert "타임라인" in pages[1] or "타임라인" in pages[2]  # 표 머리글 반복
    # 타임라인은 최근 40개(0030~0069)를 담는다
    assert "반복 타임라인 기록 030" in text and "반복 타임라인 기록 069" in text
    assert "반복 타임라인 기록 000" not in text


def test_pdf_empty_state_and_hold_goal_still_renders(client):
    # 출처 미확인 → HOLD 사건: 요청서·승인은 없지만 PDF는 빈 상태 문구와 함께 정상 생성
    r = client.post(
        "/api/notices", json={"pass_id": "pass-a", "body": CLOSURE, "channel": "manual"}
    )
    case = client.get(r.json()["case_url"]).json()
    assert case["decision"] == "HOLD"
    g = _goal(client, case["case_id"])
    resp = client.get(f"/api/goals/{g['goal_id']}/export?format=pdf")
    assert resp.status_code == 200 and resp.content.startswith(b"%PDF-")
    pages, text = _pdf_text(resp.content)
    assert "승인 기록이 없어요" in text
    assert f"1/{len(pages)}쪽" in pages[0]
    assert "A필라테스" in text


def test_pdf_export_errors_are_explicit(client, monkeypatch):
    missing = client.get("/api/goals/nope/export?format=pdf")
    assert missing.status_code == 404 and missing.json()["error"] == "goal_not_found"

    gid, _ = _make_pdf_goal(client)
    from app.reports import pdf as report_pdf

    def no_font():
        raise report_pdf.PdfFontMissing("font missing")

    monkeypatch.setattr(report_pdf, "font_path", no_font)
    r = client.get(f"/api/goals/{gid}/export?format=pdf")
    assert r.status_code == 500 and r.json()["error"] == "pdf_font_missing"

    monkeypatch.setattr(report_pdf, "render_pdf", lambda doc: (_ for _ in ()).throw(RuntimeError()))
    r2 = client.get(f"/api/goals/{gid}/export?format=pdf")
    assert r2.status_code == 500 and r2.json()["error"] == "pdf_generation_failed"


def test_pdf_rights_text_has_disclaimer_and_no_legal_claim(client):
    gid, _ = _make_pdf_goal(client)
    pdf = client.get(f"/api/goals/{gid}/export?format=pdf").content
    _, text = _pdf_text(pdf)
    assert "법적 효력 문서가 아니에요" in text
    assert "확인되지 않은 사실이나 수행하지 않은 일은 담지 않았어요" in text


def test_export_json_still_backward_compatible(client):
    gid, _ = _make_pdf_goal(client)
    out = client.get(f"/api/goals/{gid}/export").json()
    assert out["report_version"] == "1.0"
    assert out["markdown"].startswith("# ") and "## 타임라인" in out["markdown"]
    assert "<!doctype html>" in out["html"]
    md = client.get(f"/api/goals/{gid}/export?format=markdown")
    assert md.headers["content-type"].startswith("text/markdown")
    html = client.get(f"/api/goals/{gid}/export?format=html")
    assert html.headers["content-type"].startswith("text/html")
    # 문서 구조화 데이터는 build_export 직접 호출과 같다
    direct = gt.build_export(_store(), gid)
    assert direct["document"]["goal_id"] == gid and direct["sections"]
