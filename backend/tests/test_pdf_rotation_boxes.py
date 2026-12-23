"""돌아간 PDF 쪽에서도 줄 좌표가 화면에 보이는 방향(쪽 크기)과 맞는지 확인한다."""

import io
from pathlib import Path

import pytest
from fpdf import FPDF
from pypdf import PdfReader, PdfWriter

from app.passes import pdf_ocr

FONT_FILE = (
    Path(__file__).resolve().parents[1] / "app" / "reports" / "fonts" / "NanumGothic-Regular.ttf"
)


def _pdf(rotation: int) -> bytes:
    pdf = FPDF(unit="pt", format=(420, 594))
    pdf.add_font("Nanum", "", str(FONT_FILE))
    pdf.set_font("Nanum", size=14)
    pdf.add_page()
    pdf.text(40, 60, "CONTRACT 2400000")
    base = bytes(pdf.output())
    reader = PdfReader(io.BytesIO(base))
    writer = PdfWriter()
    writer.append(reader)
    writer.pages[0].rotation = rotation
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _dark_pixels(data: bytes) -> list[tuple[int, int]]:
    """PDFium으로 72dpi 렌더한 그림에서 어두운 점(글자) 좌표를 꺼낸다."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    page = doc[0]
    bitmap = page.render(scale=1)
    try:
        image = bitmap.to_pil().convert("RGB")
    finally:
        bitmap.close()
        page.close()
        doc.close()
    pixels = image.load()
    return [
        (x, y) for y in range(image.height) for x in range(image.width) if sum(pixels[x, y]) < 300
    ]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_line_box_matches_rendered_text(rotation):
    data = _pdf(rotation)
    doc = pdf_ocr.open_pdf(data)
    try:
        info = doc.page_text(0)
    finally:
        doc.close()
    x0, y0, x1, y1 = info["lines"][0]["bbox"]
    assert 0 <= x0 < x1 <= info["width"] and 0 <= y0 < y1 <= info["height"]
    if rotation in (90, 270):
        assert info["width"] == 594 and info["height"] == 420
    else:
        assert info["width"] == 420 and info["height"] == 594
    # 화면에 그린 그림에서 글자(어두운 점)가 실제로 그 칸 안에 있는지 본다
    dark = _dark_pixels(data)
    assert dark
    assert all(x0 - 2 <= x <= x1 + 2 and y0 - 2 <= y <= y1 + 2 for x, y in dark)
