"""외부 매물 입력 정리 (B02) — 글·사진·파일에서 업체·금액·남은 이용을 결정형 규칙으로 뽑는다.

- 외부 링크(URL)는 **열지 않는다**(외부 사이트 접근은 정책 승인 전). 주소가 있으면 알려만 준다.
- 뽑지 못한 칸은 사용자에게 묻는다(``asks``). 사용자가 값을 채워 보내면
  (``overrides``) 그 값을 우선한다.
- 원문은 저장하지 않는다. 글에서 뽑은 값은 이미 개인정보를 가린 조항에서만 읽는다.
- 뽑은 값은 '확인 필요'다. 단정하지 않고 화면에서 사용자가 원문과 대조한다.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

# 매물 입력에서 반드시 있어야 하는 칸과, 없을 때 물어볼 말.
LISTING_FIELDS: tuple[tuple[str, str, str, str], ...] = (
    (
        "vendor",
        "업체",
        "어느 업체(센터) 매물인가요?",
        "업체를 알면 사업자 상태와 양도 조건을 함께 확인할 수 있어요",
    ),
    (
        "amount",
        "금액",
        "매물 금액(양도가)은 얼마인가요?",
        "금액을 알면 회당 단가와 양도비가 적정한지 계산할 수 있어요",
    ),
    (
        "remaining",
        "남은 기간·횟수",
        "남은 횟수나 유효기간은 어떻게 되나요?",
        "남은 이용이 적으면 실제로 아끼는 금액이 줄어요",
    ),
)
FIELDS_BY_KEY: dict[str, dict[str, str]] = {
    key: {"field": key, "label": label, "question": question, "why": why}
    for key, label, question, why in LISTING_FIELDS
}

_LINK_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)

_VENDOR_LABEL = re.compile(
    r"(?:업체명|업체\s*이름|상호명|상호|센터명|센터\s*이름|매장명|가게명|지점명|업체|센터)"
    r"\s*[:：]\s*([^\n]{1,50})"
)
_SPORTS = (
    r"(?:필라테스|헬스장?|요가원?|수영장?|클라이밍|피트니스|스튜디오|학원|골프|테니스|스쿼시"
    r"|복싱|주짓수|크로스핏|스피닝|발레|무용|교정|재활)"
)
_VENDOR_NAMED = re.compile(
    r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9]{1,12}(?:\s?[가-힣A-Za-z0-9]{1,12})?\s?"
    + _SPORTS
    + r"(?:\s?[가-힣]{1,8}(?:점|지점))?)"
)
_GENERIC_FIRST = {
    "양도",
    "매물",
    "판매",
    "회원권",
    "수강권",
    "이용권",
    "잔여",
    "헬스",
    "헬스장",
    "필라테스",
    "요가",
    "수영",
    "학원",
    "센터",
    "가격",
    "금액",
    "급처",
    "개인",
    "직거래",
}
_BRACKET_HEADER = re.compile(r"^\s*\[[^\]\n]{1,40}]\s*")

_MONEY_RE = re.compile(
    r"(?:(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<man>만)\s*원?|(?P<num2>\d[\d,]*(?:\.\d+)?)\s*원)"
)
_PRICE_LABELS = (
    "양도가",
    "양도 금액",
    "판매가",
    "판매 가격",
    "회원권 가",
    "회원권 금액",
    "잔여 금액",
    "총 금액",
    "금액",
    "가격",
    "원금",
    "정가",
)
_FEE_LABELS = ("양도비", "양도 수수료", "수수료", "명의변경비", "명의 변경비", "변경비")
_DATE_RE = re.compile(r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})\s*일?")
_REMAIN_SESSION_PATTERNS = (
    re.compile(r"잔여\s*(?:횟수\s*)?(\d{1,3})\s*회"),
    re.compile(r"(?:남은|남아(?:있는|는)?)\s*(?:횟수\s*)?(\d{1,3})\s*회"),
    re.compile(r"(\d{1,3})\s*회\s*(?:남음|남아|잔여)"),
)

LISTING_TERMS = re.compile(r"양도|매물|판매|양수|양도비|넘겨|팔아|급처|분양")


def _parse_money(m: re.Match[str]) -> int:
    num = m.group("num") or m.group("num2") or "0"
    value = float(num.replace(",", ""))
    if m.group("man"):
        value *= 10000
    return int(round(value))


def _window(text: str, start: int, end: int) -> tuple[str, str]:
    return text[max(0, start - 28) : start], text[end : min(len(text), end + 14)]


def _label_kind(before: str, after: str) -> tuple[str | None, str | None]:
    """금액 앞뒤 문맥에서 라벨 종류를 본다. ('fee'|'price', 라벨) 또는 (None, None)."""
    near = f"{before} {after}"
    for label in _FEE_LABELS:
        if label in near:
            return "fee", label
    for label in _PRICE_LABELS:
        if label in near:
            return "price", label
    return None, None


def _extract_amount(text: str) -> tuple[int | None, str | None, int | None]:
    """(매물 금액, 라벨, 양도비). 금액은 양도비와 따로 고른다.

    양도비만 있고 가격이 없으면 금액은 비워 사용자에게 묻는다.
    """
    price: tuple[int, str | None] | None = None
    fee: int | None = None
    generic: list[int] = []
    for m in _MONEY_RE.finditer(text):
        value = _parse_money(m)
        if value <= 0:
            continue
        before, after = _window(text, m.start(), m.end())
        kind, label = _label_kind(before, after)
        if kind == "fee":
            fee = fee if fee is not None else value
        elif kind == "price":
            price = price if price is not None else (value, label)
        else:
            generic.append(value)
    if price is not None:
        return price[0], price[1], fee
    if generic:
        return generic[0], None, fee
    return None, None, fee


def _extract_vendor(text: str) -> tuple[str | None, str | None]:
    """(업체 이름, 출처 'label'|'text')."""
    m = _VENDOR_LABEL.search(text)
    if m:
        value = m.group(1).strip(" -·,:：[]()")
        value = re.split(r"[·,|/\n]", value)[0].strip()
        if 2 <= len(value) <= 60:
            return value[:60], "label"
    for m in _VENDOR_NAMED.finditer(_BRACKET_HEADER.sub("", text)):
        candidate = " ".join(m.group(1).split())
        if len(candidate) < 2:
            continue
        first = candidate.split()[0]
        if first in _GENERIC_FIRST and not candidate.endswith(("점", "지점")):
            continue
        if len(candidate) > 60:
            continue
        return candidate, "text"
    return None, None


def _extract_remaining(text: str) -> str | None:
    parts: list[str] = []
    sessions: int | None = None
    for pattern in _REMAIN_SESSION_PATTERNS:
        m = pattern.search(text)
        if m:
            sessions = int(m.group(1))
            break
    if sessions is not None:
        parts.append(f"잔여 {sessions}회")
    expiry: str | None = None
    for m in _DATE_RE.finditer(text):
        before, after = _window(text, m.start(), m.end())
        if re.search(r"유효|만료|까지|기한|기간", before + after):
            try:
                expiry = date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
            except ValueError:
                continue
            break
    if expiry:
        parts.append(f"{expiry}까지")
    return " · ".join(parts) if parts else None


def _from_fields(fields: dict[str, Any] | None) -> dict[str, Any]:
    """OCR 초안(fields)에서 보조로 꺼낸다. 없으면 빈 값."""
    out: dict[str, Any] = {"vendor": None, "amount": None, "remaining": None}
    if not isinstance(fields, dict):
        return out
    business = fields.get("business") if isinstance(fields.get("business"), dict) else {}
    contract = fields.get("contract") if isinstance(fields.get("contract"), dict) else {}
    payment = fields.get("payment") if isinstance(fields.get("payment"), dict) else {}
    usage = fields.get("usage") if isinstance(fields.get("usage"), dict) else {}
    name = str(business.get("name") or "").strip()
    if name:
        branch = str(business.get("branch") or "").strip()
        out["vendor"] = f"{name} {branch}".strip()
    price = contract.get("price") if contract.get("price") is not None else payment.get("amount")
    if isinstance(price, int | float) and price > 0:
        out["amount"] = int(price)
    parts: list[str] = []
    total = contract.get("total_sessions")
    used = usage.get("used_sessions")
    if isinstance(total, int | float):
        left = max(int(total) - (int(used) if isinstance(used, int | float) else 0), 0)
        if int(total) - (int(used) if isinstance(used, int | float) else 0) != int(total) or used:
            parts.append(f"잔여 {left}회")
        elif total:
            parts.append(f"총 {int(total)}회")
    expires_on = contract.get("expires_on")
    if isinstance(expires_on, str) and expires_on:
        parts.append(f"{expires_on}까지")
    if parts:
        out["remaining"] = " · ".join(parts)
    return out


def parse_amount_text(value: Any) -> int | None:
    """사용자가 적은 금액 문자열('15만원', '150,000원', '150000')을 정수 원으로 바꾼다."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return int(value) if value > 0 else None
    text = str(value).strip().replace(" ", "")
    if not text:
        return None
    m = _MONEY_RE.search(text)
    if m:
        return _parse_money(m)
    digits = re.sub(r"[^\d]", "", text)
    if digits and len(digits) <= 12:
        return int(digits) or None
    return None


def _clean_text(value: Any, clean: Any) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    if callable(clean):
        text = str(clean(text))
    return text[:80]


def _asks(missing: list[str]) -> list[dict[str, str]]:
    return [dict(FIELDS_BY_KEY[key]) for key in missing if key in FIELDS_BY_KEY]


def build_listing(
    text: str,
    *,
    fields: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
    clean: Any = None,
) -> dict[str, Any]:
    """마스킹된 글(과 OCR 초안·사용자 입력)에서 매물 칸을 정리한다."""
    body = text or ""
    sources: dict[str, str | None] = {"vendor": None, "amount": None, "remaining": None}

    vendor, vendor_src = _extract_vendor(body)
    amount, amount_label, transfer_fee = _extract_amount(body)
    remaining = _extract_remaining(body)
    sources["vendor"] = vendor_src
    sources["amount"] = "label" if amount_label else ("text" if amount is not None else None)
    sources["remaining"] = "text" if remaining else None

    hint = _from_fields(fields)
    if vendor is None and hint["vendor"]:
        vendor, sources["vendor"] = hint["vendor"], "fields"
    if amount is None and hint["amount"] is not None:
        amount, sources["amount"] = hint["amount"], "fields"
    if remaining is None and hint["remaining"]:
        remaining, sources["remaining"] = hint["remaining"], "fields"

    override_errors: dict[str, str] = {}
    if isinstance(overrides, dict):
        if overrides.get("vendor") is not None:
            value = _clean_text(overrides.get("vendor"), clean)
            if value:
                vendor, sources["vendor"] = value, "user"
        if overrides.get("amount") is not None:
            value = parse_amount_text(overrides.get("amount"))
            if value is None:
                override_errors["amount"] = "금액을 숫자로 읽지 못했어요"
            else:
                amount, sources["amount"], amount_label = value, "user", "직접 입력"
        if overrides.get("remaining") is not None:
            value = _clean_text(overrides.get("remaining"), clean)
            if value:
                remaining, sources["remaining"] = value, "user"

    vendor = _clean_text(vendor, clean)
    remaining = _clean_text(remaining, clean)

    missing = [
        key
        for key, value in (("vendor", vendor), ("amount", amount), ("remaining", remaining))
        if value in (None, "")
    ]
    link_detected = bool(_LINK_RE.search(body))
    return {
        "vendor": vendor,
        "amount": amount,
        "amount_label": amount_label,
        "transfer_fee": transfer_fee,
        "remaining": remaining,
        "sources": sources,
        "missing": missing,
        "asks": _asks(missing),
        "override_errors": override_errors,
        "link_detected": link_detected,
        "external_link_opened": False,
        "link_note": (
            "바깥 링크 주소는 자동으로 열지 않아요. 판매글 내용을 붙여넣거나 사진으로 올려 주세요."
            if link_detected
            else None
        ),
        "is_listing": bool(LISTING_TERMS.search(body)),
        "note": "글에서 찾은 값은 확인이 필요해요. 원문과 다르면 직접 고쳐 다시 점검해 주세요.",
    }


__all__ = [
    "FIELDS_BY_KEY",
    "LISTING_FIELDS",
    "build_listing",
    "parse_amount_text",
]
