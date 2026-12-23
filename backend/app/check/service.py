"""비회원 계약서 안심 점검(/api/check) 결정형 서비스.

- 입력: 계약서 텍스트·조항 목록·업로드 OCR 결과(원문은 저장하지 않는다)
- 분석: 기존 ``contract_ops.analyze_clauses``·``transfer_review.review``를 재사용하고
  위약금·양도 제한·자동갱신·휴회·만료 위험을 red/amber/green 신호등으로 계산한다.
  모든 판단에는 근거 조항(확인)과 조항 미발견(추정)을 구분해 남긴다.
- 무료 미리보기: 요약·주의 건수와 항목 1건만 공개, 나머지는 locked/blurred로 가린다.
- 유료 해제: 실제 PG 미연결. PAYMENT_TEST_MODE=true일 때만 모의 해제한다.
- 공유: 실명·연락처·결제번호를 자동 마스킹한 공개 리포트 토큰(계정 30일, 비회원은 임시 보관까지).
"""

from __future__ import annotations

import copy
import hashlib
import re
import secrets
import threading
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from app.approval.store import new_id
from app.check.store import GuestCheckCache
from app.p0b import ocr_guard
from app.passes import ocr
from app.v15 import contract_ops as cops
from app.v15 import transfer_review as tr
from app.v15.common import as_date, days_before, excerpt, now_kst, pct_values

from . import extensions as check_ext
from . import listing as check_listing

MAX_TEXT_CHARS = 50_000
MAX_CLAUSES = 200
SHARE_TTL_DAYS = 30
# 공유 리포트 렌더 캐시 — 철회·잠금해제 때 즉시 비운다(캐시된 링크도 404).
_SHARE_REPORT_CACHE: dict[str, dict[str, Any]] = {}
_SHARE_CACHE_LOCK = threading.RLock()


def invalidate_share_cache(token: str | None = None) -> None:
    """공유 리포트 캐시를 비운다. token이 None이면 전체."""
    with _SHARE_CACHE_LOCK:
        if token is None:
            _SHARE_REPORT_CACHE.clear()
        else:
            _SHARE_REPORT_CACHE.pop(token, None)


REPORT_PRICE_KRW = 2900
CHECK_DISCLAIMER = (
    "이 점검은 계약서 문구와 입력값을 규칙으로 분석한 사전 점검이에요. "
    "법률 자문·거래 보증이 아니며 실제 양도 가능 여부·수수료·명의 변경은 "
    "센터의 최신 약관과 확인에 따릅니다."
)

_NAME_LABELED = re.compile(
    r"(?P<label>(?:성명|이름|예금주|양도인|양수인|담당자|대표자|계약자|회원명|신청인)"
    r"\s*[:：]\s*)(?P<name>[가-힣]{2,4})(?=\s|\(|,|$)"
)
_NAME_SPACED = re.compile(
    r"(?P<label>(?:성명|이름|예금주|양도인|양수인|담당자|대표자)\s+)"
    r"(?P<name>[가-힣]{2,4})(?=\s|$|[\(,])"
)
_NAME_BEFORE_PHONE = re.compile(
    r"(?<![가-힣])([가-힣]{2,4})(?=\s*(?:01[016789]|0\d{1,2})[- .]?\d{3,4}[- .]?\d{4})"
)
_NAME_BEFORE_MASKED_PHONE = re.compile(
    r"(?<![가-힣])([가-힣]{2,4})(?=\s*\*{2,4}[- .]?\*{2,4}[- .]?\*{4})"
)
_PAYMENT_REF = re.compile(
    r"(?P<label>(?:결제|승인|거래|주문|영수증|카드)\s*번호\s*[:：]?\s*)"
    r"(?P<val>[A-Za-z0-9][A-Za-z0-9\-]{5,})"
)
_AUTO_RE = re.compile(r"자동\s*결제|자동\s*청구|자동\s*갱신|자동\s*연장|정기\s*결제|정기\s*청구")
_AUTO_NONE_RE = re.compile(
    r"자동\s*(?:결제|갱신|연장|청구)\s*(?:는|은)?\s*(?:없|하지\s*않|미운영)|정기\s*결제\s*없"
)
_PENALTY_RE = re.compile(
    r"위약금|위약|해지\s*수수료|중도\s*해지|환불\s*불가|환불할\s*수\s*없|환급하지\s*않"
)
_PENALTY_NONE_RE = re.compile(r"위약금\s*(?:은|는)?\s*(?:없|미부과|0)|해지\s*수수료\s*없")
_PENALTY_FULL_RE = re.compile(r"위약금[^.\n]{0,30}(?:전액|전부)|(?:전액|전부)[^.\n]{0,10}위약금")
_TRANSFER_RE = re.compile(r"양도|승계|명의\s*변경")
_PAUSE_RE = re.compile(r"휴회|일시\s*정지|이용\s*연기|연기")
_PAUSE_DENY_RE = re.compile(
    r"(?:휴회|연기)[^.\n]{0,12}(?:불가|할\s*수\s*없|하지\s*않|금지|안\s*됨)"
)
_PAUSE_COND_RE = re.compile(r"\d+\s*(?:회|일|개월|주)|조건|한해|한정|이내|이상")
_EXPIRY_RE = re.compile(r"만료|유효기간|소멸|기간\s*경과|남은\s*횟수")
_EXPIRY_FORFEIT_RE = re.compile(
    r"(?:만료|유효기간|기간이\s*지나|기간\s*경과)[^.]{0,40}"
    r"(?:소멸|환불[^.]{0,8}(?:불가|할\s*수\s*없|하지\s*않|안\s*됨)|"
    r"사용[^.]{0,8}(?:못|할\s*수\s*없)|보강[^.]{0,6}불가)"
)
_EXPIRY_KEEP_RE = re.compile(
    r"남은\s*횟수가?\s*(?:그대로|유지)|(?:만료|유효기간)[^.]{0,16}(?:연장|유지)"
)
_SEVERITY = {"red": 2, "amber": 1, "green": 0}
_ORDER = {"penalty": 0, "transfer": 1, "auto_renewal": 2, "pause": 3, "expiry": 4}


class CheckError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


# ---------------------------------------------------------------- 마스킹


def mask_core_text(text: str) -> tuple[str, list[dict[str, Any]]]:
    """주민번호·카드·휴대전화·이메일·계좌 + 결제/승인 번호를 가린다(저장 전 항상 적용)."""
    masked, masks = ocr_guard.mask_pii(text or "")
    masked = _PAYMENT_REF.sub(lambda m: f"{m.group('label')}***", masked)
    return masked, masks


def mask_names_and_refs(text: str) -> str:
    """실명 라벨·전화 바로 앞 이름·결제번호를 추가로 가린다(공개 공유에는 항상 적용)."""
    out = _NAME_BEFORE_PHONE.sub("***", text or "")
    out = _NAME_LABELED.sub(lambda m: f"{m.group('label')}***", out)
    out = _NAME_SPACED.sub(lambda m: f"{m.group('label')}***", out)
    out = _NAME_BEFORE_MASKED_PHONE.sub("***", out)
    return out


def mask_public_text(text: str) -> str:
    # 이름은 원본 전화번호 패턴을 먼저 보고, 핵심 마스킹 뒤에도 한 번 더 확인한다
    pre = mask_names_and_refs(text or "")
    core, _ = mask_core_text(pre)
    return mask_names_and_refs(core)


def mask_public_payload(value: Any) -> Any:
    """공유용 사본의 모든 문자열을 공개 마스킹한다. 키·불리언·숫자는 그대로 둔다."""
    if isinstance(value, str):
        return mask_public_text(value)
    if isinstance(value, list):
        return [mask_public_payload(v) for v in value]
    if isinstance(value, dict):
        return {k: mask_public_payload(v) for k, v in value.items()}
    return copy.deepcopy(value)


def _residual_pii(payload: Any) -> list[str]:
    found: list[str] = []
    if isinstance(payload, str):
        found.extend(ocr_guard.scan_pii(payload))
    elif isinstance(payload, list):
        for v in payload:
            found.extend(_residual_pii(v))
    elif isinstance(payload, dict):
        for v in payload.values():
            found.extend(_residual_pii(v))
    return found


# ---------------------------------------------------------------- 입력 정리


def _normalize_clauses(
    text: str | None, clauses: list[dict[str, Any]] | None
) -> list[dict[str, Any]]:
    if text is not None and clauses is not None:
        raise CheckError(422, "mixed_input", "text와 clauses 중 하나만 보내 주세요")
    if clauses is not None:
        if not isinstance(clauses, list) or not clauses:
            raise CheckError(422, "empty_text", "점검할 계약 조항이 비어 있어요")
        if len(clauses) > MAX_CLAUSES:
            raise CheckError(422, "too_many_clauses", "조항은 한 번에 200개까지 점검할 수 있어요")
        out: list[dict[str, Any]] = []
        for i, raw in enumerate(clauses, 1):
            if not isinstance(raw, dict):
                raise CheckError(422, "invalid_clause", "조항은 객체 형식이어야 해요")
            body = str(raw.get("text") or "").strip()
            if not body:
                continue
            out.append(
                {
                    "clause_id": str(raw.get("clause_id") or f"c{i}"),
                    "title": str(raw.get("title") or "").strip(),
                    "text": body,
                }
            )
        if not out:
            raise CheckError(422, "empty_text", "점검할 계약 조항이 비어 있어요")
        return out
    raw_text = str(text or "")
    if not raw_text.strip():
        raise CheckError(422, "empty_text", "점검할 계약서나 텍스트를 입력해 주세요")
    if len(raw_text) > MAX_TEXT_CHARS:
        raise CheckError(413, "text_too_large", f"텍스트는 {MAX_TEXT_CHARS:,}자 이하로 넣어 주세요")
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    return [{"clause_id": f"c{i}", "title": "", "text": line} for i, line in enumerate(lines, 1)]


def _masked_clauses(
    raw_clauses: list[dict[str, Any]], *, mask_pii: bool
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    out: list[dict[str, Any]] = []
    mask_count = 0
    for row in raw_clauses:
        body_raw = str(row.get("text") or "")
        title_raw = str(row.get("title") or "")
        if mask_pii:
            body_raw = mask_names_and_refs(body_raw)
            title_raw = mask_names_and_refs(title_raw)
        body, m1 = mask_core_text(body_raw)
        title, m2 = mask_core_text(title_raw)
        mask_count += len(m1) + len(m2)
        if mask_pii:
            body = mask_names_and_refs(body)
            title = mask_names_and_refs(title)
        out.append({"clause_id": row["clause_id"], "title": title, "text": body})
    privacy = {
        "mask_pii": bool(mask_pii),
        "raw_text_stored": False,
        "raw_text_exposed": False,
        "masked": True,
        "core_mask_events": mask_count,
        "note": "원문 전체는 저장·응답하지 않고, 조항 근거도 개인정보를 가린 발췌만 씁니다",
    }
    return out, privacy


def _hint_fields(
    masked_clauses: list[dict[str, Any]], fields: dict[str, Any] | None
) -> dict[str, Any]:
    if isinstance(fields, dict) and fields:
        return fields
    joined = "\n".join(c["text"] for c in masked_clauses)
    if not joined.strip():
        return {}
    try:
        draft, _warnings = ocr.extract_fields(joined)
        return draft
    except Exception:  # noqa: BLE001 — 힌트 추출 실패가 점검을 막지 않는다
        return {}


# ---------------------------------------------------------------- 결정형 점검


def _evidence_for(clauses: list[dict[str, Any]], matched_ids: set[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for c in clauses:
        if c["clause_id"] not in matched_ids or c["clause_id"] in seen:
            continue
        seen.add(c["clause_id"])
        out.append(
            {
                "clause_id": c["clause_id"],
                "title": c.get("title") or "",
                "quote": excerpt(c.get("text") or "", 240),
            }
        )
    return out


def _flags_for(analyzed_by_id: dict[str, dict[str, Any]], ids: set[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for cid in ids:
        out.extend((analyzed_by_id.get(cid) or {}).get("flags") or [])
    return out


def _match_clauses(clauses: list[dict[str, Any]], pattern: re.Pattern[str]) -> list[dict[str, Any]]:
    return [c for c in clauses if pattern.search(f"{c.get('title') or ''} {c.get('text') or ''}")]


def _item(
    item_id: str,
    label: str,
    level: str,
    *,
    verification: str,
    headline: str,
    summary: str,
    evidence: list[dict[str, Any]] | None = None,
    details: dict[str, Any] | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """확인된 판정과 HOLD(조항 미발견·추정)를 상태로 분리한다.

    - 확인(confirmed) → status: risk | caution | ok
    - 추정(estimated) → status: hold + 구체적 사유(hold_reason·hold_reasons) + 전이 정보
      (근거를 확인하면 risk/caution/ok로 전이할 수 있다는 것만 말하고, 자동으로 바꾸지 않는다)
    """
    is_hold = verification == "estimated"
    if is_hold:
        hold_reason = {
            "code": "clause_not_found",
            "label": "계약서 문구에서 근거 조항을 찾지 못했어요",
            "detail": (
                "추정으로 표시했고 단정하지 않아요. 계약서 원문이나 센터 확인으로 "
                "근거가 확인되면 판정을 바꿀 수 있어요"
            ),
            "requires": ["contract_clause_or_center_confirmation"],
            "on_confirmed_to": ["risk", "caution", "ok"],
        }
        hold_reasons = [hold_reason]
        status = status or "hold"
        transition = {
            "state": "hold",
            "trigger": "clause_confirmed",
            "to": ["risk", "caution", "ok"],
            "automatic": False,
        }
    else:
        hold_reason = None
        hold_reasons = []
        status = status or ("risk" if level == "red" else "caution" if level == "amber" else "ok")
        transition = None
    return {
        "id": item_id,
        "label": label,
        "level": level,
        "status": status,
        "verification": verification,
        "hold": is_hold,
        "hold_reason": hold_reason,
        "hold_reasons": hold_reasons,
        "status_transition": transition,
        "headline": headline,
        "summary": summary,
        "evidence": evidence or [],
        "details": details or {},
        "basis_note": (
            "계약서 문구에서 확인"
            if verification == "confirmed"
            else "문구가 없어 추정 — 센터·원문 확인 필요"
        ),
    }


def transition_hold(
    item: dict[str, Any],
    *,
    to_status: str,
    level: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """HOLD 항목을 근거 확인 후 판정으로 전이한다(hold → risk/caution/ok).

    HOLD가 아닌 항목은 전이할 수 없고(409 invalid_transition), 해제된 항목을 다시 바꾸지도 못한다.
    원본은 건드리지 않고 사본을 돌려준다.
    """
    if item.get("status") != "hold" or not item.get("hold"):
        raise CheckError(
            409,
            "invalid_transition",
            "HOLD 상태인 항목만 근거 확인 후 판정으로 바꿀 수 있어요",
        )
    if to_status not in ("risk", "caution", "ok"):
        raise CheckError(
            422,
            "invalid_transition_target",
            "전이 대상은 risk·caution·ok 중 하나여야 해요",
        )
    resolved_level = level or {"risk": "red", "caution": "amber", "ok": "green"}[to_status]
    if resolved_level not in ("red", "amber", "green"):
        raise CheckError(422, "invalid_level", "level은 red·amber·green 중 하나여야 해요")
    out = copy.deepcopy(item)
    out["hold"] = False
    out["status"] = to_status
    out["level"] = resolved_level
    out["verification"] = "confirmed"
    out["hold_reason"] = None
    out["hold_reasons"] = []
    out["status_transition"] = {
        "from": "hold",
        "to": to_status,
        "trigger": "clause_confirmed",
        "reason": reason or "clause_confirmed",
    }
    out["basis_note"] = "계약서 문구에서 확인"
    return out


def _price_hint(hints: dict[str, Any]) -> int | None:
    contract = hints.get("contract") if isinstance(hints.get("contract"), dict) else {}
    value = contract.get("price")
    if type(value) is int and value >= 0:
        return value
    return None


def _expires_hint(hints: dict[str, Any]) -> date | None:
    contract = hints.get("contract") if isinstance(hints.get("contract"), dict) else {}
    return as_date(contract.get("expires_on"))


def _penalty_item(
    clauses: list[dict[str, Any]],
    analyzed_by_id: dict[str, dict[str, Any]],
    price: int | None,
) -> dict[str, Any]:
    matched = _match_clauses(clauses, _PENALTY_RE)
    ids = {c["clause_id"] for c in matched}
    flags = _flags_for(analyzed_by_id, ids)
    risky = [
        f
        for f in flags
        if f.get("kind")
        in ("penalty_above_reference", "penalty_full", "refund_not_allowed", "extra_fee")
    ]
    pcts: list[float] = []
    for c in matched:
        pcts.extend(pct_values(c.get("text") or ""))
    pcts = sorted(set(pcts))
    details: dict[str, Any] = {
        "percentages": pcts,
        "cap_reference_pct": 10.0,
        "flags": flags,
    }
    if price is not None and pcts:
        details["estimated_penalty_krw_at_max_pct"] = int(round(price * max(pcts) / 100))
    if risky:
        kind = risky[0].get("kind")
        if kind == "refund_not_allowed":
            head = "환불·해지에 불리한 문구가 있어요"
        elif kind == "penalty_full":
            head = "위약금이 계약대금 전액으로 적혀 있어요"
        elif pcts:
            head = f"위약금이 {max(pcts):g}%로 적혀 있어요 (참고 기준 10% 초과)"
        else:
            head = "위약금·해지 조건을 더 확인해야 해요"
        return _item(
            "penalty",
            "위약금·해지",
            "red",
            verification="confirmed",
            headline=head,
            summary=str(risky[0].get("detail") or head),
            evidence=_evidence_for(clauses, ids),
            details=details,
        )
    if matched:
        if any(_PENALTY_NONE_RE.search(c.get("text") or "") for c in matched):
            return _item(
                "penalty",
                "위약금·해지",
                "green",
                verification="confirmed",
                headline="위약금이 없다고 적혀 있어요",
                summary="계약서에 위약금·해지 수수료가 없다는 문구가 있어요.",
                evidence=_evidence_for(clauses, ids),
                details=details,
            )
        return _item(
            "penalty",
            "위약금·해지",
            "amber",
            verification="confirmed",
            headline="위약금·해지 조건이 적혀 있어요",
            summary="금액·적용 기준과 실제 부과 여부를 센터에 확인해 주세요.",
            evidence=_evidence_for(clauses, ids),
            details=details,
        )
    return _item(
        "penalty",
        "위약금·해지",
        "amber",
        verification="estimated",
        headline="위약금 조항을 찾지 못했어요",
        summary="조항이 없다고 위약금이 없는 것은 아니에요. 별도 청구 조건을 확인해 주세요.",
        details=details,
    )


def _transfer_item(
    clauses: list[dict[str, Any]],
    analyzed_by_id: dict[str, dict[str, Any]],
    transfer_out: dict[str, Any] | None,
) -> dict[str, Any]:
    matched = _match_clauses(clauses, _TRANSFER_RE)
    ids = {c["clause_id"] for c in matched}
    flags = _flags_for(analyzed_by_id, ids)
    transferability = (transfer_out or {}).get("transferability") or {}
    permission = transferability.get("permission")
    requires_consent = bool(transferability.get("requires_business_consent"))
    fee = (transfer_out or {}).get("transfer_fee") or {"found": False}
    status = transferability.get("status")
    label = transferability.get("label")
    basis = transferability.get("basis") or []
    if basis:
        ids |= {
            str(row.get("clause_id"))
            for row in basis
            if isinstance(row, dict) and row.get("clause_id")
        }
    evidence = _evidence_for(clauses, ids)
    details = {
        "permission": permission,
        "status": status,
        "label": label,
        "requires_business_consent": requires_consent,
        "transfer_fee": fee,
        "warnings": (transfer_out or {}).get("warnings") or [],
    }
    if permission is False or any(f.get("kind") == "transfer_not_allowed" for f in flags):
        return _item(
            "transfer",
            "양도 제한",
            "red",
            verification="confirmed",
            headline="계약서에 양도를 제한하는 문구가 있어요",
            summary="먼저 센터에 예외·동의 가능 여부를 서면으로 확인해 주세요.",
            evidence=evidence,
            details=details,
        )
    if permission is True and not requires_consent:
        return _item(
            "transfer",
            "양도 제한",
            "green",
            verification="confirmed",
            headline="계약서상 양도 가능 문구가 있어요",
            summary="실제 명의 변경은 센터 확인과 절차가 필요해요.",
            evidence=evidence,
            details=details,
        )
    if permission is True or matched or basis:
        fee_note = " 양도 수수료도 확인해 주세요." if fee.get("found") else ""
        return _item(
            "transfer",
            "양도 제한",
            "amber",
            verification="confirmed",
            headline="양도 조건을 확인해야 해요",
            summary=f"사업자 동의·수수료·명의 변경 조건을 센터에 확인해 주세요.{fee_note}",
            evidence=evidence,
            details=details,
        )
    return _item(
        "transfer",
        "양도 제한",
        "amber",
        verification="estimated",
        headline="양도 관련 조항을 찾지 못했어요",
        summary="조항이 없어도 센터 동의가 필요할 수 있어요. 양도 가능 여부를 확인해 주세요.",
        details=details,
    )


def _auto_renewal_item(
    clauses: list[dict[str, Any]], analyzed_by_id: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    matched = _match_clauses(clauses, _AUTO_RE)
    ids = {c["clause_id"] for c in matched}
    flags = _flags_for(analyzed_by_id, ids)
    details = {
        "has_auto_renewal": bool(matched),
        "notice_days_before": sorted(
            {d for c in matched if (d := days_before(c.get("text") or "")) is not None}
        ),
        "flags": flags,
    }
    if any(f.get("kind") == "auto_payment_cancel_fee" for f in flags):
        return _item(
            "auto_renewal",
            "자동갱신",
            "red",
            verification="confirmed",
            headline="자동결제 해지가 제한되거나 수수료가 붙어요",
            summary="해지 방법과 비용을 확인하고 필요하면 미리 해지해 주세요.",
            evidence=_evidence_for(clauses, ids),
            details=details,
        )
    if matched:
        if any(_AUTO_NONE_RE.search(c.get("text") or "") for c in matched):
            return _item(
                "auto_renewal",
                "자동갱신",
                "green",
                verification="confirmed",
                headline="자동갱신·자동결제가 없다고 적혀 있어요",
                summary="계약서에 자동결제·자동갱신이 없다는 문구가 있어요.",
                evidence=_evidence_for(clauses, ids),
                details=details,
            )
        return _item(
            "auto_renewal",
            "자동갱신",
            "amber",
            verification="confirmed",
            headline="자동갱신·자동결제 조항이 있어요",
            summary="해지 마감일과 고지 기간, 실제 결제 방식을 확인해 주세요.",
            evidence=_evidence_for(clauses, ids),
            details=details,
        )
    return _item(
        "auto_renewal",
        "자동갱신",
        "green",
        verification="estimated",
        headline="자동갱신 조항을 찾지 못했어요",
        summary="조항이 없어도 실제 결제 방식이 자동인지 확인해 주세요.",
        details=details,
    )


def _pause_item(
    clauses: list[dict[str, Any]], analyzed_by_id: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    matched = _match_clauses(clauses, _PAUSE_RE)
    ids = {c["clause_id"] for c in matched}
    flags = _flags_for(analyzed_by_id, ids)
    details = {"has_pause_clause": bool(matched), "flags": flags}
    if any(f.get("kind") == "no_pause" for f in flags) or any(
        _PAUSE_DENY_RE.search(c.get("text") or "") for c in matched
    ):
        return _item(
            "pause",
            "휴회",
            "red",
            verification="confirmed",
            headline="휴회·연기가 제한돼 있어요",
            summary="일시 정지가 필요하면 먼저 센터에 가능 여부를 확인해 주세요.",
            evidence=_evidence_for(clauses, ids),
            details=details,
        )
    if matched:
        conditional = any(_PAUSE_COND_RE.search(c.get("text") or "") for c in matched)
        return _item(
            "pause",
            "휴회",
            "amber" if conditional else "green",
            verification="confirmed",
            headline="휴회는 조건이 있어요" if conditional else "휴회·연기 조항이 있어요",
            summary=(
                "휴회 기간·횟수·신청 기한을 확인해 주세요."
                if conditional
                else "실제 신청 방법과 가능 기간은 센터에 확인해 주세요."
            ),
            evidence=_evidence_for(clauses, ids),
            details=details,
        )
    return _item(
        "pause",
        "휴회",
        "amber",
        verification="estimated",
        headline="휴회 조항을 찾지 못했어요",
        summary="일시 정지가 가능한지 센터에 확인해 주세요.",
        details=details,
    )


def _expiry_item(
    clauses: list[dict[str, Any]],
    analyzed_by_id: dict[str, dict[str, Any]],
    *,
    expires_on: date | None,
    as_of: date,
) -> dict[str, Any]:
    matched = _match_clauses(clauses, _EXPIRY_RE)
    ids = {c["clause_id"] for c in matched}
    flags = _flags_for(analyzed_by_id, ids)
    days_left = (expires_on - as_of).days if expires_on else None
    details = {
        "expires_on": expires_on.isoformat() if expires_on else None,
        "days_left": days_left,
        "forfeiture_risk": bool(
            any(f.get("kind") == "expiry_forfeit" for f in flags)
            or any(_EXPIRY_FORFEIT_RE.search(c.get("text") or "") for c in matched)
        ),
        "flags": flags,
    }
    if details["forfeiture_risk"]:
        return _item(
            "expiry",
            "휴회·만료",
            "red",
            verification="confirmed",
            headline="만료되면 남은 횟수가 소멸할 수 있어요",
            summary="만료 전에 남은 횟수를 다 쓰거나 연장·환불 조건을 확인해 주세요.",
            evidence=_evidence_for(clauses, ids),
            details=details,
        )
    if matched and any(_EXPIRY_KEEP_RE.search(c.get("text") or "") for c in matched):
        return _item(
            "expiry",
            "휴회·만료",
            "green",
            verification="confirmed",
            headline="만료 뒤에도 남은 횟수가 유지된다고 적혀 있어요",
            summary="다만 적용 조건과 예외가 없는지 한 번 더 확인해 주세요.",
            evidence=_evidence_for(clauses, ids),
            details=details,
        )
    if matched:
        return _item(
            "expiry",
            "휴회·만료",
            "amber",
            verification="confirmed",
            headline="유효기간·만료 조건이 있어요",
            summary="남은 횟수를 못 쓸 때의 처리(연장·환불·소멸)를 확인해 주세요.",
            evidence=_evidence_for(clauses, ids),
            details=details,
        )
    if days_left is not None:
        if days_left < 0:
            level, head = "red", "유효기간이 이미 지났어요"
            summary = "남은 횟수를 쓸 수 있는지 센터에 바로 확인해 주세요."
        elif days_left <= 30:
            level, head = "amber", f"만료가 {days_left}일 남았어요"
            summary = "남은 횟수를 만료 전에 다 쓸 수 있는지 확인해 주세요."
        else:
            level, head = "green", f"만료까지 {days_left}일 남았어요"
            summary = "만료 전에 다 쓸 수 있는지 이용 속도를 확인해 보세요."
        return _item(
            "expiry",
            "휴회·만료",
            level,
            verification="confirmed",
            headline=head,
            summary=summary,
            details=details,
        )
    return _item(
        "expiry",
        "휴회·만료",
        "amber",
        verification="estimated",
        headline="만료일·유효기간을 찾지 못했어요",
        summary="유효기간이 있는 이용권인지 계약서나 센터에서 확인해 주세요.",
        details=details,
    )


def build_check_items(
    clauses: list[dict[str, Any]],
    *,
    hints: dict[str, Any],
    as_of: date,
    transfer_out: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    analyzed = cops.analyze_clauses(clauses)
    analyzed_by_id = {str(a.get("clause_id")): a for a in analyzed}
    price = _price_hint(hints)
    expires_on = _expires_hint(hints)
    items = [
        _penalty_item(clauses, analyzed_by_id, price),
        _transfer_item(clauses, analyzed_by_id, transfer_out),
        _auto_renewal_item(clauses, analyzed_by_id),
        _pause_item(clauses, analyzed_by_id),
        _expiry_item(clauses, analyzed_by_id, expires_on=expires_on, as_of=as_of),
    ]
    items.sort(key=lambda it: (-_SEVERITY[it["level"]], _ORDER[it["id"]]))
    return items


def _summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"red": 0, "amber": 0, "green": 0}
    for it in items:
        counts[it["level"]] += 1
    overall = "red" if counts["red"] else "amber" if counts["amber"] else "green"
    caution = counts["red"] + counts["amber"]
    if overall == "red":
        headline = f"계약서에서 위험 조항 {counts['red']}건을 찾았어요"
    elif overall == "amber":
        headline = f"확인이 필요한 조항 {counts['amber']}건이 있어요"
    else:
        headline = "뚜렷한 위험 조항은 적지만 계약서 기반 사전 점검이에요"
    return {
        "overall": overall,
        "headline": headline,
        "caution_count": caution,
        "red_count": counts["red"],
        "amber_count": counts["amber"],
        "green_count": counts["green"],
        "confirmed_count": sum(1 for it in items if it["verification"] == "confirmed"),
        "estimated_count": sum(1 for it in items if it["verification"] == "estimated"),
        "hold_count": sum(1 for it in items if it.get("status") == "hold"),
        "hold": any(it.get("status") == "hold" for it in items),
    }


def analyze_contract(
    *,
    text: str | None = None,
    clauses: list[dict[str, Any]] | None = None,
    mask_pii: bool = True,
    as_of: date | None = None,
    source: str = "text",
    fields: dict[str, Any] | None = None,
    ocr_meta: dict[str, Any] | None = None,
    listing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """결정형 점검 1건을 만들고 저장 가능한 레코드를 돌려준다(원문은 레코드에 없다).

    ``listing``은 화면이 채워 보낸 매물 칸(업체·금액·남은 기간·횟수)이다. 글·사진·파일에서
    뽑은 값과 합치고, 빠진 칸은 ``record['listing']['asks']``로 물어본다.
    """
    raw_clauses = _normalize_clauses(text, clauses)
    masked_clauses, privacy = _masked_clauses(raw_clauses, mask_pii=mask_pii)
    hints = _hint_fields(masked_clauses, fields)
    joined_masked = "\n".join(str(c.get("text") or "") for c in masked_clauses)
    listing_info = check_listing.build_listing(
        joined_masked,
        fields=fields if isinstance(fields, dict) else None,
        overrides=listing if isinstance(listing, dict) else None,
        clean=mask_public_text,
    )
    as_of_d = as_date(as_of) or now_kst().date()
    transfer_out: dict[str, Any] | None = None
    try:
        # 저장하지 않는 읽기 전용 양도 검토(기존 transfer_review 재사용).
        # store는 save=False라 불필요
        transfer_out = tr.review(
            None,  # type: ignore[arg-type]
            payload={"clauses": masked_clauses},
            role="buyer",
            listing_only=False,
            as_of=as_of_d,
            save=False,
        )
    except Exception:  # noqa: BLE001 — 양도 검토 실패가 전체 점검을 막지 않는다
        transfer_out = None
    items = build_check_items(masked_clauses, hints=hints, as_of=as_of_d, transfer_out=transfer_out)
    now = now_kst()
    input_digest = hashlib.sha256(
        "\n".join(str(c.get("text") or "") for c in raw_clauses).encode("utf-8")
    ).hexdigest()
    record = {
        "check_id": f"chk-{secrets.token_urlsafe(12)}",
        "created_at": now.isoformat(),
        "as_of": as_of_d.isoformat(),
        "source": source,
        "input_sha256": input_digest,
        "clause_count": len(masked_clauses),
        "privacy": privacy,
        "ocr": ocr_meta or {},
        "listing": listing_info,
        "summary": _summary(items),
        "items": items,
        "paid": False,
        "unlocked_at": None,
        "payment": None,
        "claimed_by": None,
        "claimed_at": None,
        "disclaimer": CHECK_DISCLAIMER,
    }
    # 마스킹 검증 실패 → fail-closed: 저장·응답(발급)을 하지 않는다
    residual = _residual_pii(record)
    if residual:
        raise CheckError(
            422,
            "masking_failed",
            "개인정보 마스킹을 확인하지 못해 점검 결과를 저장·응답하지 않았어요",
        )
    return record


# ---------------------------------------------------------------- 응답·해제·공유


def _locked_copy(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "label": item["label"],
        "level": item["level"],
        "status": item["status"],
        "verification": item["verification"],
        "hold": bool(item.get("hold")),
        "hold_reason": copy.deepcopy(item.get("hold_reason")),
        "hold_reasons": copy.deepcopy(item.get("hold_reasons") or []),
        "status_transition": copy.deepcopy(item.get("status_transition")),
        "locked": True,
        "blurred": True,
        "headline": check_ext.LOCKED_NOTE,
        "summary": None,
        "evidence": [],
        "details": None,
        "basis_note": None,
    }


def public_view(
    record: dict[str, Any],
    *,
    reveal_all: bool | None = None,
    paid_active: bool | None = None,
    access: dict[str, Any] | None = None,
    payment_readiness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """무료 미리보기 또는 잠금해제 전체 보기. 잠긴 항목은 근거·상세를 싣지 않는다.

    paid_active=False면 결제 권한이 취소·환불된 것으로 보고 미리보기로 돌린다.
    이때도 무료 안전 정보(요약·공개 항목 1건·면책 문구)는 그대로 유지된다.
    ``payment_readiness``는 실제 PG 설정 상태(``payment_connected``·``billing_provider``·
    ``payment_test_mode``)다. 주지 않으면 결제 미연결로 본다(fail-closed).
    """
    recorded_paid = bool(record.get("paid"))
    paid = recorded_paid if paid_active is None else bool(paid_active and recorded_paid)
    reveal = paid if reveal_all is None else bool(reveal_all and paid)
    readiness = payment_readiness or {}
    payment_connected = readiness.get("payment_connected") is True
    billing_provider = str(readiness.get("billing_provider") or "none")
    payment_test_mode = readiness.get("payment_test_mode") is True
    items = [copy.deepcopy(it) for it in record.get("items") or []]
    if reveal:
        view_items = [{**it, "locked": False, "blurred": False} for it in items]
        locked_count = 0
    else:
        view_items = []
        for i, it in enumerate(items):
            if i == 0:
                view_items.append({**it, "locked": False, "blurred": False})
            else:
                view_items.append(_locked_copy(it))
        locked_count = max(len(items) - 1, 0)
    access_info = access or {
        "paid": paid,
        "revoked": False,
        "free_safety_info": True,
    }
    return {
        "check_id": record["check_id"],
        "created_at": record.get("created_at"),
        "as_of": record.get("as_of"),
        "source": record.get("source"),
        "paid": paid,
        "preview": not reveal,
        "locked_count": locked_count,
        "summary": copy.deepcopy(record.get("summary") or {}),
        "items": view_items,
        "privacy": copy.deepcopy(record.get("privacy") or {}),
        "ocr": copy.deepcopy(record.get("ocr") or {}),
        "listing": copy.deepcopy(record.get("listing") or {}),
        "disclaimer": record.get("disclaimer") or CHECK_DISCLAIMER,
        "storage": record.get("storage"),
        "expires_at": record.get("expires_at"),
        "ttl_s": record.get("ttl_s"),
        "payment_id": record.get("payment_id"),
        "payment": copy.deepcopy(record.get("payment")),
        "access": access_info,
        "unlock": {
            "price_krw": REPORT_PRICE_KRW,
            "available": not paid,
            "endpoint": f"/api/check/{record['check_id']}/unlock",
            "payment_connected": payment_connected,
            "billing_provider": billing_provider,
            "payment_test_mode": payment_test_mode,
            "note": (
                "잠금 해제됨"
                if paid
                else (
                    "실제 결제(PG)가 연결되어 있어요. 결제를 마치면 잠긴 항목이 열려요."
                    if payment_connected
                    else (
                        "실제 결제는 아직 연결되지 않았어요. "
                        "PAYMENT_TEST_MODE=true에서만 모의 해제로 시험할 수 있어요"
                    )
                )
            ),
        },
        "questions": check_ext.report_questions(record, paid=reveal),
    }


def unlock_check(record: dict[str, Any], *, payment_test_mode: bool) -> dict[str, Any]:
    """실제 PG 미연결 → 기본은 501. 테스트 모드에서만 paid=true."""
    if not payment_test_mode:
        raise CheckError(
            501,
            "payment_not_configured",
            "실제 결제가 아직 연결되지 않았어요. 지금은 잠금 해제를 처리하지 않습니다.",
        )
    if record.get("paid"):
        return record
    record["paid"] = True
    record["unlocked_at"] = now_kst().isoformat()
    record["payment"] = {
        "provider": "test",
        "mode": "mock",
        "amount_krw": REPORT_PRICE_KRW,
        "paid_at": record["unlocked_at"],
    }
    return record


def claim_check(record: dict[str, Any], user_id: str) -> dict[str, Any]:
    cur = record.get("claimed_by")
    if cur and cur != user_id:
        raise CheckError(409, "already_claimed", "이미 다른 계정에 연결된 점검이에요")
    if cur == user_id:
        return record
    record["claimed_by"] = user_id
    record["claimed_at"] = now_kst().isoformat()
    return record


def _share_free_item(item: dict[str, Any]) -> dict[str, Any]:
    """미결제 공유 리포트의 무료 1항목: 요약(headline·summary)만 열고 근거·상세는 숨긴다."""
    return {
        "id": item.get("id"),
        "label": item.get("label"),
        "level": item.get("level"),
        "status": item.get("status"),
        "verification": item.get("verification"),
        "hold": bool(item.get("hold")),
        "hold_reason": copy.deepcopy(item.get("hold_reason")),
        "hold_reasons": copy.deepcopy(item.get("hold_reasons") or []),
        "status_transition": copy.deepcopy(item.get("status_transition")),
        "locked": False,
        "blurred": False,
        "headline": item.get("headline"),
        "summary": item.get("summary"),
        "evidence": [],
        "details": {},
        "basis_note": item.get("basis_note"),
    }


def _share_locked_item(item: dict[str, Any]) -> dict[str, Any]:
    """잠긴 항목은 summary·details·evidence를 절대 싣지 않는다(fail-closed)."""
    return {
        "id": item.get("id"),
        "label": item.get("label"),
        "level": item.get("level"),
        "status": item.get("status"),
        "verification": item.get("verification"),
        "hold": bool(item.get("hold")),
        "hold_reason": copy.deepcopy(item.get("hold_reason")),
        "hold_reasons": copy.deepcopy(item.get("hold_reasons") or []),
        "status_transition": copy.deepcopy(item.get("status_transition")),
        "locked": True,
        "blurred": True,
        "headline": "잠금 해제 후 확인할 수 있어요",
        "summary": None,
        "evidence": [],
        "details": None,
        "basis_note": None,
    }


def _apply_share_lock(items: list[dict[str, Any]], *, paid: bool) -> list[dict[str, Any]]:
    """미결제 공유 리포트는 무료 요약 1항목만 열고 나머지는 잠근다. 유료면 전체 공개."""
    out: list[dict[str, Any]] = []
    for i, it in enumerate(items):
        if paid:
            out.append({**it, "locked": False, "blurred": False})
        elif i == 0:
            out.append(_share_free_item(it))
        else:
            out.append(_share_locked_item(it))
    return out


def build_share_report(record: dict[str, Any]) -> dict[str, Any]:
    """공개 /r/[token]용 마스킹된 점검서 스냅샷. 모든 문자열에 공개 마스킹을 다시 건다.

    - fail-closed(PII): 마스킹 뒤에도 개인정보 패턴이 남으면 발췌를 버리지 않고 422로 막는다
      (공유 링크·토큰을 발급하지 않는다).
    - fail-closed(유료 잠금): 미결제 기록은 무료 요약 1항목만 열고 나머지 항목의
      summary·details·evidence를 싣지 않는다(유료 잠금 우회 차단).
    """
    paid = bool(record.get("paid"))
    source = {
        "check_id": record["check_id"],
        "created_at": record.get("created_at"),
        "as_of": record.get("as_of"),
        "summary": record.get("summary") or {},
        "items": record.get("items") or [],
        "disclaimer": record.get("disclaimer") or CHECK_DISCLAIMER,
    }
    masked = mask_public_payload(source)
    residual = _residual_pii(masked)
    items = _apply_share_lock(masked.get("items") or [], paid=paid)
    if residual:
        raise CheckError(
            422,
            "masking_failed",
            "개인정보 마스킹을 확인하지 못해 공유 링크를 발급하지 않았어요",
        )
    masked["privacy"] = {"masked": True, "residual_pii_removed": False, "fail_closed": True}
    masked["items"] = items
    masked["paid"] = paid
    masked["locked_count"] = sum(1 for it in items if it.get("locked"))
    masked["public"] = True
    masked["title"] = "떼돈 안심 체크 확인서"
    return masked


def share_grant(record: dict[str, Any]) -> dict[str, Any] | None:
    """공유 링크가 유료 전체를 열 근거(서버 내부용, 응답에 싣지 않는다).

    결제로 연 점검은 ``payment_id``를 남겨 읽을 때마다 환불 여부를 다시 확인한다.
    ``payment_id``가 없으면 테스트 모드 모의 해제다. 미결제면 None.
    """
    if not record.get("paid"):
        return None
    return {
        "payment_id": record.get("payment_id"),
        "require_real": (record.get("payment") or {}).get("mode") == "real",
    }


def _share_expiry(record: dict[str, Any], moment: datetime) -> tuple[datetime, int]:
    """(링크가 닫히는 시각, 일 단위 기한). 비회원 링크는 점검이 지워질 때 함께 사라진다."""
    if record.get("storage") == "ephemeral_guest_ttl" and record.get("expires_at"):
        kept_until = datetime.fromisoformat(str(record["expires_at"]))
        return kept_until + timedelta(seconds=GuestCheckCache.GRACE_S), 0
    return moment + timedelta(days=SHARE_TTL_DAYS), SHARE_TTL_DAYS


def keep_claimed_shares(
    registry, check_id: str, *, now: datetime | None = None, owner: dict[str, Any] | None = None
) -> int:
    """점검을 계정에 저장하면 그 점검의 공유 링크도 만든 날부터 30일로 늘린다."""
    moment = now or now_kst()
    kept = 0
    for share in registry.list_shares():
        if str(share.get("check_id") or "") != check_id or share.get("revoked_at"):
            continue
        if moment >= datetime.fromisoformat(share["expires_at"]):
            continue
        created = datetime.fromisoformat(share["created_at"])
        share["expires_at"] = (created + timedelta(days=SHARE_TTL_DAYS)).isoformat()
        share["ttl_days"] = SHARE_TTL_DAYS
        for key in ("user_id", "session_id"):
            if (owner or {}).get(key):
                share[f"owner_{key}"] = str(owner[key])
        registry.save_share(share)
        kept += 1
    return kept


def create_share(
    record: dict[str, Any],
    registry,
    *,
    now: datetime | None = None,
    owner: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """공유 리포트를 만든다. `owner`(user_id·session_id)는 삭제 때 링크를 찾는 표시로만 쓴다."""
    moment = now or now_kst()
    token = secrets.token_urlsafe(18)
    expires, ttl_days = _share_expiry(record, moment)
    share = {
        "token": token,
        "check_id": record["check_id"],
        "created_at": moment.isoformat(),
        "expires_at": expires.isoformat(),
        "ttl_days": ttl_days,
        "views": 0,
        "revoked_at": None,
        "report": build_share_report(record),
        "grant": share_grant(record),
    }
    if owner:
        if owner.get("user_id"):
            share["owner_user_id"] = str(owner["user_id"])
        if owner.get("session_id"):
            share["owner_session_id"] = str(owner["session_id"])
    registry.save_share(share)
    return {
        "token": token,
        "path": f"/r/{token}",
        "url": f"/r/{token}",
        "created_at": share["created_at"],
        "expires_at": share["expires_at"],
        "ttl_days": ttl_days,
        "views": 0,
    }


def get_share_view(
    registry,
    token: str,
    *,
    now: datetime | None = None,
    guest_cache: Any = None,
    payment_active: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """공유 리포트를 읽는다. 유료 전체는 지금도 결제가 유효할 때만 연다.

    ``payment_active(grant)``는 결제 1건의 현재 권한을 판정한다. 주지 않았거나 근거(grant)가
    없는 예전 링크는 확인할 수 없으므로 무료 요약만 보여 준다(fail-closed).
    """
    share = registry.get_share(token)
    if share is None or share.get("revoked_at"):
        # 철회된 링크는 존재 여부를 알리지 않고 404 — 캐시(views 응답)도 무효
        raise CheckError(404, "share_not_found", "공유 점검서를 찾을 수 없어요")
    moment = now or now_kst()
    expires = as_date(share.get("expires_at"))
    expires_at: datetime | None = None
    try:
        expires_at = datetime.fromisoformat(str(share.get("expires_at")))
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=moment.tzinfo)
    except ValueError:
        expires_at = None
    expired = (expires_at is not None and moment >= expires_at) or (
        expires is not None and moment.date() > expires
    )
    if expired:
        raise CheckError(410, "share_expired", "공유 링크가 만료됐어요")
    # 응답 캐시에 남아 있던 view도 철회·만료 확인을 통과한 뒤에만 쓰게 한다
    updated = registry.increment_share_views(token)
    if updated is None:
        raise CheckError(404, "share_not_found", "공유 점검서를 찾을 수 없어요")
    if updated.get("revoked_at"):
        invalidate_share_cache(token)
        raise CheckError(404, "share_not_found", "공유 점검서를 찾을 수 없어요")
    report = updated.get("report") or {}
    # 읽을 때도 fail-closed: 점검 기록이 있으면 현재 paid 상태로 다시 만들고,
    # 기록이 없으면 저장된 값(없으면 미결제)으로만 보여 준다
    check_id = str(updated.get("check_id") or "")
    record = registry.get_check(check_id)
    if record is None and guest_cache is not None:
        peek = getattr(guest_cache, "peek", None)
        if callable(peek):
            record = peek(check_id)
    grant = share_grant(record) if record is not None else updated.get("grant")
    if record is not None:
        report = build_share_report(record)
        with _SHARE_CACHE_LOCK:
            _SHARE_REPORT_CACHE[token] = copy.deepcopy(report)
    else:
        with _SHARE_CACHE_LOCK:
            cached = _SHARE_REPORT_CACHE.get(token)
        if cached is not None:
            report = cached
    paid = bool(report.get("paid")) and grant is not None
    if paid and grant.get("payment_id"):
        paid = payment_active is not None and payment_active(grant)
    out = copy.deepcopy(report)
    items = _apply_share_lock(out.get("items") or [], paid=paid)
    out.update(
        {
            "token": token,
            "views": int(updated.get("views") or 0),
            "created_at": updated.get("created_at"),
            "expires_at": updated.get("expires_at"),
            "public": True,
            "paid": paid,
            "items": items,
            "locked_count": sum(1 for it in items if it.get("locked")),
        }
    )
    return out


def purge_owned_shares(
    registry,
    *,
    user_ids=(),
    session_ids=(),
    check_ids=(),
) -> dict[str, Any]:
    """계정·세션·비회원 점검이 지워질 때 그 점검의 공유 링크를 즉시 파기한다 (S-16)."""
    tokens = registry.delete_owned_shares(
        user_ids=user_ids, session_ids=session_ids, check_ids=check_ids
    )
    for token in tokens:
        invalidate_share_cache(token)
    return {"links_deleted": len(tokens)}


def new_check_id() -> str:
    return new_id("chk")


__all__ = [
    "CHECK_DISCLAIMER",
    "CheckError",
    "REPORT_PRICE_KRW",
    "SHARE_TTL_DAYS",
    "analyze_contract",
    "build_check_items",
    "build_share_report",
    "claim_check",
    "create_share",
    "get_share_view",
    "mask_core_text",
    "mask_names_and_refs",
    "mask_public_payload",
    "mask_public_text",
    "public_view",
    "purge_owned_shares",
    "share_grant",
    "transition_hold",
    "unlock_check",
]
