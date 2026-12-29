"""B. OCR과 증빙 자동 연결.

계약서·영수증·문자·공지·이용 기록을 하나의 증빙(evidence_item) 구조로 등록하고,
업체명·사업자번호·계약일·금액·총 횟수·계약번호로 이용권(Pass) 후보에 연결한다.

- 자동 연결 근거(어느 필드가 어떻게 맞았는지)와 신뢰도(0~1)를 함께 저장한다
- 신뢰도가 높고 충돌이 없으면 `linked`(자동 연결), 애매하거나 충돌이 있으면
  `needs_confirmation`(사용자 확인 대기), 맞는 이용권이 없으면 `unmatched`
- 사용자가 확인(confirm)·연결 해제(unlink)·다른 이용권으로 수정(relink)할 수 있고
  같은 증빙을 다시 넣어도 content_hash 로 중복을 막는다
- 증빙 값과 이용권 값이 다르면 금액·날짜·횟수 충돌(conflicts)을 표시한다
- 증빙이 새로 연결·확인·해제·수정되면 그 이용권의 대기 중 요청서·맡긴 일·환불 확인을
  다시 검증하도록 evidence_recheck 문서에 남긴다 (자동 승인·자동 변경 없음)
- 다중 페이지 유료 OCR 은 실제로 읽은 쪽 수만큼 한도를 차감한다 (쪽 수 초과는 429, 저장 안 함)
- Drive·Gmail 에서 가져온 자료도 같은 증빙 구조로 들어간다 (source="drive" | "gmail")
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.approval.store import new_id
from app.p0b import ocr_guard
from app.v15.common import (
    as_date,
    biz_digits,
    biz_from_text,
    compact,
    content_hash,
    contract_no_from_text,
    excerpt,
    name_matches,
    now_kst,
    parse_won,
)

EVIDENCE = "evidence_item"
LINK = "evidence_link"  # doc_id = evidence_id
RECHECK = "evidence_recheck"  # doc_id = pass_id
EVIDENCE_TEXT = "evidence_text"  # doc_id = evidence_id (수동 증빙의 마스킹 원문 · 검색용)
OCR_LEDGER = ocr_guard.OCR_LEDGER

KINDS = ("contract", "receipt", "sms", "notice", "usage_record")
STATUSES = ("linked", "needs_confirmation", "unmatched", "unlinked")

# 자동 연결 신뢰도 기준
AUTO_LINK_MIN = 0.75
CONFIRM_MIN = 0.40

_KIND_WORDS = {
    "receipt": ("영수증", "매출전표", "결제내역", "결제 내역", "receipt", "전표"),
    "sms": ("문자", "sms", "mms"),
    "notice": ("공지", "안내문", "운영 종료", "폐업", "휴업", "승계", "양도"),
    "usage_record": ("이용기록", "이용 기록", "출석", "사용 기록", "usage"),
    "contract": ("계약서", "이용권", "회원권", "수강권", "contract"),
}


class EvidenceError(Exception):
    def __init__(self, status: int, code: str, detail: str, extra: dict | None = None) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail
        self.extra = extra or {}


def _iso(dt: datetime | None = None) -> str:
    return (dt or now_kst()).isoformat()


# ---------------------------------------------------------------- 등록


def classify_kind(*, filename: str | None = None, draft: dict | None = None, text: str = "") -> str:
    """파일명·추출 필드·원문으로 증빙 종류를 고른다 (결정적 규칙, 추측해 채우지 않음)."""
    hay = " ".join([filename or "", (text or "")[:400]]).lower()
    draft = draft or {}
    score = {k: 0 for k in KINDS}
    for kind, words in _KIND_WORDS.items():
        for w in words:
            if w.lower() in hay:
                score[kind] += 2 if w.lower() in (filename or "").lower() else 1
    if (draft.get("payment") or {}).get("amount") is not None or (draft.get("payment") or {}).get(
        "paid_on"
    ):
        score["receipt"] += 2
    if (draft.get("contract") or {}).get("total_sessions") is not None:
        score["contract"] += 1
    if (draft.get("usage") or {}).get("used_sessions") is not None and not (
        draft.get("contract") or {}
    ).get("total_sessions"):
        score["usage_record"] += 2
    best = max(KINDS, key=lambda k: (score[k], -KINDS.index(k)))
    return best if score[best] > 0 else "contract"


def extract_identifiers(
    draft: dict | None, text: str | None = None, *, extra: dict | None = None
) -> dict[str, Any]:
    """OCR 초안(마스킹된 draft)과 원문에서 연결에 쓸 값만 꺼낸다.

    업체명·사업자번호·계약일·금액·총 횟수·사용 횟수·계약번호. 없는 값은 None (0으로 채우지 않음).
    """
    draft = draft or {}
    business = draft.get("business") or {}
    contract = draft.get("contract") or {}
    payment = draft.get("payment") or {}
    usage = draft.get("usage") or {}
    branch = business.get("branch")
    name = business.get("name")
    if name and branch and compact(branch) not in compact(name):
        name = f"{name} {branch}".strip()
    biz = biz_digits(business.get("biz_reg_no")) or biz_from_text(text)
    signed_on = as_date(contract.get("signed_on")) or as_date(payment.get("paid_on"))
    amount = parse_won(contract.get("price"))
    if amount is None:
        amount = parse_won(payment.get("amount"))
    ident: dict[str, Any] = {
        "business_name": name or None,
        "biz_reg_no": biz,
        "signed_on": signed_on.isoformat() if signed_on else None,
        "amount": amount,
        "total_sessions": contract.get("total_sessions"),
        "used_sessions": usage.get("used_sessions"),
        "contract_no": contract_no_from_text(text) or contract_no_from_text(extra_text(extra)),
    }
    for k, v in (extra or {}).items():
        if k in ident and ident[k] is None and v is not None:
            ident[k] = v
    return ident


def extra_text(extra: dict | None) -> str:
    if not extra:
        return ""
    return " ".join(str(v) for v in extra.values() if isinstance(v, str))


def _item_from_intake(
    intake: dict, *, source: str, source_ref: str | None, at: datetime
) -> dict[str, Any]:
    draft = intake.get("draft") or {}
    text = intake.get("source_text_masked") or ""
    ident = extract_identifiers(draft, text)
    kind = classify_kind(filename=intake.get("filename"), draft=draft, text=text)
    chash = content_hash(
        intake.get("source_text_sha256"),
        intake.get("filename"),
        intake.get("size_bytes"),
        sorted(ident.items()),
    )
    return {
        "evidence_id": new_id("evd"),
        "kind": kind,
        "source": source,
        "source_ref": source_ref,
        "intake_id": intake.get("intake_id"),
        "filename": ocr_guard.mask_filename(intake.get("filename")),
        "content_type": intake.get("content_type"),
        "content_hash": chash,
        "logical_key": logical_key(kind, ident),
        "identifiers": ident,
        "ocr_status": intake.get("ocr_status"),
        "ocr_measured": bool(intake.get("ocr_measured")),
        "ocr_engine": intake.get("ocr_engine"),
        "page_count": intake.get("page_count") or 0,
        "clauses_count": len(intake.get("clauses") or []),
        "text_excerpt": excerpt(text, 300),
        "privacy": intake.get("privacy") or {},
        "status": "unmatched",
        "pass_id": None,
        "created_at": _iso(at),
        "updated_at": _iso(at),
    }


def logical_key(kind: str, ident: dict[str, Any]) -> str | None:
    """증빙의 논리적 동일성 키: 종류 + 업체명 + 계약일 + 금액 (같은 거래의 증빙은 하나로)."""
    ident = ident or {}
    name = compact(ident.get("business_name") or "")
    signed = ident.get("signed_on")
    amount = ident.get("amount")
    if not (name and (signed is not None or amount is not None)):
        return None
    return content_hash(kind, name, signed, amount)


def _find_duplicate(store, chash: str, lkey: str | None = None) -> dict[str, Any] | None:
    for _id, _v, body in store.list_docs(EVIDENCE):
        if body.get("content_hash") == chash:
            return body
        if lkey and body.get("logical_key") == lkey:
            return body
    return None


def register_evidence(
    store,
    *,
    intake: dict | None = None,
    source: str = "manual",
    source_ref: str | None = None,
    kind: str | None = None,
    identifiers: dict[str, Any] | None = None,
    filename: str | None = None,
    text: str | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """증빙 1건 등록 + 자동 연결 시도. 같은 내용이 이미 있으면 새로 만들지 않는다."""
    at = at or now_kst()
    with store.lock:
        if intake is not None:
            item = _item_from_intake(intake, source=source, source_ref=source_ref, at=at)
            if kind:
                item["kind"] = kind
        else:
            raw_text, raw_filename = text, filename
            # 저장하는 값은 길이와 상관없이 가린다. 값 추출·중복 판정만 원래 입력으로 한다
            text = ocr_guard.mask_pii(text)[0] if text else text
            filename = ocr_guard.mask_filename(filename)
            clean = {k: (v if v is not None else None) for k, v in (identifiers or {}).items()}
            ident = extract_identifiers({}, raw_text)
            for k in ident:
                if k in clean and clean[k] is not None:
                    ident[k] = clean[k]
            if ident.get("biz_reg_no"):
                ident["biz_reg_no"] = biz_digits(ident["biz_reg_no"]) or ident["biz_reg_no"]
            if ident.get("signed_on"):
                d = as_date(ident["signed_on"])
                ident["signed_on"] = d.isoformat() if d else None
            if ident.get("amount") is not None:
                ident["amount"] = parse_won(ident["amount"])
            chash = content_hash(
                "manual", sorted(ident.items()), compact(raw_text or ""), raw_filename
            )
            item_kind = kind or classify_kind(filename=raw_filename, text=raw_text or "")
            item = {
                "evidence_id": new_id("evd"),
                "kind": item_kind,
                "source": source,
                "source_ref": source_ref,
                "intake_id": None,
                "filename": filename,
                "content_type": None,
                "content_hash": chash,
                "logical_key": logical_key(item_kind, ident),
                "identifiers": ident,
                "ocr_status": None,
                "ocr_measured": False,
                "ocr_engine": None,
                "page_count": 0,
                "clauses_count": 0,
                "text_excerpt": excerpt(text, 300),
                "privacy": {},
                "status": "unmatched",
                "pass_id": None,
                "created_at": _iso(at),
                "updated_at": _iso(at),
            }
        dup = _find_duplicate(store, item["content_hash"], item.get("logical_key"))
        if dup is not None:
            return {**dup, "duplicate": True}
        store.put_doc(EVIDENCE, item["evidence_id"], item)
        if intake is None:
            _remember_search_text(store, item["evidence_id"], text)
        return {**evaluate_link(store, item["evidence_id"], at=at, by="auto"), "duplicate": False}


def _remember_search_text(store, evidence_id: str, text: str | None) -> None:
    """수동으로 넣은 증빙도 원문 키워드 검색(F09-06)이 되도록 마스킹 원문을 따로 보관한다.

    응답·목록 모양은 바꾸지 않는다. 300자 이하이면 이미 text_excerpt에 전부 있다.
    """
    clean = (text or "").strip()
    if len(clean) <= 300:
        return
    masked, _masks = ocr_guard.mask_pii(clean)
    store.put_doc(
        EVIDENCE_TEXT,
        evidence_id,
        {"evidence_id": evidence_id, "text": masked[:50_000], "masked": True},
    )


def register_from_intake(
    store, intake: dict, *, source: str = "upload", at: datetime | None = None
):
    """업로드·Drive 가져오기 intake 를 같은 증빙 구조로 자동 등록한다."""
    ref = intake.get("drive_file_id") or intake.get("intake_id")
    return register_evidence(store, intake=intake, source=source, source_ref=ref, at=at)


# ---------------------------------------------------------------- 후보 평가·연결


def _pass_identifiers(p) -> dict[str, Any]:
    c, pay, u, b = p.contract, p.payment, p.usage, p.business
    return {
        "business_name": b.name + (f" {b.branch}" if b.branch else ""),
        "biz_reg_no": biz_digits(b.biz_reg_no),
        "signed_on": c.signed_on.isoformat() if c.signed_on else None,
        "amount": c.price if c.price is not None else pay.amount,
        "total_sessions": c.total_sessions,
        "used_sessions": u.used_sessions,
        "contract_no": p.pass_id,
        "payment_amount": pay.amount,
        "clause_text": " ".join(cl.text for cl in c.clauses),
    }


def _evaluate_pass(p, ident: dict[str, Any]) -> tuple[float, list[dict], list[dict], bool]:
    """(신뢰도, 근거 목록, 충돌 목록, 후보인지)."""
    pi = _pass_identifiers(p)
    basis: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    score = 0.0
    strong_mismatch = False

    ev_biz, pv_biz = ident.get("biz_reg_no"), pi["biz_reg_no"]
    if ev_biz and pv_biz:
        if ev_biz == pv_biz:
            score += 0.25
            basis.append(
                {
                    "field": "biz_reg_no",
                    "evidence": ev_biz,
                    "pass": pv_biz,
                    "matched": True,
                    "detail": "사업자등록번호가 같아요",
                }
            )
        else:
            strong_mismatch = True
            conflicts.append(
                {
                    "field": "biz_reg_no",
                    "evidence": ev_biz,
                    "pass": pv_biz,
                    "message": "사업자등록번호가 계약과 달라요",
                }
            )

    ev_name, pv_name = ident.get("business_name"), pi["business_name"]
    name_hit = False
    if ev_name and pv_name:
        name_hit = name_matches(ev_name, pv_name)
        if name_hit:
            score += 0.30
            basis.append(
                {
                    "field": "business_name",
                    "evidence": ev_name,
                    "pass": pv_name,
                    "matched": True,
                    "detail": "업체명이 같아요",
                }
            )
        else:
            strong_mismatch = True

    if not name_hit and not (ev_biz and pv_biz and ev_biz == pv_biz):
        # 업체명도 사업자번호도 안 맞으면 후보가 아니다 (다른 업체의 영수증)
        return 0.0, basis, conflicts, False

    ev_date, pv_date = ident.get("signed_on"), pi["signed_on"]
    if ev_date and pv_date:
        if ev_date == pv_date:
            score += 0.15
            basis.append(
                {
                    "field": "signed_on",
                    "evidence": ev_date,
                    "pass": pv_date,
                    "matched": True,
                    "detail": "계약일(결제일)이 같아요",
                }
            )
        else:
            conflicts.append(
                {
                    "field": "signed_on",
                    "evidence": ev_date,
                    "pass": pv_date,
                    "message": "계약일(결제일)이 계약과 달라요",
                }
            )

    ev_amount, pv_amount = ident.get("amount"), pi["amount"]
    if ev_amount is not None and pv_amount is not None:
        if ev_amount == pv_amount:
            score += 0.15
            basis.append(
                {
                    "field": "amount",
                    "evidence": ev_amount,
                    "pass": pv_amount,
                    "matched": True,
                    "detail": "금액이 같아요",
                }
            )
        else:
            conflicts.append(
                {
                    "field": "amount",
                    "evidence": ev_amount,
                    "pass": pv_amount,
                    "message": f"금액이 달라요 (증빙 {ev_amount:,}원 · 계약 {pv_amount:,}원)",
                }
            )

    ev_sessions, pv_sessions = ident.get("total_sessions"), pi["total_sessions"]
    if ev_sessions is not None and pv_sessions is not None:
        if ev_sessions == pv_sessions:
            score += 0.15
            basis.append(
                {
                    "field": "total_sessions",
                    "evidence": ev_sessions,
                    "pass": pv_sessions,
                    "matched": True,
                    "detail": "총 횟수가 같아요",
                }
            )
        else:
            conflicts.append(
                {
                    "field": "total_sessions",
                    "evidence": ev_sessions,
                    "pass": pv_sessions,
                    "message": f"총 횟수가 달라요 (증빙 {ev_sessions}회 · 계약 {pv_sessions}회)",
                }
            )

    ev_used, pv_used = ident.get("used_sessions"), pi["used_sessions"]
    if ev_used is not None and pv_used is not None and ev_used != pv_used:
        conflicts.append(
            {
                "field": "used_sessions",
                "evidence": ev_used,
                "pass": pv_used,
                "message": f"사용 횟수가 달라요 (증빙 {ev_used}회 · 계약 {pv_used}회)",
            }
        )

    ev_no = ident.get("contract_no")
    if ev_no:
        hit = compact(ev_no) == compact(p.pass_id) or compact(ev_no) in compact(pi["clause_text"])
        if hit:
            score += 0.20
            basis.append(
                {
                    "field": "contract_no",
                    "evidence": ev_no,
                    "pass": p.pass_id,
                    "matched": True,
                    "detail": "계약번호가 계약서에 있어요",
                }
            )
        elif compact(ev_no) in compact(pi["business_name"] + pi["contract_no"]):
            score += 0.05

    if strong_mismatch:
        score = min(score, 0.35)
    return round(min(score, 1.0), 2), basis, conflicts, True


def candidates(store, ident: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for p in store.list_passes():
        conf, basis, conflicts, is_candidate = _evaluate_pass(p, ident)
        if is_candidate:
            out.append(
                {
                    "pass_id": p.pass_id,
                    "business_name": p.business.name,
                    "confidence": conf,
                    "basis": basis,
                    "conflicts": conflicts,
                }
            )
    out.sort(key=lambda c: (-c["confidence"], c["pass_id"]))
    return out


def _decide(cands: list[dict[str, Any]]) -> tuple[str, dict[str, Any] | None, str]:
    if not cands:
        return "unmatched", None, "맞는 이용권을 찾지 못했어요"
    top = cands[0]
    tied = len(cands) > 1 and abs(cands[1]["confidence"] - top["confidence"]) < 0.05
    if top["conflicts"]:
        return "needs_confirmation", top, "증빙 값이 이용권과 달라 확인이 필요해요"
    if tied:
        return "needs_confirmation", top, "비슷한 이용권이 여러 개라 확인이 필요해요"
    if top["confidence"] >= AUTO_LINK_MIN:
        return "linked", top, "증빙의 핵심 정보가 이용권과 일치해 자동으로 연결했어요"
    # 업체명·사업자번호 같은 핵심 단서가 하나라도 맞은 후보가 있으면 사용자 확인을 기다린다
    return "needs_confirmation", top, "일부 정보만 맞아 확인이 필요해요"


def evaluate_link(store, evidence_id: str, *, at: datetime | None = None, by: str = "auto"):
    """증빙 후보를 다시 평가해 연결 상태를 갱신한다."""
    at = at or now_kst()
    hit = store.get_doc(EVIDENCE, evidence_id)
    if hit is None:
        raise EvidenceError(404, "evidence_not_found", f"증빙 없음: {evidence_id}")
    item = dict(hit[1])
    cands = candidates(store, item.get("identifiers") or {})
    status, chosen, message = _decide(cands)
    prev = store.get_doc(LINK, evidence_id)
    history = list(prev[1].get("history") or []) if prev else []
    link = {
        "evidence_id": evidence_id,
        "pass_id": chosen["pass_id"] if chosen else None,
        "status": status,
        "confidence": chosen["confidence"] if chosen else 0.0,
        "basis": chosen["basis"] if chosen else [],
        "conflicts": chosen["conflicts"] if chosen else [],
        "candidates": [
            {
                "pass_id": c["pass_id"],
                "business_name": c["business_name"],
                "confidence": c["confidence"],
            }
            for c in cands[:5]
        ],
        "message": message,
        "linked_by": by if status == "linked" else None,
        "created_at": prev[1].get("created_at") if prev else _iso(at),
        "updated_at": _iso(at),
        "history": history + [{"at": _iso(at), "action": status, "by": by, "detail": message}],
    }
    store.put_doc(LINK, evidence_id, link)
    item["status"] = status
    item["pass_id"] = link["pass_id"]
    item["updated_at"] = _iso(at)
    store.put_doc(EVIDENCE, evidence_id, item)
    if status == "linked" and link["pass_id"]:
        revalidate_related(
            store, link["pass_id"], reason="evidence_linked", evidence_id=evidence_id, at=at
        )
    return _merged(store, item)


def _link(store, evidence_id: str) -> dict[str, Any] | None:
    hit = store.get_doc(LINK, evidence_id)
    return dict(hit[1]) if hit else None


def _evidence(store, evidence_id: str) -> dict[str, Any]:
    hit = store.get_doc(EVIDENCE, evidence_id)
    if hit is None:
        raise EvidenceError(404, "evidence_not_found", f"증빙 없음: {evidence_id}")
    return dict(hit[1])


def confirm_evidence(
    store,
    evidence_id: str,
    *,
    pass_id: str | None = None,
    case_id: str | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """사용자 확인: 대기 중 연결을 확정하거나(pass_id 없으면 1순위), 다른 이용권으로 수정 연결."""
    at = at or now_kst()
    return _manual_link(
        store, evidence_id, pass_id=pass_id, case_id=case_id, action="confirmed", at=at
    )


def relink_evidence(
    store,
    evidence_id: str,
    *,
    pass_id: str,
    case_id: str | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    at = at or now_kst()
    if not pass_id:
        raise EvidenceError(422, "pass_id_required", "연결할 이용권(pass_id)이 필요해요")
    return _manual_link(
        store, evidence_id, pass_id=pass_id, case_id=case_id, action="relinked", at=at
    )


def _manual_link(
    store,
    evidence_id: str,
    *,
    pass_id: str | None,
    case_id: str | None,
    action: str,
    at: datetime,
) -> dict[str, Any]:
    with store.lock:
        item = _evidence(store, evidence_id)
        link = _link(store, evidence_id) or {}
        cands = candidates(store, item.get("identifiers") or {})
        if pass_id is None:
            if not cands:
                raise EvidenceError(
                    422, "no_candidate", "연결할 이용권 후보가 없어요. 이용권을 골라 주세요"
                )
            pass_id = cands[0]["pass_id"]
        p = store.get_pass(pass_id)
        if p is None:
            raise EvidenceError(404, "pass_not_found", f"이용권 없음: {pass_id}")
        if case_id is not None:
            case = store.get_case(case_id)
            if case is None:
                raise EvidenceError(404, "case_not_found", f"사건 없음: {case_id}")
            if case.pass_id != pass_id:
                raise EvidenceError(422, "case_pass_mismatch", "사건의 이용권을 확인해 주세요")
        conf, basis, conflicts, _is_candidate = _evaluate_pass(p, item.get("identifiers") or {})
        prev_pass = link.get("pass_id")
        history = list(link.get("history") or [])
        history.append(
            {
                "at": _iso(at),
                "action": action,
                "by": "user",
                "detail": f"{pass_id} 로 연결"
                + (f" (사건 {case_id})" if case_id else "")
                + (" · 충돌 있음" if conflicts else ""),
            }
        )
        new_link = {
            "evidence_id": evidence_id,
            "pass_id": pass_id,
            "case_id": case_id,
            "status": "linked",
            "confidence": conf,
            "basis": basis,
            "conflicts": conflicts,
            "candidates": link.get("candidates")
            or [
                {
                    "pass_id": c["pass_id"],
                    "business_name": c["business_name"],
                    "confidence": c["confidence"],
                }
                for c in cands[:5]
            ],
            "message": "사용자가 확인했어요"
            if not conflicts
            else "사용자가 확인했지만 증빙 값과 다른 부분이 있어요",
            "linked_by": "user",
            "created_at": link.get("created_at") or _iso(at),
            "updated_at": _iso(at),
            "history": history,
        }
        store.put_doc(LINK, evidence_id, new_link)
        item["status"] = "linked"
        item["pass_id"] = pass_id
        item["updated_at"] = _iso(at)
        store.put_doc(EVIDENCE, evidence_id, item)
        revalidate_related(
            store, pass_id, reason=f"evidence_{action}", evidence_id=evidence_id, at=at
        )
        if prev_pass and prev_pass != pass_id:
            revalidate_related(
                store, prev_pass, reason="evidence_relinked_away", evidence_id=evidence_id, at=at
            )
        return {**item, **new_link}


def unlink_evidence(store, evidence_id: str, *, at: datetime | None = None) -> dict[str, Any]:
    """연결 해제. 증빙은 지우지 않고 unlinked로 남기며 이력을 보존한다."""
    at = at or now_kst()
    with store.lock:
        item = _evidence(store, evidence_id)
        link = _link(store, evidence_id) or {}
        prev_pass = link.get("pass_id") or item.get("pass_id")
        history = list(link.get("history") or [])
        history.append({"at": _iso(at), "action": "unlinked", "by": "user", "detail": "연결 해제"})
        new_link = {
            **{k: link.get(k) for k in ("evidence_id", "confidence", "basis", "conflicts")},
            "evidence_id": evidence_id,
            "pass_id": None,
            "case_id": None,
            "status": "unlinked",
            "confidence": 0.0,
            "basis": [],
            "conflicts": [],
            "candidates": link.get("candidates") or [],
            "message": "연결을 해제했어요",
            "linked_by": None,
            "created_at": link.get("created_at") or _iso(at),
            "updated_at": _iso(at),
            "history": history,
        }
        store.put_doc(LINK, evidence_id, new_link)
        item["status"] = "unlinked"
        item["pass_id"] = None
        item["updated_at"] = _iso(at)
        store.put_doc(EVIDENCE, evidence_id, item)
        if prev_pass:
            revalidate_related(
                store, prev_pass, reason="evidence_unlinked", evidence_id=evidence_id, at=at
            )
        return {**item, **new_link}


# ---------------------------------------------------------------- 다시 검증


def revalidate_related(
    store, pass_id: str, *, reason: str, evidence_id: str | None = None, at: datetime | None = None
) -> dict[str, Any]:
    """증빙 변경으로 영향받는 판단·요청서·맡긴 일·환불 확인을 다시 검증 대상으로 표시한다.

    자동으로 승인·무효화하지 않는다. 대기 중 요청서는 approval 의 승인 시 재검증(snapshot 비교)이
    그대로 막고, 여기서는 다시 확인해야 할 목록과 까닭을 남긴다.
    """
    from app.tasks import lifecycle as lc

    at = at or now_kst()
    link = _link(store, evidence_id) if evidence_id else None
    conflicts = (link or {}).get("conflicts") or []
    drafts = []
    for case in store.list_cases(pass_id):
        for d in store.drafts_of(case):
            if str(getattr(d.status, "value", d.status)) in ("pending_approval", "approved"):
                drafts.append(
                    {
                        "draft_id": d.draft_id,
                        "case_id": case.case_id,
                        "status": str(getattr(d.status, "value", d.status)),
                        "needs_revalidation": True,
                        "reason": reason,
                        "conflict_fields": [c["field"] for c in conflicts],
                    }
                )
    goals = [
        {
            "goal_id": g["goal_id"],
            "status": g.get("status"),
            "needs_revalidation": True,
            "reason": reason,
        }
        for g in lc.list_goals(store)
        if g.get("pass_id") == pass_id and g.get("status") not in lc.FINAL
    ]
    checks = []
    for _cid, _v, body in store.list_docs("refund_check"):
        if body.get("pass_id") == pass_id and body.get("status") in ("waiting", "partial", "later"):
            checks.append({"case_id": body.get("case_id"), "status": body.get("status")})
    prev = store.get_doc(RECHECK, pass_id)
    events = list(prev[1].get("events") or []) if prev else []
    entry = {
        "at": _iso(at),
        "reason": reason,
        "evidence_id": evidence_id,
        "conflict_fields": [c["field"] for c in conflicts],
    }
    doc = {
        "pass_id": pass_id,
        "needs_revalidation": bool(drafts or goals or checks or conflicts),
        "last_reason": reason,
        "last_evidence_id": evidence_id,
        "conflicts": conflicts,
        "drafts": drafts,
        "goals": goals,
        "refund_checks": checks,
        "updated_at": _iso(at),
        "events": (events + [entry])[-30:],
    }
    store.put_doc(RECHECK, pass_id, doc)
    return doc


def get_recheck(store, pass_id: str) -> dict[str, Any]:
    hit = store.get_doc(RECHECK, pass_id)
    return (
        dict(hit[1])
        if hit
        else {
            "pass_id": pass_id,
            "needs_revalidation": False,
            "drafts": [],
            "goals": [],
            "refund_checks": [],
            "events": [],
        }
    )


# ---------------------------------------------------------------- 목록


def _merged(store, item: dict[str, Any]) -> dict[str, Any]:
    link = _link(store, item["evidence_id"]) or {}
    out = dict(item)
    out.update(
        {
            "confidence": link.get("confidence", 0.0),
            "basis": link.get("basis", []),
            "conflicts": link.get("conflicts", []),
            "candidates": link.get("candidates", []),
            "message": link.get("message"),
            "linked_by": link.get("linked_by"),
            "case_id": link.get("case_id"),
            "history": link.get("history", []),
        }
    )
    return out


def reevaluate_unlinked(store, *, at: datetime | None = None) -> list[dict[str, Any]]:
    """새 이용권이 생기거나 값이 바뀌면, 연결되지 않은 증빙의 후보를 다시 평가한다.

    사용자가 이미 확인(confirmed)·해제(unlinked)한 증빙은 건드리지 않는다.
    """
    out: list[dict[str, Any]] = []
    for _id, _v, body in list(store.list_docs(EVIDENCE)):
        if body.get("status") in ("unmatched", "needs_confirmation") and not body.get("linked_by"):
            out.append(evaluate_link(store, body["evidence_id"], at=at, by="auto"))
    return out


def current_links(store, *, pass_id: str | None = None) -> list[tuple[str, str, str | None]]:
    """돈 그래프와 Agent가 함께 쓰는 현재 유효한 연결. 호출부에서 store.lock을 잡는다."""
    rows = []
    cases: dict[str, str | None] = {}
    for eid, _, link in store.list_docs(LINK):
        if not isinstance(link, dict) or link.get("status") != "linked" or link.get("conflicts"):
            continue
        pid, cid = link.get("pass_id"), link.get("case_id")
        if not isinstance(pid, str) or (pass_id is not None and pid != pass_id):
            continue
        if link.get("evidence_id") != eid:
            continue
        if cid is not None:
            if not isinstance(cid, str):
                continue
            if cid not in cases:
                case = store.get_case(cid)
                cases[cid] = case.pass_id if case and store.successor_case(cid) is None else None
            if cases[cid] != pid:
                continue
        hit = store.get_doc(EVIDENCE, eid)
        item = hit[1] if hit else None
        if (
            isinstance(item, dict)
            and item.get("status") == "linked"
            and item.get("pass_id") == pid
            and item.get("evidence_id") == eid
        ):
            rows.append((eid, pid, cid))
    return rows


def list_evidence(store, *, pass_id: str | None = None) -> list[dict[str, Any]]:
    rows = [_merged(store, body) for _id, _v, body in store.list_docs(EVIDENCE)]
    if pass_id is not None:
        rows = [r for r in rows if r.get("pass_id") == pass_id]
    return list(reversed(rows))


def get_evidence(store, evidence_id: str) -> dict[str, Any]:
    return _merged(store, _evidence(store, evidence_id))


# ---------------------------------------------------------------- 다중 페이지 OCR 한도


def billable_ocr_pages(parsed: Any) -> int:
    """실제 유료 OCR이 읽은 쪽 수. Vision 은 source=='ocr'/ocr_status=='recognized' 쪽만 센다."""
    pages = getattr(parsed, "pages", None) or []
    if not pages:
        return 1 if getattr(parsed, "measured", False) else 0
    count = sum(
        1
        for p in pages
        if str(p.get("ocr_status") or "") == "recognized" or p.get("source") == "ocr"
    )
    return count


def charge_extra_ocr_pages(
    store,
    *,
    billable_pages: int,
    already_charged: int = 1,
    as_of: datetime | None = None,
    limits: dict[str, Any],
) -> dict[str, Any] | None:
    """이미 1회 차감한 유료 OCR 이 실제로 읽은 쪽 수만큼 더 차감한다.

    남은 한도보다 쪽 수가 많으면 아무것도 차감하지 않고 OcrBudgetExceeded(429)를 던진다
    (부분 차감·부분 저장 없음).
    """
    extra = max(int(billable_pages) - int(already_charged), 0)
    if extra <= 0:
        return None
    at = as_of or now_kst()
    day = at.astimezone(ocr_guard.KST).date().isoformat()
    month = at.astimezone(ocr_guard.KST).strftime("%Y-%m")
    with store.lock:
        hit = store.get_doc(OCR_LEDGER, "ledger")
        led = dict(hit[1]) if hit else {}
        day_calls = int(led.get("day_calls", 0)) if led.get("day") == day else 0
        month_calls = int(led.get("month_calls", 0)) if led.get("month") == month else 0
        day_left = int(limits["daily"]) - day_calls
        month_left = int(limits["monthly"]) - month_calls
        if day_left < extra:
            raise ocr_guard.OcrBudgetExceeded(
                "daily",
                (
                    f"이 문서는 OCR {billable_pages}쪽이 필요해요. "
                    f"오늘 남은 호출은 {max(day_left, 0)}회예요"
                ),
            )
        if month_left < extra:
            raise ocr_guard.OcrBudgetExceeded(
                "monthly",
                (
                    f"이 문서는 OCR {billable_pages}쪽이 필요해요. "
                    f"이번 달 남은 호출은 {max(month_left, 0)}회예요"
                ),
            )
        new = {
            "day": day,
            "month": month,
            "day_calls": day_calls + extra,
            "month_calls": month_calls + extra,
            "total_calls": int(led.get("total_calls", 0)) + extra,
            "est_cost_usd": round(
                float(led.get("est_cost_usd", 0.0))
                + float(limits.get("cost_per_call_usd", 0.0)) * extra,
                6,
            ),
            "updated_at": at.isoformat(),
        }
        store.put_doc(OCR_LEDGER, "ledger", new)
    return new


def evidence_for_pass(store, pass_id: str) -> dict[str, Any]:
    items = list_evidence(store, pass_id=pass_id)
    return {
        "pass_id": pass_id,
        "items": items,
        "count": len(items),
        "linked_count": sum(1 for i in items if i.get("status") == "linked"),
        "pending_confirmation_count": sum(
            1 for i in items if i.get("status") == "needs_confirmation"
        ),
        "conflict_count": sum(1 for i in items if i.get("conflicts")),
        "recheck": get_recheck(store, pass_id),
    }


__all__ = [
    "AUTO_LINK_MIN",
    "CONFIRM_MIN",
    "EVIDENCE",
    "EVIDENCE_TEXT",
    "EvidenceError",
    "LINK",
    "RECHECK",
    "billable_ocr_pages",
    "candidates",
    "charge_extra_ocr_pages",
    "classify_kind",
    "confirm_evidence",
    "evaluate_link",
    "evidence_for_pass",
    "extract_identifiers",
    "get_evidence",
    "get_recheck",
    "list_evidence",
    "register_evidence",
    "register_from_intake",
    "relink_evidence",
    "reevaluate_unlinked",
    "revalidate_related",
    "unlink_evidence",
]
