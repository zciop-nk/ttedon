"""PDF OCR 백엔드(pypdf + pypdfium2) 계약: 열기·암호·미설치 폴백·렌더링."""

from __future__ import annotations

import io

from pypdf import PdfReader, PdfWriter

from app.passes import pdf_ocr
from tests._v15_helpers import make_pdf


def _encrypted(user_password: str) -> bytes:
    reader = PdfReader(io.BytesIO(make_pdf(["업체명: A필라테스"])))
    writer = PdfWriter()
    writer.append(reader)
    writer.encrypt(user_password=user_password, owner_password="owner-secret", algorithm="AES-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_empty_bytes_is_not_ok():
    doc = pdf_ocr.open_pdf(b"")
    assert doc.available is True
    assert doc.ok is False
    assert doc.error == "empty"


def test_corrupt_pdf_reports_error_type():
    doc = pdf_ocr.open_pdf(b"not a pdf at all")
    assert doc.available is True
    assert doc.ok is False
    assert doc.error


def test_password_protected_pdf_is_rejected():
    doc = pdf_ocr.open_pdf(_encrypted("secret"))
    assert doc.available is True
    assert doc.ok is False
    assert doc.error == "password_protected"


def test_owner_only_encryption_opens_with_empty_password():
    """사용자 암호가 빈 PDF는 예전 백엔드(needs_pass=False)처럼 열린다."""
    doc = pdf_ocr.open_pdf(_encrypted(""))
    try:
        assert doc.ok is True
        assert doc.error is None
        assert doc.page_count == 1
        assert doc.page_text(0)["has_text"] is True
    finally:
        doc.close()


def test_backend_unavailable_falls_back(monkeypatch):
    monkeypatch.setattr(pdf_ocr, "pdf_backend_available", lambda: False)
    doc = pdf_ocr.open_pdf(make_pdf(["업체명: A필라테스"]))
    assert doc.available is False
    assert doc.ok is False
    assert doc.error == "pdf_backend_unavailable"


def test_render_png_returns_rgb_png_at_requested_dpi():
    doc = pdf_ocr.open_pdf(make_pdf(["업체명: A필라테스"]))
    try:
        png, width, height = doc.render_png(0, dpi=150)
    finally:
        doc.close()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert abs(width - 595 * 150 / 72) <= 1
    assert abs(height - 842 * 150 / 72) <= 1
    from PIL import Image

    image = Image.open(io.BytesIO(png))
    assert image.mode == "RGB"
    assert image.size == (width, height)
