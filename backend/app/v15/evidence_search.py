"""F09-06 증빙 검색 — 저장된 증빙 원문에서 키워드를 찾는다.

지금까지는 이용권별 증빙 목록만 볼 수 있었다. 여기서는 내 모든 증빙(또는 한 이용권의 증빙)의
**원문 텍스트**에서 키워드를 찾고, 어디에 어떤 단어가 걸렸는지 문맥(스니펫)과 함께 돌려준다.

- 원문은 업로드 문서의 마스킹 원문 전체(`pass_intake.source_text_masked`), 수동 증빙의
  저장된 마스킹 원문(`evidence_text`), 없으면 300자 `text_excerpt`를 쓴다. 없는 원문을 지어내지
  않고 `text_source`로 무엇을 검색했는지 밝힌다.
- 키워드 여러 개는 모두 들어 있는 증빙만 찾는다(AND). 띄어쓰기를 빼고도 한 번 더 비교한다
  (한국어는 띄어쓰기가 달라도 같은 말인 경우가 많아서).
- 파일 이름과 증빙 핵심 정보(업체명·계약일·금액)에서 걸린 것도 함께 표시한다.
- 외부 검색 엔진·유료 API 없이 저장소 안에서 결정형으로 찾는다.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from app.p0b import ocr_guard
from app.v15 import evidence_links as ev
from app.v15.evidence_bundle import KIND_LABEL, STATUS_LABEL, evidence_text_for_search

MAX_QUERY_LEN = 200
MAX_TOKENS = 8
MAX_LIMIT = 100
SNIPPET_RADIUS = 40
MAX_SNIPPETS = 3

FIELD_LABEL = {"text": "원문", "filename": "파일 이름", "identifiers": "핵심 정보"}


class SearchError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").lower().split())


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", _norm(text))


def parse_tokens(query: str) -> tuple[str, list[str]]:
    raw = (query or "").strip()
    if not raw:
        raise SearchError(422, "query_required", "찾을 키워드를 입력해 주세요")
    if len(raw) > MAX_QUERY_LEN:
        raise SearchError(422, "query_too_long", f"키워드는 {MAX_QUERY_LEN}자까지 입력할 수 있어요")
    norm = _norm(raw)
    tokens = list(dict.fromkeys(norm.split()))
    if not tokens:
        raise SearchError(422, "query_required", "찾을 키워드를 입력해 주세요")
    if len(tokens) > MAX_TOKENS:
        raise SearchError(
            422, "too_many_keywords", f"키워드는 한 번에 {MAX_TOKENS}개까지 찾을 수 있어요"
        )
    return raw, tokens


def _meta_text(item: dict[str, Any], linked_pass: dict[str, Any] | None) -> tuple[str, str]:
    ident = item.get("identifiers") or {}
    ident_parts = []
    for key in ("business_name", "contract_no", "signed_on", "amount", "total_sessions"):
        value = ident.get(key)
        if value is not None and str(value).strip():
            ident_parts.append(str(value))
    filename = ocr_guard.mask_filename(item.get("filename")) or ""
    ident_text = " ".join(ident_parts)
    if linked_pass and linked_pass.get("place"):
        ident_text = f"{ident_text} {linked_pass['place']}".strip()
    return filename, ident_text


def _count(hay: str, hay_compact: str, token: str) -> int:
    n = hay.count(token)
    token_compact = _compact(token)
    if token_compact:
        n = max(n, hay_compact.count(token_compact))
    return n


def _contains(hay: str, hay_compact: str, token: str) -> bool:
    if token in hay:
        return True
    token_compact = _compact(token)
    return bool(token_compact) and token_compact in hay_compact


def _snippet(text: str, tokens: list[str]) -> dict[str, Any] | None:
    """원문에서 처음 걸린 자리 주변을 잘라 내고, 스니펫 안의 걸린 구간을 표시한다."""
    if not text:
        return None
    low = text.lower()
    low_compact = re.sub(r"\s+", "", low)
    # compact 문자열 위치 → 원문 위치 대응표
    compact_map: list[int] = []
    for i, ch in enumerate(low):
        if not ch.isspace():
            compact_map.append(i)
    hits: list[tuple[int, int]] = []
    for token in tokens:
        start = low.find(token)
        if start >= 0:
            hits.append((start, start + len(token)))
            continue
        tc = _compact(token)
        pos = low_compact.find(tc) if tc else -1
        if pos >= 0 and pos < len(compact_map):
            s = compact_map[pos]
            e = compact_map[min(pos + len(tc) - 1, len(compact_map) - 1)] + 1
            hits.append((s, e))
    if not hits:
        return None
    hits.sort()
    anchor = hits[0][0]
    start = max(anchor - SNIPPET_RADIUS, 0)
    end = min(max(h[1] for h in hits) + SNIPPET_RADIUS, len(text))
    snip = text[start:end]
    marks: list[list[int]] = []
    for s, e in hits:
        if s >= start and e <= end:
            a, b = s - start, e - start
            if marks and a <= marks[-1][1]:
                marks[-1][1] = max(marks[-1][1], b)
            else:
                marks.append([a, b])
    out = {
        "text": ("…" if start > 0 else "") + snip + ("…" if end < len(text) else ""),
        "highlights": marks,
    }
    # 앞에 붙인 말줄임표(1자)만큼 위치를 민다
    if start > 0:
        out["highlights"] = [[a + 1, b + 1] for a, b in marks]
    return out


def _linked_pass(store, pass_id: str | None) -> dict[str, Any] | None:
    if not pass_id:
        return None
    p = store.get_pass(pass_id)
    if p is None:
        return None
    place = p.business.name + (f" {p.business.branch}" if p.business.branch else "")
    return {
        "pass_id": p.pass_id,
        "place": place,
        "business_name": p.business.name,
        "product_name": p.contract.product_name,
    }


def search_evidence(
    store,
    query: str,
    *,
    pass_id: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    raw_query, tokens = parse_tokens(query)
    limit = max(1, min(int(limit or 30), MAX_LIMIT))
    phrase = _norm(raw_query)
    phrase_compact = _compact(raw_query)
    rows = ev.list_evidence(store, pass_id=pass_id)
    found: list[dict[str, Any]] = []
    for item in rows:
        if kind and item.get("kind") != kind:
            continue
        if status and item.get("status") != status:
            continue
        linked = _linked_pass(store, item.get("pass_id"))
        text, text_source = evidence_text_for_search(store, item)
        filename, ident_text = _meta_text(item, linked)
        hay_text = _norm(text)
        hay_text_compact = _compact(text)
        hay_file = _norm(filename)
        hay_ident = _norm(ident_text)
        hay_all = " ".join((hay_text, hay_file, hay_ident)).strip()
        hay_all_compact = _compact(hay_all)
        if not all(_contains(hay_all, hay_all_compact, t) for t in tokens):
            continue
        matched_terms: list[str] = []
        match_count = 0
        matched_in: set[str] = set()
        for t in tokens:
            in_text = _contains(hay_text, hay_text_compact, t)
            in_file = _contains(hay_file, _compact(hay_file), t)
            in_ident = _contains(hay_ident, _compact(hay_ident), t)
            if not (in_text or in_file or in_ident):
                continue
            matched_terms.append(t)
            if in_text:
                matched_in.add("text")
                match_count += _count(hay_text, hay_text_compact, t)
            if in_file:
                matched_in.add("filename")
                match_count += _count(hay_file, _compact(hay_file), t)
            if in_ident:
                matched_in.add("identifiers")
                match_count += _count(hay_ident, _compact(hay_ident), t)
        if len(matched_terms) != len(tokens):
            continue
        score = float(sum(min(_count(hay_all, hay_all_compact, t), 5) for t in tokens))
        if phrase and phrase in _norm(f"{text} {filename} {ident_text}"):
            score += 10.0
        elif phrase_compact and phrase_compact in hay_all_compact:
            score += 6.0
        if "filename" in matched_in:
            score += 2.0
        if "identifiers" in matched_in:
            score += 1.0
        snippet = _snippet(text, tokens) if "text" in matched_in else None
        snippets = [snippet] if snippet else []
        ident = item.get("identifiers") or {}
        found.append(
            {
                "evidence_id": item.get("evidence_id"),
                "kind": item.get("kind"),
                "kind_label": KIND_LABEL.get(str(item.get("kind")), str(item.get("kind"))),
                "filename": filename or None,
                "status": item.get("status"),
                "status_label": STATUS_LABEL.get(str(item.get("status")), str(item.get("status"))),
                "pass_id": item.get("pass_id"),
                "case_id": item.get("case_id"),
                "business_name": ident.get("business_name"),
                "signed_on": ident.get("signed_on"),
                "amount": ident.get("amount"),
                "linked_pass": linked,
                "text_source": text_source,
                "text_source_label": {
                    "full_text": "원문 전체",
                    "excerpt": "저장된 요약(300자)",
                    "none": "원문 없음",
                }.get(text_source, text_source),
                "matched_terms": matched_terms,
                "matched_in": [
                    FIELD_LABEL[k] for k in ("text", "filename", "identifiers") if k in matched_in
                ],
                "match_count": match_count,
                "score": round(score, 1),
                "snippets": snippets,
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
            }
        )
    # 점수가 높은 증빙이 먼저, 같은 점수면 최신 증빙이 먼저
    found.sort(key=lambda r: str(r["evidence_id"]))
    found.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    found.sort(key=lambda r: -r["score"])
    total = len(found)
    return {
        "query": raw_query,
        "tokens": tokens,
        "count": min(total, limit),
        "total": total,
        "limit": limit,
        "items": found[:limit],
        "scope": {"pass_id": pass_id, "kind": kind, "status": status},
        "note": (
            "증빙에 저장된 마스킹 원문·파일 이름·핵심 정보에서 키워드를 찾아요. "
            "원본 파일은 저장하지 않아요."
        ),
    }


__all__ = ["FIELD_LABEL", "SearchError", "parse_tokens", "search_evidence"]
