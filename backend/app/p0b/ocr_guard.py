"""OCR 보완 (쪽 번호·개인정보 마스킹·비용 한도 · 12-22 좌표/품질/수정이력).

- 쪽 경계를 먼저 나누고(폼피드·"--- 2쪽 ---"·[p.2] 표지, 또는 OCR 엔진이 준 쪽 목록), 쪽마다
  조항을 원문 그대로 잘라 `page`·`page_known`과 함께 보존한다. 텍스트가 없으면 쪽을 지어내지
  않는다(page=None).
- 쪽·조항·필드가 원문 어디에서 왔는지 좌표를 남긴다: `lines[].bbox`(엔진·텍스트층이 준
  실제 좌표), 조항 `bbox`, 필드 `field_evidence`(쪽·문자 범위·bbox). 좌표가 없으면 null.
- 원문 텍스트는 마스킹한 것만 저장한다. 주민등록번호·휴대전화·카드번호·이메일·계좌번호를
  가리고, 사업자등록번호는 개인정보가 아니므로 가리지 않는다. 마스킹 뒤에도 같은 패턴이
  남아 있으면(감지 실패) 원문 텍스트를 저장하지 않는다(fail-closed).
- Vision OCR 호출은 세션(사용자)별 하루/월 한도를 차감한다. 넘으면 429. 규칙 stub은 무료.
"""

from __future__ import annotations

import copy
import hashlib
import re
from datetime import datetime
from typing import Any

from app.approval.store import KST
from app.approval.store import now as _now

# ---------------------------------------------------------------- 개인정보 마스킹

# 하이픈은 ASCII(-)·전각/비분리 하이픈(‐ ‑ – — −)을 모두 포함해 마스킹이 뚫리지 않게 한다
_DASH = "[-\u2010\u2011\u2012\u2013\u2014\u2212]"
_RRN = re.compile(rf"(?<!\d)(\d{{6}})\s*{_DASH}\s*([1-8]\d{{6}})(?!\d)")
_CARD = re.compile(rf"(?<!\d)(?:\d{{4}}(?:{_DASH}| )?){{3}}\d{{4}}(?!\d)")
# 하이픈·공백 없는 휴대전화(01012345678)도 잡되, 글자·하이픈으로 이어진 식별자 안쪽은 보지 않는다.
# 예: goal-7c0196527955(UUID hex 12자리)의 019-652-7955처럼 보이는 숫자열은 개인정보가 아니다.
_PHONE = re.compile(
    rf"(?<![0-9A-Za-z_-])(01[016789]){_DASH}?[ .]?{_DASH}?(\d{{3,4}})"
    rf"{_DASH}?[ .]?{_DASH}?(\d{{4}})(?![0-9A-Za-z_])"
)
_EMAIL = re.compile(r"([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_ACCOUNT = re.compile(rf"(?<!\d)(\d{{2,6}}){_DASH}(\d{{2,6}}){_DASH}(\d{{3,8}})(?!\d)")
_BIZ_LABEL = re.compile(r"사업자\s*(?:등록)?\s*번호")


def _stars(s: str) -> str:
    return "*" * len(s)


def _mask_line(line: str, kinds: list[str]) -> str:
    """한 줄 안의 개인정보만 가린다. 사업자등록번호 줄의 3단 숫자는 계좌로 보지 않는다."""
    biz_line = bool(_BIZ_LABEL.search(line))

    def rrn(m: re.Match) -> str:
        kinds.append("rrn")
        return f"{_stars(m.group(1))}-{_stars(m.group(2))}"

    def card(m: re.Match) -> str:
        kinds.append("card")
        return _stars(m.group(0)).replace("-", "-").replace(" ", " ")

    def phone(m: re.Match) -> str:
        kinds.append("phone")
        return f"{_stars(m.group(1))}-{_stars(m.group(2))}-{_stars(m.group(3))}"

    def email(m: re.Match) -> str:
        kinds.append("email")
        local = m.group(1)
        # 남긴 글자가 로컬파트 문자로 남으면 마스킹 뒤 스캔에 다시 걸리므로 전부 가린다
        return f"{'*' * max(len(local), 3)}@{m.group(2)}"

    def account(m: re.Match) -> str:
        if biz_line:
            return m.group(0)
        kinds.append("account")
        return "-".join(_stars(g) for g in m.groups())

    out = _RRN.sub(rrn, line)
    out = _CARD.sub(card, out)
    out = _PHONE.sub(phone, out)
    out = _EMAIL.sub(email, out)
    out = _ACCOUNT.sub(account, out)
    return out


def mask_pii(text: str) -> tuple[str, list[dict[str, Any]]]:
    """(마스킹한 텍스트, 마스크 기록). 기록에는 원문 값을 넣지 않는다."""
    if not text:
        return text, []
    kinds: list[str] = []
    out_lines = [_mask_line(line, kinds) for line in text.splitlines()]
    # splitlines는 끝 개행을 잃을 수 있어 원문의 개행 구조를 유지한다
    out = "\n".join(out_lines)
    if text.endswith("\n") and not out.endswith("\n"):
        out += "\n"
    masks = [{"kind": k} for k in kinds]
    return out, masks


_NAME_PHONE = re.compile(
    rf"(?<!\d)01[016789](?:{_DASH}|[ ._])?\d{{3,4}}(?:{_DASH}|[ ._])?\d{{4}}(?!\d)"
)


def mask_filename(name: str | None) -> str | None:
    """파일 이름의 개인정보를 가린다. 이름은 밑줄로 이어 붙이는 일이 많아 밑줄 단위로도 본다."""
    if not name:
        return name
    out = _NAME_PHONE.sub("***-****-****", str(name))
    return "_".join(mask_pii(part)[0] for part in out.split("_"))


def scan_pii(text: str) -> list[str]:
    """아직 남아 있는 개인정보 패턴 종류. 마스킹 검증(fail-closed)에 쓴다."""
    if not text:
        return []
    kinds: list[str] = []
    for line in text.splitlines():
        _mask_line(line, kinds)
    return kinds


def mask_deep(
    value: Any, *, skip_keys: frozenset[str] = frozenset()
) -> tuple[Any, list[dict[str, Any]]]:
    """dict/list 안의 모든 문자열을 마스킹한다. skip_keys 필드(예: 사업자등록번호)는 그대로 둔다."""
    masks: list[dict[str, Any]] = []

    def walk(v: Any) -> Any:
        if isinstance(v, str):
            masked, m = mask_pii(v)
            masks.extend(m)
            return masked
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: (x if k in skip_keys else walk(x)) for k, x in v.items()}
        return v

    return walk(copy.deepcopy(value)), masks


# ---------------------------------------------------------------- 쪽·조항 보존 (01-04)

_PAGE_MARK = re.compile(
    r"^\s*(?:[-=_*]{2,}\s*)?(?:(?:페이지|page|p\.?)\s*(\d+)|(\d+)\s*쪽)\s*(?:쪽)?\s*(?:[-=_*]{2,})?\s*$",
    re.IGNORECASE,
)
_INLINE_PAGE = re.compile(r"\[\s*(?:p\.?|페이지|page)\s*(\d+)\s*\]", re.IGNORECASE)
_HEADING_ARTICLE = re.compile(
    r"^(?P<head>제\s*\d+\s*조(?:\s*의\s*\d+)?(?:\s*\([^)]{0,40}\))?)(?P<rest>.*)$"
)
_HEADING_CIRCLED = re.compile(r"^(?P<head>[①-⑩](?:\s*[^\n]{0,30})?)(?P<rest>.*)$")
_HEADING_NUM_KW = re.compile(
    r"^(?P<head>\d{1,2}[.)]\s*(?:환불|위약금|해지|해제|양도|승계|이용|회원|개인정보|분쟁|관할|기타|수강|중도|연기|휴회|유효기간|만료|책임|손해배상|계약|할부|결제)[^\n]{0,30})(?P<rest>.*)$"
)
_HEADING_BULLET = re.compile(r"^(?P<head>[■□◆▶●]\s*[^\n]{1,30})(?P<rest>.*)$")
_CLAUSE_TITLE_HINT = re.compile(r"\(([^)]{1,30})\)")


def split_pages(text: str) -> tuple[list[tuple[int, str]], str]:
    """[(쪽 번호, 쪽 텍스트)]와 쪽 번호 출처.

    - 폼피드(\\f)가 있으면 그 경계로 나눈다 (번호는 1부터).
    - '페이지 2' / '[p.2]' 표지가 있으면 그 번호를 쓴다.
    - 표지가 없으면 텍스트 전체를 1쪽으로 보되 page_source='single_page'로 명시한다.
    - 텍스트가 비어 있으면 [] (쪽을 지어내지 않는다).
    """
    if not text or not text.strip():
        return [], "none"
    if "\f" in text:
        parts = text.split("\f")
        return [(i + 1, p) for i, p in enumerate(parts) if p.strip()], "form_feed"
    lines = text.splitlines()
    if any(_PAGE_MARK.match(ln) for ln in lines):
        pages: list[tuple[int, str]] = []
        current_no: int | None = None
        buf: list[str] = []
        for ln in lines:
            m = _PAGE_MARK.match(ln)
            if m:
                if current_no is not None and "\n".join(buf).strip():
                    pages.append((current_no, "\n".join(buf)))
                current_no = int(m.group(1) or m.group(2))
                buf = []
            else:
                buf.append(ln)
        if current_no is not None and "\n".join(buf).strip():
            pages.append((current_no, "\n".join(buf)))
        if pages:
            return pages, "page_marker"
    if _INLINE_PAGE.search(text):
        pages = []
        current_no = 1
        buf = []
        for ln in lines:
            m = _INLINE_PAGE.search(ln)
            if m:
                if "\n".join(buf).strip():
                    pages.append((current_no, "\n".join(buf)))
                current_no = int(m.group(1))
                buf = [ln[: m.start()] + ln[m.end() :]]
            else:
                buf.append(ln)
        if "\n".join(buf).strip():
            pages.append((current_no, "\n".join(buf)))
        return pages, "inline_page_marker"
    return [(1, text)], "single_page"


def _match_heading(line: str) -> tuple[str, str, str] | None:
    """(머리글, 제목, 첫 줄에 붙은 본문) 또는 None."""
    s = line.strip()
    for rx in (_HEADING_ARTICLE, _HEADING_CIRCLED, _HEADING_NUM_KW, _HEADING_BULLET):
        m = rx.match(s)
        if m:
            head, rest = m.group("head").strip(), m.group("rest").strip()
            return head, _clause_title(head), rest
    return None


def _clause_title(heading: str) -> str:
    m = _CLAUSE_TITLE_HINT.search(heading)
    if m:
        return m.group(1).strip()
    cleaned = re.sub(
        r"^(?:제\s*\d+\s*조(?:\s*의\s*\d+)?|[①-⑩]|\d{1,2}[.)]|[■□◆▶●])\s*", "", heading
    )
    return (cleaned or heading).strip()[:40]


def _clauses_in_page(page_no: int, page_text: str) -> list[dict[str, Any]]:
    lines = page_text.splitlines()
    offsets: list[int] = []
    offset = 0
    for ln in lines:
        offsets.append(offset)
        offset += len(ln) + 1  # splitlines 기준 '\n' 길이
    starts: list[tuple[int, str, str, str]] = []  # (줄, 머리글, 제목, 첫 줄 본문)
    for i, ln in enumerate(lines):
        hit = _match_heading(ln)
        if hit:
            starts.append((i, *hit))
    out: list[dict[str, Any]] = []
    for n, (s, heading, title, rest) in enumerate(starts, 1):
        e = starts[n][0] if n < len(starts) else len(lines)
        block_lines = lines[s:e]
        text = "\n".join(block_lines).strip()
        if len(text) < len(heading) + 2:  # 제목만 있고 본문이 없는 줄은 조항으로 보지 않는다
            continue
        body_text = "\n".join([*([rest] if rest else []), *block_lines[1:]]).strip()
        char_start = offsets[s]
        char_end = offsets[e - 1] + len(lines[e - 1])
        out.append(
            {
                "clause_id": f"p{page_no}-c{n}",
                "title": title,
                "heading": heading,
                "text": text,
                "body": body_text or text,
                "page": page_no,
                "page_known": True,
                "char_start": char_start,
                "char_end": char_end,
            }
        )
    return out


def extract_clauses(pages: list[tuple[int, str]], page_source: str) -> list[dict[str, Any]]:
    """쪽마다 조항 머리(제N조·①·1. 환불 …)로 나눠 원문을 그대로 보존한다."""
    out: list[dict[str, Any]] = []
    known = page_source != "none"
    for page_no, text in pages:
        for c in _clauses_in_page(page_no, text):
            c["page_known"] = known
            out.append(c)
    return out


# 필드 대조·좌표 기준 목록 (수정 이력 비교에도 쓴다)
FIELD_PATHS: tuple[str, ...] = (
    "business.name",
    "business.branch",
    "business.biz_reg_no",
    "contract.product_name",
    "contract.total_sessions",
    "contract.price",
    "contract.signed_on",
    "contract.expires_on",
    "payment.method",
    "payment.amount",
    "payment.paid_on",
    "payment.card_label",
    "payment.installment.months",
    "payment.installment.paid_count",
    "payment.installment.next_billing_on",
    "usage.used_sessions",
    "usage.last_used_on",
)

_AMOUNT_FIELDS = {"contract.price", "payment.amount"}
_DATE_FIELDS = {
    "contract.signed_on",
    "contract.expires_on",
    "payment.paid_on",
    "payment.installment.next_billing_on",
    "usage.last_used_on",
}
_METHOD_WORDS = {
    "card_installment": ["할부"],
    "card_lump_sum": ["일시불"],
    "bank_transfer": ["계좌이체", "계좌 이체", "이체"],
    "cash": ["현금"],
}
LOW_CONFIDENCE = 0.75


def dotted_get(data: Any, path: str) -> Any:
    node = data
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def flatten_draft(draft: dict[str, Any]) -> dict[str, Any]:
    """중첩 초안을 점 표기 경로의 평면 dict로 (FIELD_PATHS만)."""
    return {path: dotted_get(draft, path) for path in FIELD_PATHS}


def diff_draft(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """사용자가 초안에서 고친 필드 목록 [{field, before, after}]. 같은 값·빈→빈은 뺀다."""
    b, a = flatten_draft(before), flatten_draft(after)
    out: list[dict[str, Any]] = []
    for path in FIELD_PATHS:
        before_v, after_v = b.get(path), a.get(path)
        if before_v in (None, "", {}, []) and after_v in (None, "", {}, []):
            continue
        if before_v != after_v:
            out.append({"field": path, "before": before_v, "after": after_v})
    return out


def _union_bbox(boxes: list[Any]) -> list[float] | None:
    good = [b for b in boxes if isinstance(b, (list, tuple)) and len(b) == 4]
    if not good:
        return None
    return [
        round(min(float(b[0]) for b in good), 2),
        round(min(float(b[1]) for b in good), 2),
        round(max(float(b[2]) for b in good), 2),
        round(max(float(b[3]) for b in good), 2),
    ]


def _annotate_line_spans(page: dict[str, Any]) -> None:
    """쪽 텍스트 안에서 줄 텍스트의 문자 범위를 찾아 둔다(bbox→조항·필드 좌표 계산용)."""
    text = page.get("text") or ""
    cursor = 0
    for ln in page.get("lines") or []:
        t = str(ln.get("text") or "").strip()
        ln["char_start"] = None
        ln["char_end"] = None
        if not t:
            continue
        pos = text.find(t, cursor)
        if pos < 0:
            pos = text.find(t)
        if pos >= 0:
            ln["char_start"] = pos
            ln["char_end"] = pos + len(t)
            cursor = pos + len(t)


def _bbox_for_range(page: dict[str, Any], start: int, end: int) -> list[float] | None:
    boxes = []
    confs = []
    for ln in page.get("lines") or []:
        cs, ce = ln.get("char_start"), ln.get("char_end")
        if cs is None or ce is None:
            continue
        if cs < end and ce > start and ln.get("bbox"):
            boxes.append(ln["bbox"])
            if isinstance(ln.get("confidence"), (int, float)):
                confs.append(float(ln["confidence"]))
    box = _union_bbox(boxes)
    conf = round(sum(confs) / len(confs), 4) if confs else None
    return box, conf


def _prepare_pages(
    text: str, pages_in: list[dict[str, Any]] | None
) -> tuple[list[dict[str, Any]], str]:
    """쪽 목록(마스킹 전)을 만든다. 엔진이 준 쪽이 있으면 그대로, 없으면 텍스트에서 나눈다."""
    out: list[dict[str, Any]] = []
    if pages_in:
        for idx, raw in enumerate(pages_in):
            no = int(raw.get("page") or idx + 1)
            raw_text = str(raw.get("text") or "")
            lines = []
            for ln in raw.get("lines") or []:
                lines.append(
                    {
                        "text": str(ln.get("text") or ""),
                        "bbox": ln.get("bbox"),
                        "confidence": ln.get("confidence"),
                    }
                )
            source = raw.get("source") or (
                "ocr"
                if raw.get("ocr_status") == "recognized"
                else "text_layer"
                if raw_text.strip()
                else "empty"
            )
            out.append(
                {
                    "page": no,
                    "text": raw_text,
                    "source": source,
                    "ocr_status": raw.get("ocr_status"),
                    "engine": raw.get("engine"),
                    "width": raw.get("width"),
                    "height": raw.get("height"),
                    "lines": lines,
                }
            )
        source_name = "document_pages" if len(out) > 1 else "single_page"
        return out, source_name
    pages, page_source = split_pages(text or "")
    for no, txt in pages:
        out.append(
            {
                "page": no,
                "text": txt,
                "source": "text_layer",
                "ocr_status": "text_layer",
                "engine": None,
                "width": None,
                "height": None,
                "lines": [],
            }
        )
    return out, page_source


def _field_search_patterns(path: str, value: Any) -> list[tuple[str, re.Pattern]]:
    """원문에서 필드 값을 찾을 정규식 후보. (종류, 패턴)"""
    out: list[tuple[str, re.Pattern]] = []
    if value in (None, "", {}, []):
        return out
    if path in _AMOUNT_FIELDS and isinstance(value, (int, float)):
        n = int(value)
        for cand in {f"{n:,}", str(n)}:
            out.append(("text", re.compile(re.escape(cand))))
    elif path in _DATE_FIELDS and isinstance(value, str):
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", value)
        if m:
            y, mo, d = m.groups()
            out.append(
                (
                    "text",
                    re.compile(rf"{y}\s*[.\-/년]\s*0?{int(mo)}\s*[.\-/월]\s*0?{int(d)}\s*일?"),
                )
            )
    elif path == "payment.method":
        for word in _METHOD_WORDS.get(str(value), [str(value)]):
            out.append(("text", re.compile(re.escape(word))))
    elif path == "contract.total_sessions":
        if isinstance(value, (int, float)):
            n = int(value)
            out.append(
                (
                    "text",
                    re.compile(
                        rf"(?:총\s*)?(?:횟수|회차|수업\s*횟수|이용\s*횟수|사용\s*횟수)\s*[:：]?\s*{n}\s*(?:회|번)?"
                    ),
                )
            )
            out.append(("text", re.compile(rf"(?<!\d){n}\s*회")))
            out.append(("text", re.compile(rf"(?<!\d){n}(?!\d)")))
    elif path == "usage.used_sessions":
        if isinstance(value, (int, float)):
            n = int(value)
            out.append(
                (
                    "text",
                    re.compile(
                        rf"(?:사용\s*횟수|이용\s*횟수|사용\s*회차|이용\s*회차)\s*[:：]?\s*{n}"
                    ),
                )
            )
            out.append(("text", re.compile(rf"(?<!\d){n}\s*회")))
            out.append(("text", re.compile(rf"(?<!\d){n}(?!\d)")))
    elif isinstance(value, (int, float)):
        out.append(("text", re.compile(re.escape(str(int(value))))))
    else:
        text = str(value).strip()
        if text:
            out.append(("text", re.compile(re.escape(text))))
    return out


def _locate_fields(
    pages: list[dict[str, Any]], masked_draft: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """각 필드 값이 어느 쪽·문자 범위·bbox에서 왔는지 찾는다. 못 찾으면 evidence 없음."""
    evidence: list[dict[str, Any]] = []
    by_field: dict[str, dict[str, Any]] = {}
    for path in FIELD_PATHS:
        value = dotted_get(masked_draft, path)
        patterns = _field_search_patterns(path, value)
        if not patterns:
            continue
        hit = None
        for page in pages:
            text = page.get("text") or ""
            for _kind, rx in patterns:
                m = rx.search(text)
                if m:
                    hit = (page, m.start(), m.end())
                    break
            if hit:
                break
        if not hit:
            continue
        page, start, end = hit
        bbox, conf = _bbox_for_range(page, start, end)
        ev = {
            "field": path,
            "value": value,
            "page": page["page"],
            "char_start": start,
            "char_end": end,
            "matched_text": page["text"][start:end][:120],
            "bbox": bbox,
            "page_width": page.get("width"),
            "page_height": page.get("height"),
            "confidence": conf,
        }
        evidence.append(ev)
        by_field[path] = ev
    return evidence, by_field


def _field_meta(
    masked_draft: dict[str, Any],
    by_field: dict[str, dict[str, Any]],
    *,
    ocr_status: str,
    measured: bool,
    store_text: bool,
) -> dict[str, dict[str, Any]]:
    """필드별 신뢰·불확실 사유. 실제 OCR이 아니면 모두 '확인 필요'로 표시한다."""
    meta: dict[str, dict[str, Any]] = {}
    for path in FIELD_PATHS:
        value = dotted_get(masked_draft, path)
        present = value not in (None, "", {}, [])
        ev = by_field.get(path)
        confidence = ev.get("confidence") if ev else None
        if not store_text:
            source = "unverified_no_source"
        elif measured:
            source = "ocr"
        elif ocr_status in ("text_layer", "stub_text"):
            source = "rule_stub_text_layer"
        else:
            source = "rule_stub"
        uncertain = False
        reason: str | None = None
        if not present:
            uncertain, reason = True, "missing"
        elif not measured:
            uncertain = True
            reason = (
                "unverified_not_ocr"
                if (ev is not None and store_text)
                else "unverified_not_located"
            )
        elif not store_text or ev is None:
            uncertain, reason = True, "not_located_in_source"
        elif confidence is not None and confidence < LOW_CONFIDENCE:
            uncertain, reason = True, "low_confidence"
        meta[path] = {
            "present": present,
            "uncertain": uncertain,
            "reason": reason,
            "confidence": confidence,
            "source": source,
            "page": ev.get("page") if ev else None,
            "char_start": ev.get("char_start") if ev else None,
            "char_end": ev.get("char_end") if ev else None,
            "bbox": ev.get("bbox") if ev else None,
        }
    return meta


def build_source_record(
    *,
    text: str,
    draft: dict[str, Any],
    parser: str,
    pages: list[dict[str, Any]] | None = None,
    quality: dict[str, Any] | None = None,
    ocr_status: str | None = None,
    engine: str | None = None,
    measured: bool = False,
    model: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """파싱 결과에서 (마스킹된 원문·쪽·조항·좌표·품질 기록, 마스킹된 draft)을 만든다."""
    status = ocr_status or ("stub_text" if text.strip() else "ocr_pending")
    raw_pages, page_source = _prepare_pages(text or "", pages)
    # 원문·조항·줄은 마스킹한 뒤에만 보관한다
    masked_pages: list[dict[str, Any]] = []
    m_lines: list[dict[str, Any]] = []
    m_p: list[dict[str, Any]] = []
    residual: list[str] = []
    for pg in raw_pages:
        masked_text, masks_page = mask_pii(pg["text"])
        m_p.extend(masks_page)
        lines = []
        for ln in pg["lines"]:
            masked_line, m_l = mask_pii(ln["text"])
            m_lines.extend(m_l)
            lines.append({**ln, "text": masked_line})
        page_out = {
            "page": pg["page"],
            "text": masked_text,
            "char_count": len(masked_text),
            "source": pg["source"],
            "ocr_status": pg.get("ocr_status"),
            "engine": pg.get("engine"),
            "width": pg.get("width"),
            "height": pg.get("height"),
            "lines": lines,
        }
        _annotate_line_spans(page_out)
        masked_pages.append(page_out)
        residual += [k for k in scan_pii(masked_text)]
    clauses: list[dict[str, Any]] = []
    for pg in masked_pages:
        for c in _clauses_in_page(pg["page"], pg["text"]):
            c["page_known"] = True
            box, conf = _bbox_for_range(pg, c["char_start"], c["char_end"])
            c["bbox"] = box
            c["confidence"] = conf
            c["page_width"] = pg.get("width")
            c["page_height"] = pg.get("height")
            clauses.append(c)
    masked_clauses, m_clauses = mask_deep(clauses)
    raw_masked, m_text = mask_pii(text or "")
    # 마스킹 뒤에 아직 패턴이 남아 있으면(감지 실패) 원문을 저장하지 않는다 (fail-closed)
    residual += scan_pii(raw_masked)
    residual += [
        k
        for c in masked_clauses
        for k in scan_pii(str(c.get("text", "")) + str(c.get("title", "")))
    ]
    residual += [k for pg in masked_pages for ln in pg["lines"] for k in scan_pii(ln["text"])]
    store_text = not residual
    # 사업자등록번호는 공개 정보라 가리지 않는다 (개인정보 패턴과 숫자 모양이 비슷함)
    masked_draft, m_draft = mask_deep(draft, skip_keys=frozenset({"biz_reg_no", "business_reg_no"}))
    # 조항이 있으면 draft.contract.clauses 에도 ContractClause 모양으로 넣는다 (기존 스키마 그대로)
    if masked_clauses:
        contract = masked_draft.setdefault("contract", {})
        if isinstance(contract, dict) and not contract.get("clauses"):
            contract["clauses"] = [
                {"clause_id": c["clause_id"], "title": c["title"], "text": c["text"]}
                for c in masked_clauses
            ]
    stored_pages = masked_pages if store_text else []
    evidence, by_field = _locate_fields(stored_pages, masked_draft) if store_text else ([], {})
    meta = _field_meta(
        masked_draft, by_field, ocr_status=status, measured=measured, store_text=store_text
    )
    record: dict[str, Any] = {
        "page_count": len(masked_pages),
        "page_source": page_source,
        "pages": stored_pages,
        "clauses": masked_clauses if store_text else [],
        "field_evidence": evidence,
        "field_meta": meta,
        "source_text_masked": raw_masked[:50000] if store_text else None,
        "source_text_sha256": hashlib.sha256(raw_masked.encode("utf-8")).hexdigest()
        if store_text
        else None,
        "privacy": {
            "masked": bool(m_text or m_clauses or m_draft or m_lines or m_p),
            "count": len(m_text) + len(m_draft) + len(m_lines),
            "kinds": sorted({m["kind"] for m in (m_text + m_clauses + m_draft + m_lines + m_p)}),
            "source_stored": store_text,
        },
        "parser": parser,
        "ocr": {
            "status": status,
            "engine": engine,
            "measured": bool(measured),
            "verified": bool(measured),
            "model": model,
            "note": "measured=true는 실제 OCR/Vision 엔진이 글자를 읽은 경우만이에요"
            if measured
            else "실제 OCR이 실행되지 않았어요 (규칙/텍스트층 추출)",
        },
        "quality": quality,
    }
    return record, masked_draft


PASS_CLAUSES = "pass_clauses"


def save_pass_clauses(store, pass_, intake: dict[str, Any]) -> None:
    """확정된 이용권에 intake 의 쪽·조항·좌표·품질·수정이력 기록을 붙인다."""
    clauses = intake.get("clauses") or []
    if not clauses and not intake.get("source_text_masked"):
        return
    body = {
        "pass_id": pass_.pass_id,
        "contract_version": pass_.contract.version,
        "intake_id": intake.get("intake_id"),
        "page_count": intake.get("page_count"),
        "page_source": intake.get("page_source"),
        "pages": intake.get("pages") or [],
        "clauses": clauses,
        "field_evidence": intake.get("field_evidence") or [],
        "field_meta": intake.get("field_meta") or {},
        "quality": intake.get("quality"),
        "ocr": intake.get("ocr_meta")
        or {
            "status": intake.get("ocr_status"),
            "engine": intake.get("ocr_engine"),
            "measured": bool(intake.get("ocr_measured")),
            "verified": bool(intake.get("ocr_measured")),
            "model": intake.get("ocr_model"),
        },
        "edits": intake.get("edits") or [],
        "revisions": intake.get("revisions") or [],
        "source_text_masked": intake.get("source_text_masked"),
        "source_text_sha256": intake.get("source_text_sha256"),
        "privacy": intake.get("privacy") or {},
    }
    with store.lock:
        store.put_doc(PASS_CLAUSES, pass_.pass_id, body)


def append_pass_edits(
    store, pass_id: str, edits: list[dict[str, Any]], *, at: str, via: str = "pass_patch"
) -> dict[str, Any] | None:
    """이용권 저장 뒤 수정한 값도 수정 이력에 남긴다."""
    if not edits:
        return None
    hit = store.get_doc(PASS_CLAUSES, pass_id)
    if hit is None:
        return None
    with store.lock:
        _, body = store.get_doc(PASS_CLAUSES, pass_id)
        body = dict(body)
        stamped = [{**e, "at": at, "via": via} for e in edits]
        body["edits"] = [*(body.get("edits") or []), *stamped]
        body["revisions"] = [*(body.get("revisions") or []), {"at": at, "via": via, "edits": edits}]
        store.put_doc(PASS_CLAUSES, pass_id, body)
        return body


def get_pass_clauses(store, pass_) -> dict[str, Any]:
    """저장된 쪽·조항 기록. 없으면 이용권 조항에 쪽 불명을 붙여 돌려준다."""
    hit = store.get_doc(PASS_CLAUSES, pass_.pass_id)
    if hit is not None:
        _, body = hit
        clauses = [
            {
                **c,
                "page_known": bool(c.get("page") is not None and c.get("page_known", True)),
            }
            for c in (body.get("clauses") or [])
        ]
        return {
            "pass_id": pass_.pass_id,
            "page_count": body.get("page_count"),
            "page_source": body.get("page_source"),
            "source_text_sha256": body.get("source_text_sha256"),
            "clauses": clauses,
            "ocr": body.get("ocr"),
            "quality": body.get("quality"),
            "field_meta": body.get("field_meta") or {},
            "field_evidence": body.get("field_evidence") or [],
            "edits": body.get("edits") or [],
        }
    clauses = [
        {
            "clause_id": c.clause_id,
            "title": c.title,
            "text": c.text,
            "page": None,
            "page_known": False,
        }
        for c in pass_.contract.clauses
    ]
    return {
        "pass_id": pass_.pass_id,
        "page_count": None,
        "page_source": "none",
        "source_text_sha256": None,
        "clauses": clauses,
        "ocr": None,
        "quality": None,
        "field_meta": {},
        "field_evidence": [],
        "edits": [],
    }


def get_pass_ocr_record(store, pass_) -> dict[str, Any]:
    """이용권에 저장된 OCR 기록 전체(마스킹된 원문·쪽·줄 bbox·조항·필드 좌표·수정이력)."""
    hit = store.get_doc(PASS_CLAUSES, pass_.pass_id)
    if hit is None:
        return {
            "pass_id": pass_.pass_id,
            "has_record": False,
            "page_count": None,
            "page_source": "none",
            "pages": [],
            "clauses": get_pass_clauses(store, pass_)["clauses"],
            "field_evidence": [],
            "field_meta": {},
            "quality": None,
            "ocr": None,
            "edits": [],
            "revisions": [],
            "editable": True,  # 등록된 이용권은 PATCH /api/passes/{id}로 고칠 수 있다
            "privacy": {},
        }
    _, body = hit
    clauses = [
        {
            **c,
            "page_known": bool(c.get("page") is not None and c.get("page_known", True)),
        }
        for c in (body.get("clauses") or [])
    ]
    return {
        "pass_id": pass_.pass_id,
        "has_record": True,
        "contract_version": body.get("contract_version"),
        "intake_id": body.get("intake_id"),
        "page_count": body.get("page_count"),
        "page_source": body.get("page_source"),
        "pages": body.get("pages") or [],
        "clauses": clauses,
        "field_evidence": body.get("field_evidence") or [],
        "field_meta": body.get("field_meta") or {},
        "quality": body.get("quality"),
        "ocr": body.get("ocr"),
        "edits": body.get("edits") or [],
        "revisions": body.get("revisions") or [],
        "source_text_masked": body.get("source_text_masked"),
        "source_text_sha256": body.get("source_text_sha256"),
        "editable": True,  # 등록된 이용권은 PATCH /api/passes/{id}로 고칠 수 있다
        "privacy": body.get("privacy") or {},
    }


def verify_clause_quotes(store, pass_) -> dict[str, Any]:
    """보존한 조항 원문이 보존한 원문 텍스트 안에 그대로 있는지 확인한다."""
    hit = store.get_doc(PASS_CLAUSES, pass_.pass_id)
    source = (hit[1].get("source_text_masked") if hit else None) or ""
    out = []
    for c in get_pass_clauses(store, pass_)["clauses"]:
        text = (c.get("text") or "").strip()
        ok = bool(text and source and text in source)
        out.append({**c, "quote_verified": ok if source else None})
    return {"pass_id": pass_.pass_id, "clauses": out}


# ---------------------------------------------------------------- OCR 비용 한도 (01-12)

OCR_LEDGER = "ocr_usage"


class OcrBudgetExceeded(Exception):
    def __init__(self, kind: str, detail: str, retry_after: int = 3600) -> None:
        super().__init__(detail)
        self.code = "ocr_budget_exceeded"
        self.kind = kind
        self.detail = detail
        self.status = 429
        self.retry_after = retry_after


def _period(as_of: datetime) -> tuple[str, str]:
    kst = as_of.astimezone(KST) if as_of.tzinfo else as_of.replace(tzinfo=KST)
    return kst.date().isoformat(), kst.strftime("%Y-%m")


def _ledger(store) -> dict[str, Any]:
    hit = store.get_doc(OCR_LEDGER, "ledger")
    return dict(hit[1]) if hit else {}


def limits_from(settings: Any, override: dict[str, Any] | None = None) -> dict[str, Any]:
    base = {
        "daily": int(getattr(settings, "ocr_daily_call_limit", 20)),
        "monthly": int(getattr(settings, "ocr_monthly_call_limit", 100)),
        "cost_per_call_usd": float(getattr(settings, "ocr_cost_per_call_usd", 0.01)),
    }
    if override:
        base.update({k: v for k, v in override.items() if v is not None})
    return base


def ocr_usage(
    store, *, as_of: datetime | None = None, limits: dict[str, Any] | None = None
) -> dict:
    """지금 기간의 사용량·남은 한도. 0 한도는 '끔'이 아니라 '호출 금지'로 본다."""
    at = as_of or _now()
    day, month = _period(at)
    led = _ledger(store)
    day_calls = led.get("day_calls", 0) if led.get("day") == day else 0
    month_calls = led.get("month_calls", 0) if led.get("month") == month else 0
    lim = limits or limits_from(None)
    return {
        "as_of": at.isoformat(),
        "day": day,
        "month": month,
        "day_calls": day_calls,
        "month_calls": month_calls,
        "total_calls": int(led.get("total_calls", 0)),
        "day_limit": lim["daily"],
        "month_limit": lim["monthly"],
        "day_remaining": max(int(lim["daily"]) - day_calls, 0),
        "month_remaining": max(int(lim["monthly"]) - month_calls, 0),
        "est_cost_usd": round(float(led.get("est_cost_usd", 0.0)), 4),
    }


def reserve_ocr_call(store, *, as_of: datetime | None = None, limits: dict[str, Any]) -> dict:
    """유료 OCR 호출 1회를 한도 안에서 차감한다. 넘으면 OcrBudgetExceeded(429)."""
    at = as_of or _now()
    day, month = _period(at)
    with store.lock:
        led = _ledger(store)
        day_calls = led.get("day_calls", 0) if led.get("day") == day else 0
        month_calls = led.get("month_calls", 0) if led.get("month") == month else 0
        if day_calls >= int(limits["daily"]):
            raise OcrBudgetExceeded(
                "daily",
                f"오늘 OCR 호출 한도({limits['daily']}회)를 다 썼어요. 내일 다시 시도해 주세요",
            )
        if month_calls >= int(limits["monthly"]):
            raise OcrBudgetExceeded(
                "monthly",
                f"이번 달 OCR 호출 한도({limits['monthly']}회)를 다 썼어요. "
                "다음 달에 다시 시도해 주세요",
            )
        new = {
            "day": day,
            "month": month,
            "day_calls": day_calls + 1,
            "month_calls": month_calls + 1,
            "total_calls": int(led.get("total_calls", 0)) + 1,
            "est_cost_usd": round(
                float(led.get("est_cost_usd", 0.0)) + float(limits.get("cost_per_call_usd", 0.0)), 6
            ),
            "updated_at": at.isoformat(),
        }
        store.put_doc(OCR_LEDGER, "ledger", new)
    return new


def is_paid_parser(parser: Any) -> bool:
    """실제 유료 Vision 호출을 하는 파서인지 (테스트 fake·규칙 stub은 무료)."""
    return getattr(parser, "name", "") == "openai_vision"


def intake_record_to_disk_safe(intake: dict[str, Any]) -> dict[str, Any]:
    """저장 전에 절대 원문 PII가 남지 않도록 한 번 더 확인한다 (방어선)."""
    out = dict(intake)
    if out.get("source_text_masked") and scan_pii(out["source_text_masked"]):
        out["source_text_masked"] = None
        out["source_text_sha256"] = None
        out["pages"] = []
        out["clauses"] = []
        out["field_evidence"] = []
        out["privacy"] = {**(out.get("privacy") or {}), "source_stored": False}
    return out


def clauses_for_draft_from_text(text: str) -> list[dict[str, Any]]:
    """테스트·도구용 간단 함수: 텍스트 → 마스킹된 조항 목록."""
    pages, src = split_pages(text)
    clauses = extract_clauses(pages, src)
    masked, _ = mask_deep(clauses)
    return masked


__all__ = [
    "FIELD_PATHS",
    "OcrBudgetExceeded",
    "PASS_CLAUSES",
    "append_pass_edits",
    "build_source_record",
    "clauses_for_draft_from_text",
    "diff_draft",
    "dotted_get",
    "extract_clauses",
    "flatten_draft",
    "get_pass_clauses",
    "get_pass_ocr_record",
    "intake_record_to_disk_safe",
    "is_paid_parser",
    "limits_from",
    "mask_deep",
    "mask_pii",
    "ocr_usage",
    "reserve_ocr_call",
    "save_pass_clauses",
    "scan_pii",
    "split_pages",
    "verify_clause_quotes",
]
