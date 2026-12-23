"""v15 테스트 공용 도우미 (테스트 파일 아님)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.api.deps import get_store
from app.main import app

# 런타임 PDF 생성기(app/reports/pdf.py)와 같은 번들 한글 폰트(OFL)를 쓴다. CI 러너에 시스템 한글
# 폰트가 없어도 테스트 PDF를 만들 수 있다.
FONT_FILE = (
    Path(__file__).resolve().parents[1] / "app" / "reports" / "fonts" / "NanumGothic-Regular.ttf"
)


def store_of():
    return app.dependency_overrides[get_store]()


def make_pdf(pages: list[str | None]) -> bytes:
    """pages: 문자열(한 쪽 텍스트) 또는 None(빈 쪽). fpdf2로 실제 텍스트층 PDF를 만든다."""
    from fpdf import FPDF

    pdf = FPDF(unit="pt", format=(595, 842))
    pdf.add_font("Nanum", "", str(FONT_FILE))
    pdf.set_font("Nanum", size=11)
    for text in pages:
        pdf.add_page()
        if text:
            for i, line in enumerate(text.splitlines()):
                pdf.text(60, 80 + i * 16, line)
    return bytes(pdf.output())


CONTRACT_TEXT = (
    "계약서\n"
    "업체명: A필라테스 연남점\n"
    "사업자등록번호: 000-00-00001\n"
    "계약번호: CT-2026-0920\n"
    "상품명: 40회 이용권\n"
    "총 횟수: 40회\n"
    "총 결제 금액: 2,400,000원\n"
    "계약일: 2026-09-20\n"
    "결제방식: 카드 할부\n"
    "결제 금액: 2,400,000원\n"
    "결제일: 2026-09-20\n"
    "할부 개월: 6개월\n"
    "납부 횟수: 2회\n"
    "다음 청구일: 2026-12-20\n"
    "사용 횟수: 8회\n"
    "유효기간: 2026-12-31\n"
    "제8조 (환불) 회원이 중도 해지하면 남은 이용료를 14일 이내에 환급한다.\n"
    "제9조 (양도) 회원은 사업자 동의를 받아 이용권을 양도할 수 있으며 양도 수수료는 5%로 한다.\n"
    "제10조 (자동결제) 자동결제는 다음 청구일 7일 전까지 해지할 수 있다.\n"
)

RECEIPT_TEXT = (
    "영수증\n"
    "업체명: A필라테스 연남점\n"
    "사업자번호: 000-00-00001\n"
    "상품명: 40회 이용권\n"
    "총 횟수: 40회\n"
    "결제 금액: 2,400,000원\n"
    "결제일: 2026-09-20\n"
)

SMS_TEXT = "문자 안내\nA필라테스 연남점\n12월 15일부로 운영을 종료합니다."


def upload_pdf(client, text: str, filename: str = "doc.pdf") -> dict[str, Any]:
    data = make_pdf([text])
    r = client.post(
        "/api/passes/intake/uploads", files={"file": (filename, data, "application/pdf")}
    )
    assert r.status_code == 201, r.text
    return r.json()


def connect_google(c) -> None:
    r = c.get("/api/connectors/google/connect", follow_redirects=False)
    assert r.status_code == 302, r.text
    loc = r.headers["location"]
    r2 = c.get(loc, follow_redirects=False)
    assert r2.status_code == 302, r2.text


from contextlib import contextmanager  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.approval.store import InMemoryStore  # noqa: E402


@contextmanager
def client_for(passes: list):
    """주어진 이용권만 있는 저장소로 TestClient를 연다 (세션 대신 이 저장소 사용)."""
    store = InMemoryStore()
    for p in passes:
        store.save_pass(p)
    app.dependency_overrides[get_store] = lambda: store
    app.state.store, app.state.step_delay = store, 0
    app.state.allow_incomplete = True
    try:
        with TestClient(app) as c:
            yield c, store
    finally:
        app.dependency_overrides.pop(get_store, None)
