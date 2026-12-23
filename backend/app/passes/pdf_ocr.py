"""PDF 페이지 나누기·텍스트층 추출·스캔 페이지 래스터화 (pypdf + pypdfium2).

- 열기·암호 판별·쪽 수는 pypdf(BSD-3-Clause), 쪽별 텍스트층·줄 좌표와 스캔 쪽 PNG 래스터화는
  pypdfium2(PDFium, Apache-2.0/BSD-3-Clause)가 맡는다. 둘 다 강한 copyleft가 없는 허용 라이선스다.
- 텍스트가 들어 있는 디지털 PDF 쪽은 `text_layer`로, 글자가 없는 스캔 쪽은 `empty`로 표시하고
  OCR 엔진이 있을 때만 이미지로 렌더링해 OCR한다. 텍스트가 없다고 쪽을 지어내지 않는다.
- 백엔드를 못 쓰면 `open_pdf`가 available=False를 돌려주고 호출부가 기존 텍스트 해석으로
  내려간다(이때 스캔 쪽 OCR은 하지 못한다고 경고한다).
- PDFium은 스레드 안전하지 않아 이 모듈의 PDFium 호출은 `_PDFIUM_LOCK`으로 직렬화한다.
"""

from __future__ import annotations

import io
import threading
from dataclasses import dataclass, field
from typing import Any

_PDFIUM_LOCK = threading.RLock()


def _normalize_pdf_text(text: str) -> str:
    """PDF 폰트가 NBSP·비분리 하이픈(U+2010/2011)을 쓰는 경우가 있어 ASCII로 맞춘다.

    이걸 안 맞추면 날짜·전화번호·계좌번호 regex와 개인정보 마스킹이 그대로 뚫린다.
    """
    return (
        text.replace("\xa0", " ")
        .replace("\u2010", "-")
        .replace("\u2011", "-")
        .replace("\u2012", "-")
        .replace("\u2013", "-")
        .replace("\u2212", "-")
    )


def pdf_backend_available() -> bool:
    """pypdf와 pypdfium2를 모두 import할 수 있는지 확인한다."""
    try:
        import pypdf  # noqa: F401
        import pypdfium2  # noqa: F401

        return True
    except Exception:
        return False


def _import_backends() -> tuple[Any, Any]:
    import pypdf
    import pypdfium2

    return pypdf, pypdfium2


def _rotate_box(
    box: tuple[float, float, float, float], width: float, height: float, rotation: int
) -> tuple[float, float, float, float]:
    """회전 전(왼쪽 위 원점) 상자의 네 꼭짓점을 쪽 회전(시계 방향)에 맞춰 돌린다."""
    x0, y0, x1, y1 = box
    points = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    rotated: list[tuple[float, float]] = []
    for x, y in points:
        if rotation == 90:
            rotated.append((height - y, x))
        elif rotation == 180:
            rotated.append((width - x, height - y))
        elif rotation == 270:
            rotated.append((y, width - x))
        else:
            rotated.append((x, y))
    xs = [p[0] for p in rotated]
    ys = [p[1] for p in rotated]
    return min(xs), min(ys), max(xs), max(ys)


@dataclass
class PdfDocument:
    available: bool = False
    ok: bool = False
    page_count: int = 0
    error: str | None = None
    _reader: Any = None
    _pdfium: Any = None
    pages_cache: dict[int, dict[str, Any]] = field(default_factory=dict)

    def close(self) -> None:
        if self._pdfium is not None:
            with _PDFIUM_LOCK:
                try:
                    self._pdfium.close()
                except Exception:
                    pass
                self._pdfium = None
        self._reader = None

    def page_text(self, index: int) -> dict[str, Any]:
        """0-based index 페이지의 텍스트·줄 bbox·크기. 없으면 빈 쪽."""
        if index in self.pages_cache:
            return self.pages_cache[index]
        empty = {
            "page": index + 1,
            "text": "",
            "width": None,
            "height": None,
            "lines": [],
            "has_text": False,
        }
        if not self.ok or self._pdfium is None:
            return empty
        with _PDFIUM_LOCK:
            page = None
            textpage = None
            try:
                page = self._pdfium[index]
                rotation = int(page.get_rotation()) % 360
                page_width, page_height = page.get_size()
                crop_left, crop_bottom, crop_right, crop_top = page.get_cropbox()
                unrotated_width = float(crop_right - crop_left)
                unrotated_height = float(crop_top - crop_bottom)
                textpage = page.get_textpage()
                char_count = int(textpage.count_chars())

                lines: list[dict[str, Any]] = []
                texts: list[str] = []
                current: list[str] = []
                current_box: list[float] | None = None

                def flush_line() -> None:
                    nonlocal current, current_box
                    if current:
                        text = _normalize_pdf_text("".join(current)).strip()
                        if text:
                            box = None
                            if current_box is not None:
                                # PDFium 좌표(왼쪽 아래 원점) → 회전 전 왼쪽 위 원점 → 회전 보정
                                left, bottom, right, top = current_box
                                top_left = (
                                    left - crop_left,
                                    crop_top - top,
                                    right - crop_left,
                                    crop_top - bottom,
                                )
                                rotated = _rotate_box(
                                    top_left, unrotated_width, unrotated_height, rotation
                                )
                                box = [round(float(v), 2) for v in rotated]
                            lines.append({"text": text, "bbox": box, "confidence": None})
                            texts.append(text)
                    current = []
                    current_box = None

                for i in range(char_count):
                    ch = textpage.get_text_range(i, 1)
                    if ch in ("\r", "\n"):
                        flush_line()
                        continue
                    current.append(ch)
                    cb = textpage.get_charbox(i, loose=True)
                    if cb[2] > cb[0] or cb[3] > cb[1]:
                        if current_box is None:
                            current_box = [cb[0], cb[1], cb[2], cb[3]]
                        else:
                            current_box[0] = min(current_box[0], cb[0])
                            current_box[1] = min(current_box[1], cb[1])
                            current_box[2] = max(current_box[2], cb[2])
                            current_box[3] = max(current_box[3], cb[3])
                flush_line()

                text = _normalize_pdf_text("\n".join(texts))
                info = {
                    "page": index + 1,
                    "text": text,
                    "width": round(float(page_width), 2),
                    "height": round(float(page_height), 2),
                    "lines": lines,
                    "has_text": bool(text.strip()),
                }
                self.pages_cache[index] = info
                return info
            except Exception as e:  # pragma: no cover - 손상된 쪽
                return {**empty, "error": type(e).__name__}
            finally:
                if textpage is not None:
                    try:
                        textpage.close()
                    except Exception:
                        pass
                if page is not None:
                    try:
                        page.close()
                    except Exception:
                        pass

    def render_png(self, index: int, *, dpi: int = 150) -> tuple[bytes, int, int]:
        """0-based index 페이지를 PNG로 렌더링한다."""
        if not self.ok or self._pdfium is None:
            raise RuntimeError("pdf_unavailable")
        with _PDFIUM_LOCK:
            page = self._pdfium[index]
            bitmap = None
            try:
                bitmap = page.render(scale=dpi / 72.0)
                image = bitmap.to_pil()
                # to_pil()은 RGB 비트맵 버퍼를 공유할 수 있어 비트맵을 닫기 전에 복사해 둔다
                image = image.convert("RGB") if image.mode != "RGB" else image.copy()
            finally:
                if bitmap is not None:
                    try:
                        bitmap.close()
                    except Exception:
                        pass
                try:
                    page.close()
                except Exception:
                    pass
        out = io.BytesIO()
        image.save(out, format="PNG")
        return out.getvalue(), int(image.width), int(image.height)


def open_pdf(data: bytes) -> PdfDocument:
    if not data:
        return PdfDocument(available=pdf_backend_available(), ok=False, error="empty")
    if not pdf_backend_available():
        return PdfDocument(available=False, ok=False, error="pdf_backend_unavailable")
    try:
        pypdf, pdfium = _import_backends()
        reader = pypdf.PdfReader(io.BytesIO(data))
        if getattr(reader, "is_encrypted", False):
            try:
                result = reader.decrypt("")
            except Exception:
                result = pypdf.PasswordType.NOT_DECRYPTED
            if int(result) == int(pypdf.PasswordType.NOT_DECRYPTED):
                return PdfDocument(available=True, ok=False, error="password_protected")
        count = len(reader.pages)
        with _PDFIUM_LOCK:
            pdfium_doc = pdfium.PdfDocument(data)
        return PdfDocument(
            available=True,
            ok=True,
            page_count=int(count),
            _reader=reader,
            _pdfium=pdfium_doc,
        )
    except Exception as e:
        return PdfDocument(available=True, ok=False, error=type(e).__name__)


__all__ = ["PdfDocument", "open_pdf", "pdf_backend_available"]
