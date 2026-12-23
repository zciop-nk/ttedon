"""이용권 문서 인식 어댑터 (Wave 1 / 05 → OCR 보완 2026-12-22).

- `DocumentParser` 인터페이스: 업로드한 bytes → 추출 텍스트 + 이용권 초안(dict)
- `OpenAIVisionParser`: OPENAI_API_KEY가 있을 때 이미지 문서를 Vision 모델로 읽는다 (외부 전송).
  응답의 계약서 원문 텍스트(`text`)까지 `ParsedDocument.text`/`pages[].text`에 보존한다.
- `PaddleOcrParser`: 설치되어 있으면 로컬에서 읽는 무료 OCR 대안(선택). 미설치면 실패를 성공으로
  속이지 않고 `ocr_status="unavailable"`로 돌려준다.
- `RuleBasedParser`: 규칙 기반 stub. PDF의 텍스트층(디지털 글자)에서만 뽑는다.
  사진(JPG/PNG/WEBP)은 실제 OCR을 하지 않으므로 `ocr_status="ocr_pending"`으로 두고
  필드도 비운다 (규칙 결과를 이미지 OCR 성공으로 처리하지 않는다).

`ocr_status` 값:
- `recognized`: 실제 OCR/Vision 엔진이 글자를 읽음 (`measured=True`)
- `text_layer`: PDF에 들어 있던 디지털 텍스트층을 추출 (OCR 아님)
- `stub_text`: 텍스트를 규칙으로 뽑음 (실제 OCR 아님)
- `ocr_pending`: 실제 OCR이 실행되지 않아 글자를 읽지 못함
- `unavailable`: 고른 OCR 엔진이 설치/설정되지 않음
- `failed`: OCR 엔진 호출이 실패함
"""

from __future__ import annotations

import base64
import importlib.util
import json
import re
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.passes import pdf_ocr

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}
EXT_TO_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}
MIME_TO_EXT = {v: k for k, v in EXT_TO_MIME.items()}
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}

OCR_RECOGNIZED = "recognized"
OCR_TEXT_LAYER = "text_layer"
OCR_STUB_TEXT = "stub_text"
OCR_PENDING = "ocr_pending"
OCR_UNAVAILABLE = "unavailable"
OCR_FAILED = "failed"


class UploadRejected(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


class ExternalConsentRequired(Exception):
    """외부 Vision으로 원본을 보내기 전에 사용자 동의가 필요하다."""

    code = "external_ocr_consent_required"
    status = 428


def validate_upload(
    filename: str | None, content_type: str | None, data: bytes, max_bytes: int
) -> tuple[str, str]:
    """(정리된 filename, 대표 MIME)을 돌려준다. 안 되면 UploadRejected."""
    name = (filename or "").strip()
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    ctype = (content_type or "").split(";")[0].strip().lower()
    if not data:
        raise UploadRejected(400, "empty_file", "빈 파일은 올릴 수 없어요")
    if len(data) > max_bytes:
        mb = max_bytes / (1024 * 1024)
        raise UploadRejected(
            413, "file_too_large", f"파일은 {mb:g}MB 이하여야 해요 (받은 크기 {len(data)}바이트)"
        )
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadRejected(
            415,
            "unsupported_file_type",
            "JPG·PNG·WEBP 이미지나 PDF만 올릴 수 있어요",
        )
    expected_mime = EXT_TO_MIME[ext]
    # 브라우저가 비우거나 octet-stream으로 보내는 경우가 있어 확장자와 맞을 때만 MIME을 믿는다
    if ctype and ctype not in ("application/octet-stream",) and ctype != expected_mime:
        raise UploadRejected(
            415,
            "unsupported_file_type",
            f"파일 형식이 확장자({ext})와 맞지 않아요",
        )
    return name, expected_mime


@dataclass
class ParsedDocument:
    text: str
    fields: dict[str, Any]
    parser: str
    warnings: list[str] = field(default_factory=list)
    ocr_status: str = OCR_STUB_TEXT
    engine: str | None = None
    measured: bool = False
    pages: list[dict[str, Any]] = field(default_factory=list)
    quality: dict[str, Any] | None = None
    model: str | None = None


class DocumentParser(ABC):
    name = "parser"
    external = False
    engine: str | None = None
    paid = False

    @abstractmethod
    def parse(self, data: bytes, content_type: str, filename: str) -> ParsedDocument: ...


def parser_meta(parser: Any) -> dict[str, Any]:
    """파서가 외부 전송/유료/측정 엔진인지 정직하게 알려 준다."""
    name = getattr(parser, "name", "unknown")
    engine = getattr(parser, "engine", None) or name
    external = bool(getattr(parser, "external", False))
    paid = bool(getattr(parser, "paid", False)) or name == "openai_vision"
    return {
        "name": name,
        "engine": engine,
        "external": external,
        "paid": paid,
        "model": getattr(parser, "model", None),
        "is_real_ocr": bool(getattr(parser, "measured", False))
        or name in {"openai_vision", "paddleocr"},
    }


# ---------------- 규칙 기반 추출 (키 없는 stub) ----------------
_DATE = r"(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})\s*일?"


def _printable_ratio(text: str) -> float:
    if not text:
        return 0.0
    good = sum(ch.isprintable() or ch in "\n\r\t" for ch in text)
    return good / len(text)


def _decode_text(data: bytes) -> str:
    """텍스트·문서 bytes에서 사람이 읽을 수 있는 문자열을 최대한 꺼낸다 (네트워크·OCR 없음)."""
    parts: list[str] = []
    for enc in ("utf-8-sig", "utf-8"):
        try:
            text = data.decode(enc)
            if _printable_ratio(text) > 0.85:
                parts.append(text)
                break  # 같은 글을 두 번 붙이지 않는다 (BOM 없어도 utf-8-sig가 읽는다)
        except UnicodeDecodeError:
            pass
    if parts:
        return "\n".join(parts)
    # PDF 안의 literal string `( ... ) Tj / TJ`
    for raw in re.findall(rb"\(([^()\\]{2,}(?:\\.[^()\\]*)*)\)\s*(?:Tj|TJ|')", data):
        try:
            s = raw.decode("utf-8")
        except UnicodeDecodeError:
            s = raw.decode("latin-1", errors="ignore")
        if s.strip():
            parts.append(s)
    if parts:
        return "\n".join(parts)
    # 마지막으로 깨진 UTF-8에서 한글·숫자·라틴 문자열만 건진다
    loose = data.decode("utf-8", errors="ignore")
    tokens = re.findall(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9.,:/()\- ]{1,}", loose)
    return "\n".join(t.strip() for t in tokens if t.strip())


def _to_int(s: str) -> int:
    return int(re.sub(r"[^\d]", "", s))


def _date_from_match(m: re.Match) -> str:
    y, mo, d = (int(x) for x in m.groups()[:3])
    return date(y, mo, d).isoformat()


def _find_date(text: str, labels: str) -> str | None:
    m = re.search(rf"(?:{labels})\s*[:：]?\s*{_DATE}", text)
    return _date_from_match(m) if m else None


# 금액 라벨 하나를 (접두어, 핵심 라벨, 숫자)로 읽는다 — '총 결제 금액'과 '결제 금액'은 다른 역할
_MONEY_LABEL = re.compile(
    r"(?P<prefix>총\s*|계약\s*|실\s*|실제\s*)?"
    r"(?P<core>결제\s*금액|결제금액|계약\s*금액|계약금액|납부\s*금액|승인\s*금액|결제액|총액|가격)"
    r"\s*[:：]?\s*(?P<num>[\d,]+(?:\.\d+)?)\s*(?P<man>만\s*)?원?"
)
_TOTAL_CORES = {"계약금액", "총액", "가격"}  # 계약·총액 라벨 (공백은 뺀 모양으로 비교)
_PAID_CORES = ("결제", "납부", "승인")  # 실결제·납부 라벨


def _parse_amount(m: re.Match[str]) -> int:
    num = float(m.group("num").replace(",", ""))
    if m.group("man"):
        num *= 10000
    return int(round(num))


def _money_roles(text: str) -> tuple[int | None, int | None]:
    """(계약·총액, 실결제·납부액). 같은 문서에 '총 결제 금액'과 '결제 금액'이 함께 있으면
    총액은 계약 금액으로, 접두어 없는 '결제 금액'은 실제 결제한 금액으로 나눈다 (12/22).

    - 계약·총액: '계약 금액'·'총액'·'가격', 또는 '총 결제 금액'. 없으면 일반 '결제 금액' 하나.
    - 실결제: '실(제) 결제 금액' 우선, 그다음 접두어 없는 '결제/납부/승인 금액'.
    """
    labels = [
        (
            m.start(),
            (m.group("prefix") or "").strip(),
            re.sub(r"\s+", "", m.group("core")),
            _parse_amount(m),
        )
        for m in _MONEY_LABEL.finditer(text)
    ]
    total: int | None = None
    for _, prefix, core, value in labels:
        if core in _TOTAL_CORES or (prefix in ("총", "계약") and core.startswith("결제")):
            total = value if total is None else total
    paid: int | None = None
    for _, prefix, core, value in labels:
        if prefix in ("실", "실제") and core.startswith("결제"):
            paid = value if paid is None else paid
    if paid is None:
        for _, prefix, core, value in labels:
            if not prefix and core.startswith(_PAID_CORES):
                paid = value if paid is None else paid
    if total is None:
        for _, prefix, core, value in labels:
            if not prefix and core in ("결제금액",):
                total = value if total is None else total
    return total, paid


def extract_fields(text: str) -> tuple[dict[str, Any], list[str]]:
    """사람이 읽을 글에서 이용권 초안을 만든다. 모르는 값은 넣지 않는다."""
    t = re.sub(r"[ \t]+", " ", text)
    draft: dict[str, Any] = {}
    warnings: list[str] = []
    business: dict[str, Any] = {}
    contract: dict[str, Any] = {}
    payment: dict[str, Any] = {}
    usage: dict[str, Any] = {}

    if m := re.search(r"(?:업체명|상호명|상호|센터명|사업장명|가맹점명)\s*[:：]?\s*([^\n]+)", t):
        full = m.group(1).strip(" -·,")
        # "B필라테스 강남점"처럼 끝이 지점이면 나눈다
        bm = re.match(r"^(.+?)\s+(\S{1,15}점)$", full)
        if bm:
            business["name"], business["branch"] = bm.group(1).strip(), bm.group(2).strip()
        else:
            business["name"] = full[:120]
    if m := re.search(r"(?:지점|호점)\s*[:：]?\s*([^\n]+)", t):
        business.setdefault("branch", m.group(1).strip(" -·,")[:80])
    if m := re.search(
        r"(?:사업자(?:등록)?\s*번호)\s*[:：]?\s*(\d{3})[-\s]?(\d{2})[-\s]?(\d{5})", t
    ):
        business["biz_reg_no"] = "-".join(m.groups())

    if m := re.search(r"(?:상품명|이용권명|수강권명|회원권명|강좌명|상품)\s*[:：]?\s*([^\n]+)", t):
        contract["product_name"] = m.group(1).strip(" -·,")[:120]
    elif m := re.search(r"([가-힣A-Za-z0-9() \t]{1,20}\d+[ \t]*회[ \t]*[가-힣A-Za-z]*권)", t):
        contract["product_name"] = m.group(1).strip()

    if m := re.search(r"(?:총\s*)?(?:횟수|회차|수업\s*횟수)\s*[:：]?\s*(\d+)\s*(?:회|번)?", t):
        contract["total_sessions"] = int(m.group(1))
    elif m := re.search(r"(\d+)\s*회\s*(?:이용권|수강권|회원권|권)", t):
        contract["total_sessions"] = int(m.group(1))

    price, amount = _money_roles(t)
    if price is not None:
        contract["price"] = price
    contract["signed_on"] = _find_date(
        t, r"계약\s*일(?:자)?|가입\s*일(?:자)?|체결\s*일(?:자)?|시작\s*일"
    )
    contract["expires_on"] = _find_date(t, r"만료\s*일(?:자)?|유효\s*기간|종료\s*일")
    contract = {k: v for k, v in contract.items() if v is not None}

    # 결제 방식
    if re.search(r"카드\s*할부|할부\s*결제|할부", t):
        payment["method"] = "card_installment"
    elif re.search(r"일시불|카드\s*일시불", t):
        payment["method"] = "card_lump_sum"
    elif re.search(r"계좌\s*이체|무통장|이체\s*납부|펌뱅킹", t):
        payment["method"] = "bank_transfer"
    elif re.search(r"현금\s*납부|현금\s*결제|현금", t):
        payment["method"] = "cash"
    if amount is not None:
        payment["amount"] = amount
    payment["paid_on"] = _find_date(t, r"결제\s*일(?:자)?|납부\s*일(?:자)?|승인\s*일(?:자)?")

    months = None
    if m := re.search(r"(?:할부\s*(?:개월|기간)?\s*[:：]?\s*(\d+)\s*개월|(\d+)\s*개월\s*할부)", t):
        months = int(m.group(1) or m.group(2))
    elif m := re.search(r"(?:할부\s*기간)\s*[:：]?\s*(\d+)", t):
        months = int(m.group(1))
    paid_count = None
    if m := re.search(r"(?:납부\s*횟수|납부\s*회차|결제\s*회차)\s*[:：]?\s*(\d+)", t):
        paid_count = int(m.group(1))
    elif m := re.search(r"(?:지금까지\s*)?(\d+)\s*회\s*납부", t):
        paid_count = int(m.group(1))
    next_billing = _find_date(t, r"다음\s*청구\s*일(?:자)?|다음\s*결제\s*일(?:자)?")
    if payment.get("method") == "card_installment":
        if months and months >= 2:
            inst: dict[str, Any] = {
                "months": months,
                "paid_count": paid_count if paid_count is not None else 0,
            }
            if next_billing:
                inst["next_billing_on"] = next_billing
            payment["installment"] = inst
            if paid_count is None:
                warnings.append("납부 횟수를 못 읽어 0회로 두었어요 — 확인해 주세요")
        else:
            warnings.append("카드 할부 개월 수를 못 읽었어요 — 결제 정보를 확인해 주세요")
    elif next_billing:
        warnings.append("할부가 아닌데 다음 청구일이 적혀 있어요")

    if m := re.search(r"(?:사용\s*횟수|이용\s*횟수|사용\s*회차|이용\s*회차)\s*[:：]?\s*(\d+)", t):
        usage["used_sessions"] = int(m.group(1))
    used_on = _find_date(t, r"마지막\s*(?:이용|사용)\s*일(?:자)?|최근\s*(?:이용|사용)\s*일(?:자)?")
    if used_on:
        usage["last_used_on"] = used_on

    # 문서에 한 번만 적힌 금액·날짜는 결제에도 같은 값으로 채운다 (확인 필요 표시)
    if payment.get("amount") is None and contract.get("price") is not None:
        payment["amount"] = contract["price"]
    if payment.get("paid_on") is None and contract.get("signed_on") is not None:
        payment["paid_on"] = contract["signed_on"]
    payment = {k: v for k, v in payment.items() if v is not None}
    usage = {k: v for k, v in usage.items() if v is not None}
    if business:
        draft["business"] = business
    if contract:
        draft["contract"] = contract
    if payment:
        draft["payment"] = payment
    if usage:
        draft["usage"] = usage
    return draft, warnings


def missing_fields(draft: dict) -> list[str]:
    checks = {
        "business.name": draft.get("business", {}).get("name"),
        "contract.product_name": draft.get("contract", {}).get("product_name"),
        "contract.total_sessions": draft.get("contract", {}).get("total_sessions"),
        "contract.price": draft.get("contract", {}).get("price"),
        "contract.signed_on": draft.get("contract", {}).get("signed_on"),
        "payment.method": draft.get("payment", {}).get("method"),
        "payment.amount": draft.get("payment", {}).get("amount"),
        "payment.paid_on": draft.get("payment", {}).get("paid_on"),
    }
    return [key for key, value in checks.items() if value is None]


def _clean_fields(fields: Any) -> dict[str, Any]:
    """빈 값(None/{}/""/[])을 재귀적으로 뺀다."""
    if not isinstance(fields, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in fields.items():
        if isinstance(value, dict):
            cleaned = _clean_fields(value)
            if cleaned:
                out[key] = cleaned
        elif isinstance(value, list):
            if value:
                out[key] = value
        elif value not in (None, ""):
            out[key] = value
    return out


def _merge_fields(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    """여러 쪽 OCR 필드를 합친다. 먼저 읽은 값을 우선한다."""
    out = json.loads(json.dumps(base))
    for key, value in (extra or {}).items():
        if isinstance(value, dict):
            out[key] = _merge_fields(out.get(key) if isinstance(out.get(key), dict) else {}, value)
        elif key not in out or out[key] in (None, "", {}, []):
            out[key] = value
    return _clean_fields(out)


# ---------------- 텍스트층 PDF 페이지 만들기 ----------------


def _pdf_text_pages(data: bytes, max_pages: int = 20) -> tuple[list[dict[str, Any]], str | None]:
    """PDF 텍스트층을 쪽별로 꺼낸다. 실패하면 ([], 이유)."""
    pdf = pdf_ocr.open_pdf(data)
    if not pdf.ok:
        return [], pdf.error or "pdf_open_failed"
    try:
        pages: list[dict[str, Any]] = []
        count = min(pdf.page_count, max_pages)
        for i in range(count):
            info = pdf.page_text(i)
            has_text = bool(info["text"].strip())
            pages.append(
                {
                    "page": i + 1,
                    "text": info["text"],
                    "source": OCR_TEXT_LAYER if has_text else "empty",
                    "ocr_status": OCR_TEXT_LAYER if has_text else OCR_PENDING,
                    "engine": None,
                    "width": info.get("width"),
                    "height": info.get("height"),
                    "lines": info.get("lines") or [],
                }
            )
        return pages, None
    finally:
        pdf.close()


class RuleBasedParser(DocumentParser):
    """규칙 기반 stub. 이미지 OCR은 하지 않는다 (사진은 ocr_pending으로 정직하게 표시)."""

    name = "rule"
    engine = None
    external = False
    paid = False

    def parse(self, data: bytes, content_type: str, filename: str) -> ParsedDocument:
        if content_type in IMAGE_MIMES:
            # 이미지 bytes를 글자처럼 해석하던 옛 동작 제거: 실제 OCR 없이 필드를 지어내지 않는다
            return ParsedDocument(
                text="",
                fields={},
                parser=self.name,
                warnings=[
                    "실제 OCR 엔진이 실행되지 않아 사진 속 글자를 읽지 못했어요. "
                    "직접 입력하거나 OCR 엔진(OpenAI Vision·PaddleOCR)을 설정해 주세요."
                ],
                ocr_status=OCR_PENDING,
                engine=None,
                measured=False,
                pages=[],
            )

        pages, err = _pdf_text_pages(data)
        if pages:
            text = "\n".join(p["text"] for p in pages if p["text"])
            pending = [p["page"] for p in pages if not p["text"].strip()]
            status = OCR_TEXT_LAYER if text.strip() else OCR_PENDING
            warnings: list[str] = []
            if text.strip():
                warnings.append(
                    "PDF 텍스트층을 규칙으로 뽑았어요 (실제 OCR 아님). 값은 꼭 확인해 주세요."
                )
            if pending:
                listed = ", ".join(str(n) for n in pending)
                warnings.append(
                    f"{listed}쪽은 스캔 이미지라 글자를 읽지 못했어요. OCR 엔진이 필요해요."
                )
            fields, fw = extract_fields(text)
            return ParsedDocument(
                text=text,
                fields=fields,
                parser=self.name,
                warnings=[*warnings, *fw],
                ocr_status=status,
                engine="pdf_text_layer" if text.strip() else None,
                measured=False,
                pages=pages,
            )

        # PDF 백엔드(pypdf·pypdfium2)를 못 쓸 때: 옛 방식(텍스트·literal string 해석)
        text = _decode_text(data)
        fields, warnings = extract_fields(text)
        if not text.strip():
            warnings.append(
                "문서에서 글자를 읽지 못했어요. 직접 입력하거나 더 선명한 사진을 올려 주세요"
            )
        return ParsedDocument(
            text=text,
            fields=fields,
            parser=self.name,
            warnings=warnings,
            ocr_status=OCR_STUB_TEXT if text.strip() else OCR_PENDING,
            engine="rule_text" if text.strip() else None,
            measured=False,
            pages=[],
        )


# ---------------- OpenAI Vision (키가 있을 때, 외부 전송) ----------------
_VISION_PROMPT = """이용권(선결제 수강권·회원권·계약서) 문서를 읽고 아래 JSON 객체 하나만 답해.
마크다운·설명 없이 JSON만.
{
  "text": "문서에 적힌 원문 전체를 위에서 아래로, 줄바꿈을 살려 그대로 옮겨 적어. "
          "주민등록번호·계좌번호·전화번호·이메일 같은 개인정보는 값을 그대로 쓰지 말고 ***로 가려.",
  "fields": {
    "business": {"name": null, "branch": null, "biz_reg_no": null},
    "contract": {"product_name": null, "total_sessions": null, "price": null,
                  "signed_on": null, "expires_on": null},
    "payment": {"method": null, "amount": null, "paid_on": null, "card_label": null,
                "installment": {"months": null, "paid_count": null, "next_billing_on": null}},
    "usage": {"used_sessions": null, "last_used_on": null}
  }
}
- 모르는 값은 null. 숫자는 정수, 날짜는 YYYY-MM-DD.
- payment.method는 카드할부=card_installment, 카드일시불=card_lump_sum,
  계좌이체=bank_transfer, 현금=cash.
- fields의 어떤 값이든 확실하지 않으면 null로 둬 (추측 금지).
- "text"에는 보이는 글자를 빠뜨리지 말고 가능한 한 그대로 담아. 계약 조항(제N조)도 포함해."""


def _normalize_vision_payload(payload: Any) -> tuple[str, dict[str, Any]]:
    """Vision JSON에서 (원문 텍스트, 구조화 필드)를 꺼낸다."""
    if not isinstance(payload, dict):
        raise ValueError("vision payload is not an object")
    text = ""
    for key in ("text", "source_text", "transcript", "full_text", "original_text", "raw_text"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            text = value
            break
    fields = payload.get("fields")
    if not isinstance(fields, dict):
        extracted = payload.get("extracted")
        fields = extracted if isinstance(extracted, dict) else None
    if fields is None:
        # 최상위가 바로 business/contract/payment/usage인 응답도 허용 (옛 계약)
        sections = {
            k: v for k, v in payload.items() if k in {"business", "contract", "payment", "usage"}
        }
        fields = sections if sections else {}
    return text, _clean_fields(fields)


class OpenAIVisionParser(DocumentParser):
    """이미지 문서를 OpenAI Vision으로 읽는다. **원본 이미지를 외부로 보낸다** (동의 필요)."""

    name = "openai_vision"
    engine = "openai_vision"
    external = True
    paid = True
    endpoint = "https://api.openai.com/v1/chat/completions"

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-6-luna",
        timeout_s: float = 30.0,
        opener: Any = None,
        max_pdf_pages: int = 20,
        dpi: int = 150,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout_s = timeout_s
        self._open = opener or urllib.request.urlopen
        self.max_pdf_pages = max_pdf_pages
        self.dpi = dpi

    def _request_json(self, url: str, body: dict | None, method: str = "POST") -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method=method,
        )
        with self._open(req, timeout=self.timeout_s) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))

    def _call(self, messages: list[dict]) -> dict:
        # 유료 Vision 호출: 네트워크에 닿기 전에 서비스 전체 하루 한도(ocr_calls)를 확인·차감
        from app.usage.service_budget import usage_hook

        usage_hook(None, "ocr_calls")
        data = self._request_json(
            self.endpoint,
            {
                "model": self.model,
                "messages": messages,
                "response_format": {"type": "json_object"},
            },
        )
        content = data["choices"][0]["message"]["content"]
        return json.loads(content)

    def _read_image(
        self, image_bytes: bytes, content_type: str
    ) -> tuple[str, dict[str, Any], str | None]:
        """(원문 텍스트, 필드, 오류 종류). 성공 여부는 예외 대신 값으로 정직하게 돌려준다."""
        b64 = base64.b64encode(image_bytes).decode("ascii")
        messages = [
            {"role": "system", "content": _VISION_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "이 이용권 문서를 읽어 JSON으로만 답해."},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{content_type};base64,{b64}"},
                    },
                ],
            },
        ]
        try:
            payload = self._call(messages)
            text, fields = _normalize_vision_payload(payload)
            return text, fields, None
        except (
            urllib.error.URLError,
            TimeoutError,
            KeyError,
            ValueError,
            TypeError,
            json.JSONDecodeError,
        ) as e:
            return "", {}, type(e).__name__

    def _parse_image(self, data: bytes, content_type: str) -> ParsedDocument:
        text, fields, err = self._read_image(data, content_type)
        if err is not None:
            return ParsedDocument(
                text="",
                fields={},
                parser=self.name,
                warnings=[
                    f"Vision 호출 실패({err}) — 사진 글자를 읽지 못했어요. 직접 입력해 주세요."
                ],
                ocr_status=OCR_FAILED,
                engine=self.name,
                measured=False,
                pages=[],
                model=self.model,
            )
        warnings: list[str] = []
        if not fields and text.strip():
            fields, fw = extract_fields(text)
            warnings.extend(fw)
        if not text.strip():
            warnings.append("문서에서 글자를 읽지 못했어요 — 직접 입력해 주세요")
        pages = [
            {
                "page": 1,
                "text": text,
                "source": "ocr" if text.strip() else "empty",
                "ocr_status": OCR_RECOGNIZED if text.strip() else OCR_FAILED,
                "engine": self.name,
                "width": None,
                "height": None,
                "lines": [],
            }
        ]
        return ParsedDocument(
            text=text,
            fields=fields,
            parser=self.name,
            warnings=warnings,
            ocr_status=OCR_RECOGNIZED,
            engine=self.name,
            measured=True,
            pages=pages,
            model=self.model,
        )

    def _parse_pdf(self, data: bytes, filename: str) -> ParsedDocument:
        pdf = pdf_ocr.open_pdf(data)
        if not pdf.ok:
            # PDF를 열지 못하면 옛 텍스트층 해석만 시도한다
            base = RuleBasedParser().parse(data, "application/pdf", filename)
            return ParsedDocument(
                text=base.text,
                fields=base.fields,
                parser="rule_pdf" if base.text.strip() else self.name,
                warnings=[
                    *base.warnings,
                    f"PDF를 열지 못했어요({pdf.error}) — 스캔 쪽 OCR은 실행하지 않았어요",
                ],
                ocr_status=base.ocr_status,
                engine=base.engine,
                measured=False,
                pages=base.pages,
                model=self.model,
            )
        pages: list[dict[str, Any]] = []
        warnings: list[str] = []
        merged: dict[str, Any] = {}
        ocr_count = 0
        failed_pages: list[int] = []
        try:
            total = pdf.page_count
            count = min(total, self.max_pdf_pages)
            if total > count:
                warnings.append(
                    f"PDF가 {total}쪽이라 앞 {count}쪽만 처리했어요. 나머지는 따로 올려 주세요."
                )
            for i in range(count):
                info = pdf.page_text(i)
                if info["has_text"]:
                    pages.append(
                        {
                            "page": i + 1,
                            "text": info["text"],
                            "source": OCR_TEXT_LAYER,
                            "ocr_status": OCR_TEXT_LAYER,
                            "engine": "pdf_text_layer",
                            "width": info.get("width"),
                            "height": info.get("height"),
                            "lines": info.get("lines") or [],
                        }
                    )
                    fields, _ = extract_fields(info["text"])
                    merged = _merge_fields(merged, fields)
                    continue
                try:
                    png, w, h = pdf.render_png(i, dpi=self.dpi)
                except Exception as e:  # pragma: no cover - 렌더 실패
                    failed_pages.append(i + 1)
                    pages.append(
                        {
                            "page": i + 1,
                            "text": "",
                            "source": "empty",
                            "ocr_status": OCR_FAILED,
                            "engine": self.name,
                            "width": info.get("width"),
                            "height": info.get("height"),
                            "lines": [],
                        }
                    )
                    warnings.append(f"{i + 1}쪽 렌더링 실패({type(e).__name__})")
                    continue
                text, fields, err = self._read_image(png, "image/png")
                if err is not None:
                    failed_pages.append(i + 1)
                    pages.append(
                        {
                            "page": i + 1,
                            "text": "",
                            "source": "empty",
                            "ocr_status": OCR_FAILED,
                            "engine": self.name,
                            "width": w,
                            "height": h,
                            "lines": [],
                        }
                    )
                    warnings.append(f"{i + 1}쪽 Vision 호출 실패({err}) — 글자를 읽지 못했어요")
                    continue
                ocr_count += 1
                if not fields and text.strip():
                    fields, _ = extract_fields(text)
                merged = _merge_fields(merged, fields)
                pages.append(
                    {
                        "page": i + 1,
                        "text": text,
                        "source": "ocr",
                        "ocr_status": OCR_RECOGNIZED,
                        "engine": self.name,
                        "width": w,
                        "height": h,
                        "lines": [],
                    }
                )
        finally:
            pdf.close()

        text = "\n".join(p["text"] for p in pages if p["text"])
        has_text_page = any(p["ocr_status"] == OCR_TEXT_LAYER for p in pages)
        if ocr_count:
            status = OCR_RECOGNIZED
            measured = True
        elif has_text_page:
            status = OCR_TEXT_LAYER
            measured = False
        elif failed_pages and len(failed_pages) == len(pages):
            status = OCR_FAILED
            measured = False
        else:
            status = OCR_PENDING
            measured = False
        if not text.strip():
            warnings.append("문서에서 글자를 읽지 못했어요 — 직접 입력해 주세요")
        return ParsedDocument(
            text=text,
            fields=merged,
            parser=self.name,
            warnings=warnings,
            ocr_status=status,
            engine=self.name,
            measured=measured,
            pages=pages,
            model=self.model,
        )

    def parse(self, data: bytes, content_type: str, filename: str) -> ParsedDocument:
        if content_type == "application/pdf":
            return self._parse_pdf(data, filename)
        if content_type in IMAGE_MIMES:
            return self._parse_image(data, content_type)
        base = RuleBasedParser().parse(data, content_type, filename)
        return base


# ---------------- PaddleOCR (로컬·무료 선택 어댑터) ----------------


def _poly_to_bbox(poly: Any) -> list[float] | None:
    try:
        xs = [float(p[0]) for p in poly]
        ys = [float(p[1]) for p in poly]
        return [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)]
    except Exception:
        return None


def lines_from_paddle_result(result: Any) -> list[dict[str, Any]]:
    """PaddleOCR 결과(v2 리스트 / v3 dict)에서 줄 목록을 꺼낸다."""
    lines: list[dict[str, Any]] = []
    if not result:
        return lines
    items = result
    # v2: 결과가 이미지별 리스트로 한 번 더 감싸져 있다: [[ [poly,(tx,conf)], ... ]]
    if isinstance(items, list) and len(items) == 1 and isinstance(items[0], list):
        inner = items[0]
        if (
            inner
            and isinstance(inner[0], (list, tuple))
            and len(inner[0]) == 2
            and isinstance(inner[0][0], (list, tuple))
        ):
            items = inner
        elif not inner:
            return lines

    def add(text: str, conf: float | None, poly: Any) -> None:
        text = (text or "").strip()
        if not text:
            return
        lines.append({"text": text, "bbox": _poly_to_bbox(poly), "confidence": conf})

    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            # v3: {"rec_texts": [...], "rec_scores": [...], "dt_polys": [...]}
            texts = item.get("rec_texts") or item.get("texts") or []
            scores = item.get("rec_scores") or item.get("scores") or []
            polys = item.get("dt_polys") or item.get("polys") or item.get("boxes") or []
            for idx, text in enumerate(texts):
                conf = float(scores[idx]) if idx < len(scores) else None
                poly = polys[idx] if idx < len(polys) else None
                add(str(text), conf, poly)
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            poly, rec = item
            if isinstance(rec, (list, tuple)) and len(rec) >= 1:
                text = str(rec[0])
                conf = float(rec[1]) if len(rec) > 1 and rec[1] is not None else None
                add(text, conf, poly)
    return lines


class PaddleOcrParser(DocumentParser):
    """PaddleOCR 로컬 어댑터 (라이선스 Apache-2.0, 무료·비외부).

    미설치 상태에서 성공을 위장하지 않는다: `ocr_status="unavailable"` + 설치 안내를 돌려준다.
    """

    name = "paddleocr"
    engine = "paddleocr"
    external = False
    paid = False
    license = "Apache-2.0"
    install_hint = (
        "PaddleOCR가 설치되어 있지 않아요. `pip install paddleocr paddlepaddle` "
        "(Apache-2.0, 로컬 실행·무료) 후 다시 시도해 주세요."
    )

    def __init__(self, lang: str = "korean", engine_factory: Any = None) -> None:
        self.lang = lang
        self._factory = engine_factory
        self._engine_obj: Any = None

    @staticmethod
    def available() -> bool:
        try:
            return importlib.util.find_spec("paddleocr") is not None
        except Exception:
            return False

    def _engine(self) -> Any:
        if self._engine_obj is None:
            if self._factory is not None:
                self._engine_obj = self._factory()
            else:
                from paddleocr import PaddleOCR

                self._engine_obj = PaddleOCR(lang=self.lang, use_angle_cls=True, show_log=False)
        return self._engine_obj

    def _ocr_image(self, image_bytes: bytes, page_no: int) -> dict[str, Any]:
        import io

        from PIL import Image

        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        import numpy as np

        arr = np.array(img)
        engine = self._engine()
        if hasattr(engine, "ocr"):
            try:
                result = engine.ocr(arr, cls=True)
            except TypeError:
                result = engine.ocr(arr)
        else:  # pragma: no cover - v3 predict
            result = engine.predict(arr)
        lines = lines_from_paddle_result(result)
        text = "\n".join(line["text"] for line in lines)
        return {
            "page": page_no,
            "text": text,
            "source": "ocr" if text.strip() else "empty",
            "ocr_status": OCR_RECOGNIZED if text.strip() else OCR_FAILED,
            "engine": self.name,
            "width": img.width,
            "height": img.height,
            "lines": lines,
        }

    def parse(self, data: bytes, content_type: str, filename: str) -> ParsedDocument:
        if self._factory is None and not self.available():
            return ParsedDocument(
                text="",
                fields={},
                parser=self.name,
                warnings=[self.install_hint],
                ocr_status=OCR_UNAVAILABLE,
                engine=None,
                measured=False,
                pages=[],
            )
        try:
            if content_type == "application/pdf":
                return self._parse_pdf(data)
            page = self._ocr_image(data, 1)
            pages = [page]
        except Exception as e:
            return ParsedDocument(
                text="",
                fields={},
                parser=self.name,
                warnings=[f"PaddleOCR 실행 실패({type(e).__name__}) — 글자를 읽지 못했어요."],
                ocr_status=OCR_FAILED,
                engine=self.name,
                measured=False,
                pages=[],
            )
        return self._build(pages)

    def _parse_pdf(self, data: bytes) -> ParsedDocument:
        pdf = pdf_ocr.open_pdf(data)
        if not pdf.ok:
            base = RuleBasedParser().parse(data, "application/pdf", filename="")
            return ParsedDocument(
                text=base.text,
                fields=base.fields,
                parser=self.name if base.text.strip() else "paddleocr",
                warnings=[
                    *base.warnings,
                    f"PDF를 열지 못했어요({pdf.error}) — 스캔 쪽 OCR은 실행하지 못했어요",
                ],
                ocr_status=OCR_FAILED if not base.text.strip() else base.ocr_status,
                engine=base.engine,
                measured=False,
                pages=base.pages,
            )
        pages: list[dict[str, Any]] = []
        warnings: list[str] = []
        try:
            for i in range(pdf.page_count):
                info = pdf.page_text(i)
                if info["has_text"]:
                    pages.append(
                        {
                            "page": i + 1,
                            "text": info["text"],
                            "source": OCR_TEXT_LAYER,
                            "ocr_status": OCR_TEXT_LAYER,
                            "engine": "pdf_text_layer",
                            "width": info.get("width"),
                            "height": info.get("height"),
                            "lines": info.get("lines") or [],
                        }
                    )
                    continue
                png, _, _ = pdf.render_png(i, dpi=150)
                pages.append(self._ocr_image(png, i + 1))
        finally:
            pdf.close()
        doc = self._build(pages)
        doc.warnings = [*warnings, *doc.warnings]
        return doc

    def _build(self, pages: list[dict[str, Any]]) -> ParsedDocument:
        text = "\n".join(p["text"] for p in pages if p["text"])
        measured_pages = [p for p in pages if p["ocr_status"] == OCR_RECOGNIZED]
        has_text_layer = any(p["ocr_status"] == OCR_TEXT_LAYER for p in pages)
        fields, warnings = extract_fields(text) if text.strip() else ({}, [])
        if not text.strip():
            warnings.append("문서에서 글자를 읽지 못했어요 — 직접 입력해 주세요")
            status = OCR_FAILED
        elif measured_pages:
            status = OCR_RECOGNIZED
        elif has_text_layer:
            status = OCR_TEXT_LAYER
        else:
            status = OCR_PENDING
        return ParsedDocument(
            text=text,
            fields=fields,
            parser=self.name,
            warnings=warnings,
            ocr_status=status,
            engine=self.name if measured_pages else None,
            measured=bool(measured_pages),
            pages=pages,
        )


def make_parser(settings: Any) -> DocumentParser:
    key = getattr(settings, "openai_api_key", "") or ""
    choice = (getattr(settings, "ocr_engine", "auto") or "auto").lower()
    vision_model = getattr(settings, "openai_vision_model", "gpt-6-luna")
    if choice == "rule":
        return RuleBasedParser()
    if choice == "openai_vision":
        if key:
            return OpenAIVisionParser(key, vision_model)
        return RuleBasedParser()
    if choice == "paddleocr":
        return PaddleOcrParser(getattr(settings, "ocr_paddle_lang", "korean"))
    # auto: 키 있으면 Vision, 아니면 설치된 PaddleOCR, 그래도 없으면 규칙 stub
    if key:
        return OpenAIVisionParser(key, vision_model)
    if PaddleOcrParser.available():
        return PaddleOcrParser(getattr(settings, "ocr_paddle_lang", "korean"))
    return RuleBasedParser()


def capability_report(settings: Any, override_parser: Any = None) -> dict[str, Any]:
    """OCR 엔진 능력 보고서. '검증됨'을 실제 호출 없이 참으로 두지 않는다."""
    parser = override_parser or make_parser(settings)
    meta = parser_meta(parser)
    key = bool(getattr(settings, "openai_api_key", ""))
    return {
        "ocr_engine_setting": getattr(settings, "ocr_engine", "auto"),
        "parser": meta["name"],
        "engine": meta["engine"],
        "external": meta["external"],
        "paid": meta["paid"],
        "model": getattr(parser, "model", None) or getattr(settings, "openai_vision_model", None),
        "vision": {
            "model": getattr(settings, "openai_vision_model", "gpt-6-luna"),
            "key_configured": key,
            "status": "unverified",
            "verified": False,
            "live_call": False,
            "note": "실제 지원 여부는 backend/scripts/ocr_vision_probe.py --live 로만 확인해요. "
            "키가 없거나 호출하지 않으면 '미검증'으로 둬요.",
        },
        "paddleocr": {
            "installed": PaddleOcrParser.available(),
            "license": PaddleOcrParser.license,
            "lang": getattr(settings, "ocr_paddle_lang", "korean"),
            "solution": "pip install paddleocr paddlepaddle",
            "external": False,
        },
        "rule_stub": {
            "available": True,
            "is_real_ocr": False,
            "note": "규칙 기반 stub은 PDF 텍스트층만 뽑아요. 사진 OCR 성공으로 표시하지 않아요.",
        },
        "consent_required_for_external": bool(
            getattr(settings, "ocr_external_consent_required", True)
        ),
        "privacy": {
            "external_payload": "원본 이미지 bytes (파일명·사용자 ID 제외)",
            "consent_gate": True,
            "mask_before_store": True,
            "store_original_file": False,
        },
        "limits": {
            "daily": int(getattr(settings, "ocr_daily_call_limit", 20)),
            "monthly": int(getattr(settings, "ocr_monthly_call_limit", 100)),
            "cost_per_call_usd": float(getattr(settings, "ocr_cost_per_call_usd", 0.01)),
        },
    }


__all__ = [
    "DocumentParser",
    "ExternalConsentRequired",
    "OpenAIVisionParser",
    "PaddleOcrParser",
    "ParsedDocument",
    "RuleBasedParser",
    "UploadRejected",
    "capability_report",
    "extract_fields",
    "lines_from_paddle_result",
    "make_parser",
    "missing_fields",
    "parser_meta",
    "validate_upload",
]
