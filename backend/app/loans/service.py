"""개인 간 차용 (S10–S15) 호스트. 판단은 #20 Personal 정책, 저장·버전·중복 키는 여기서 한다.

- 세션 하나 = 사용자 한 명(OWNER). 상대 B는 모의: 상대 응답·확인은 시연용 API로 넣는다
- 저장은 store 범용 문서(docs). 잔액은 저장하지 않고 코드가 계산한다 (LLM 숫자 사용 금지)
- 판단: 조건 입력·변경 → personal_policy.evaluate, 기한 → evaluate_deadline_graph(#19 이벤트),
  상환·확인 → evaluate_repayment_snapshot, 상대 응답 → derive_history_flags + evaluate
- 상대에게 실제로 보내지 않는다. 승인하면 모의 발송함에 결과물당 1건
"""

import calendar
import hashlib
import json
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.agents.personal_completion import evaluate_repayment_snapshot
from app.agents.personal_contract import deadline_facts
from app.agents.personal_graph import evaluate_deadline_graph
from app.agents.personal_history import VerifiedEvent, derive_history_flags
from app.agents.personal_policy import TONES, Plan, cycle_key, evaluate
from app.approval.store import KeepWrites, new_id, now
from app.events.deadline import (
    KST,
    check_deadlines,
    deadline_key,
    replay_key_prefix,
    trigger_offsets,
)
from app.schemas import Decision, ProgressStep, RecordKind
from app.schemas.case import DraftStatus
from app.schemas.loan import (
    ActorRole,
    ArtifactKind,
    ConfirmChoice,
    ConfirmTargetKind,
    FundedStatus,
    InterestKind,
    InterestTerms,
    LoanAgreement,
    LoanArtifact,
    LoanCase,
    LoanConfirmation,
    LoanOutboxItem,
    LoanReasonCode,
    LoanRole,
    LoanSnapshot,
    LoanStatus,
    Repayment,
    RepaymentStatus,
    ResponseChoice,
)
from app.schemas.personal import (
    AgreementKind,
    AgreementRef,
    Goal,
    PersonalProfile,
    Preference,
    Tone,
)

INTEREST_TOTAL = "loan_interest_total"  # 둘이 정한 이자 총액 (공유 스키마 밖의 문서)
OWNER = "me"  # 세션 하나 = 사용자 한 명. 요청 본문의 owner는 받지 않는다

LOAN, PREF, CASE, STATE, SEEN, ART, OUTBOX = (
    "loan",
    "loan_pref",
    "loan_case",
    "loan_state",
    "loan_seen",
    "loan_artifact",
    "loan_outbox",
)

SUMMARY = {
    "missing_terms": "원금이나 상환일이 비어 있어 약속을 확정하지 않았어요",
    "interest_unknown": "이자 약정 근거가 없어 잔액을 확정하지 않았어요",
    "evidence_conflict": "상환 증빙이 맞지 않아 확인이 필요해요",
    "paid_claim_unverified": "갚았다는 말만 있고 증빙이 없어 잔액은 그대로예요",
    "waiting_other_confirmation": "양측 확인이 끝나야 약속 완료로 바뀌어요",
    "payment_check_required": "오늘 상환일이에요. 입금 여부를 먼저 확인해 주세요",
    "event_order_uncertain": "소식의 순서가 분명하지 않아 확인이 필요해요",
    "agreement_unconfirmed": "어떤 약속인지 확인이 필요해요",
    "new_agreement_candidate": "약속을 저장했어요",
    "reschedule_requested": "상환일 변경 요청이 왔어요. 합의 전까지 기존 상환일을 유지해요",
    "deadline_reminder_due": "상환일이 다가왔어요. 보낼 문구를 골라 주세요",
    "partial_repayment": "일부 상환을 반영했어요",
    "fully_repaid": "양측 확인이 끝나 약속을 완료했어요",
    "correction_received": "정정된 내용으로 다시 판단했어요. 이전 결과물은 무효예요",
}


class LoanError(Exception):
    """의도한 거절. status = HTTP 코드, code = 화면이 분기할 이름."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


class StaleLoan(LoanError, KeepWrites):
    """결과물이 최신 약속 상태와 다름 (409). 무효 표시는 남긴다."""


# ---------------- 읽기 ----------------
def _j(model: Any) -> dict:
    return model.model_dump(mode="json")


def get_loan(store, loan_id: str) -> LoanAgreement:
    hit = store.get_doc(LOAN, loan_id)
    if hit is None:
        raise LoanError(404, "not_found", f"약속 없음: {loan_id}")
    return LoanAgreement.model_validate(hit[1])


def list_loans(store) -> list[LoanAgreement]:
    return [LoanAgreement.model_validate(b) for _, _, b in store.list_docs(LOAN)]


def get_pref(store, loan_id: str) -> Preference | None:
    hit = store.get_doc(PREF, loan_id)
    return Preference.model_validate(hit[1]) if hit else None


def _state(store, loan_id: str) -> dict:
    hit = store.get_doc(STATE, loan_id)
    base = {
        "declined": [],
        "responded": [],
        "sent": [],
        "history": [],
        "confirmations": [],
        "paid_claims": {},  # 응답 event_id → 그때의 약속·상환 버전 (S14-E2)
        "amount_conflicts": {},  # 금액 불일치 접수 키 → 접수 내용 (S12, 기록·차감 안 함)
    }
    return {**base, **(hit[1] if hit else {})}


def balance(loan: LoanAgreement) -> int | None:
    """증빙 확인된 원금 상환만 뺀 잔액. 원금을 모르면 None (추정하지 않음)."""
    return None if loan.principal is None else loan.principal - loan.confirmed_principal_paid()


def snapshot_hash(loan: LoanAgreement) -> str:
    """양측 확인 대상(조건 + 상환 기록)의 해시. 하나라도 바뀌면 옛 확인은 무효."""
    body = loan.model_dump(
        mode="json",
        include={"principal", "due_on", "interest", "installment_count", "repayments"},
    )
    body["terms_version"], body["repayment_version"] = loan.terms_version, loan.repayment_version
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def list_cases(store, loan_id: str | None = None) -> list[dict]:
    """판단 기록 (최근 것이 먼저). 각 항목 = {case, meta}."""
    rows = [b for _, _, b in store.list_docs(CASE)]
    rows = [r for r in rows if loan_id is None or r["case"]["loan_id"] == loan_id]
    return sorted(rows, key=lambda r: (r["case"]["created_at"], r["meta"]["seq"]), reverse=True)


def get_artifact(store, artifact_id: str) -> LoanArtifact:
    hit = store.get_doc(ART, artifact_id)
    if hit is None:
        raise LoanError(404, "not_found", f"결과물 없음: {artifact_id}")
    return LoanArtifact.model_validate(hit[1])


def repayment_progress(loan: LoanAgreement) -> dict[str, Any]:
    """화면 계약용 서버 계산 상환 요약 (확인된 상환만 수령액으로 센다).

    - confirmed_received_amount: 증빙 확인된 상환의 합계(원금+이자 배분 포함)
    - confirmed_principal_paid: 그중 원금으로 들어간 합 (잔액 계산에 쓰는 값)
    - pending_amount: 기록됐지만 아직 확인 전인 상환 합계 (잔액에 빼지 않음)
    - balance: 원금 − confirmed_principal_paid. 원금을 모르면 None
    - progress_pct: completed면 100. 그 외에는 원금과 확인된 원금 상환이 알려진 경우에만
      floor(원금 상환 / 원금 * 100). 원금을 모르면 None (0으로 채우지 않음)
    - next_check_on: 진행 중(active)이면 상환일(due_on), 끝났거나 멈춘 약속이면 None
    """
    bal = balance(loan)
    confirmed = [r for r in loan.repayments if r.status is RepaymentStatus.CONFIRMED]
    received = sum(r.amount for r in confirmed)
    principal_paid = loan.confirmed_principal_paid()
    pending = sum(r.amount for r in loan.repayments if r.status is RepaymentStatus.PENDING)
    if loan.status is LoanStatus.COMPLETED:
        pct: int | None = 100
    elif loan.principal is not None and loan.principal > 0:
        pct = min(100, (principal_paid * 100) // loan.principal)
    else:
        pct = None
    return {
        "principal": loan.principal,
        "confirmed_received_amount": received,
        "confirmed_principal_paid": principal_paid,
        "pending_amount": pending,
        "balance": bal,
        "progress_pct": pct,
        "next_check_on": (
            loan.due_on.isoformat() if loan.status is LoanStatus.ACTIVE and loan.due_on else None
        ),
    }


def _declined_cycle(store, loan: LoanAgreement) -> bool:
    """이번 기한 주기(약속·기한·조건 버전)를 '이번엔 안 보내기'로 거절했나 (UI-01)."""
    if loan.due_on is None:
        return False
    return _cycle(loan) in _state(store, loan.loan_id)["declined"]


def interest_total(store, loan: LoanAgreement) -> int | None:
    """받기로 한 이자 총액. 무이자면 0. 둘이 적은 금액 → 분할 계획 합계 순. 없으면 None (추정 금지).

    적은 금액은 그때의 원금·상환일·이자 조건에만 맞는다. 조건이 바뀌면 쓰지 않는다.
    """
    if loan.interest.kind is InterestKind.NONE_EXPLICIT:
        return 0
    if loan.interest.kind is not InterestKind.AGREED or None in (loan.principal, loan.due_on):
        return None
    hit = store.get_doc(INTEREST_TOTAL, loan.loan_id)
    if hit and hit[1]["basis"] == _interest_basis(loan):
        return hit[1]["amount"]
    if loan.installment_count is None:
        return None
    return installment_plan_for(store, loan.loan_id, loan=loan)["total_interest"]


def _interest_basis(loan: LoanAgreement) -> dict:
    keep = {"principal", "due_on", "interest", "installment_count"}
    return loan.model_dump(mode="json", include=keep)


def _interest_paid(loan: LoanAgreement) -> int:
    return sum(
        r.interest_applied or 0 for r in loan.repayments if r.status is RepaymentStatus.CONFIRMED
    )


def interest_left(store, loan: LoanAgreement) -> int | None:
    """아직 받지 않은 이자. 총액을 모르면 None."""
    total = interest_total(store, loan)
    return None if total is None else total - _interest_paid(loan)


def set_interest_total(store, loan_id: str, amount: int, expected: int) -> dict:
    """둘이 정한 이자 총액을 적는다. 받을 돈이 달라지면 조건 버전을 올려 옛 확인을 무효로 한다."""
    with store.lock:
        loan = get_loan(store, loan_id)
        if expected != loan.terms_version:
            raise LoanError(409, "stale", "약속 조건이 그새 바뀌었어요. 새로고침해 주세요")
        if loan.status is LoanStatus.COMPLETED:
            raise LoanError(409, "completed", "완료된 약속은 바꿀 수 없어요")
        if loan.interest.kind is not InterestKind.AGREED or None in (loan.principal, loan.due_on):
            raise LoanError(422, "invalid_terms", "금액·상환일·이자율을 먼저 정해 주세요")
        if amount < _interest_paid(loan):
            raise LoanError(422, "invalid_terms", "이미 기록한 이자보다 적게 정할 수 없어요")
        if amount != interest_total(store, loan):
            store.put_doc(
                INTEREST_TOTAL, loan_id, {"basis": _interest_basis(loan), "amount": amount}
            )
            if loan.status is LoanStatus.ACTIVE:
                _invalidate_open(store, loan_id)
                loan = loan.model_copy(update={"terms_version": loan.terms_version + 1})
                _save_loan(store, loan)
        return view(store, loan)


def view(store, loan: LoanAgreement) -> dict:
    from app.p0b.preferences_ext import get_relation

    pref = get_pref(store, loan.loan_id)
    rel = get_relation(store, loan.loan_id)
    return {
        "loan": _j(loan),
        "balance": balance(loan),
        "repayment_progress": repayment_progress(loan),
        "repayment_snapshot": {
            "version": loan.repayment_version,
            "hash": snapshot_hash(loan),
        },
        "preference": _pref_view(pref),
        # 이자 총액과 남은 이자 (F05-03). 정해지지 않았으면 None
        "interest_total": interest_total(store, loan),
        "interest_remaining": interest_left(store, loan),
        # 이번 기한 주기를 거절했으면 홈 활성 카드에서 빠진다 (기록·선호는 그대로)
        "deadline_declined": _declined_cycle(store, loan),
        # 사용자가 고른 관계만. 고르지 않았거나 미확인·기타면 None (추측하지 않는다)
        "relation_label": rel["label"] if rel["relation_known"] else None,
    }


def _pref_view(p: Preference | None) -> dict:
    if p is None or p.confirmed_at is None or p.reminder_enabled is None:
        reminder = None  # 미설정
    elif p.reminder_enabled is True:
        reminder = f"d{p.reminder_days}"
    else:
        reminder = "off"
    return {
        "reminder": reminder,
        "tone": p.tone if p else None,
        "goal": p.goal if p and p.confirmed_at else None,
        "version": p.version if p else 0,
    }


_KEEP = object()


def _goal_pref(store, loan_id: str) -> dict:
    """사용자가 직접 고른(확인된) 약속 목표만 판단에 넘긴다. 추론한 목표는 없다."""
    p = get_pref(store, loan_id)
    if p is None or p.goal is None or p.confirmed_at is None:
        return {}
    return {"preference": {"goal": str(p.goal), "confirmed": True}}


# ---------------- 쓰기 도우미 ----------------
def _save_loan(store, loan: LoanAgreement) -> None:
    store.put_doc(LOAN, loan.loan_id, _j(loan))


def _next_seq(store) -> int:
    hit = store.get_doc(STATE, "_seq")
    n = (hit[1]["n"] if hit else 0) + 1
    store.put_doc(STATE, "_seq", {"n": n})
    return n


def _decide(
    store, loan: LoanAgreement, plan: Plan, kind: str, *, meta: dict | None = None, artifact=None
) -> dict:
    """판단 하나를 사건으로 남긴다. SILENT도 기록은 남긴다 (알림·카드는 0)."""
    reason = LoanReasonCode(plan.reason)
    case_id = new_id("loancase")
    decision = Decision(plan.decision)
    case = LoanCase(
        case_id=case_id,
        event_id=(meta or {}).get("event_id") or case_id,
        loan_id=loan.loan_id,
        decision=decision,
        reasons=[reason],
        summary=SUMMARY.get(
            reason, {"SILENT": "새로 할 일은 없어요"}.get(plan.decision, "확인해 주세요")
        ),
        checklist=list(plan.checklist),
        artifact_ids=[artifact.artifact_id] if artifact is not None else [],
        created_at=now(),
    )
    if artifact is not None:
        store.put_doc(
            ART, artifact.artifact_id, _j(artifact.model_copy(update={"case_id": case_id}))
        )
    row = {
        "case": _j(case),
        "meta": {
            "seq": _next_seq(store),
            "kind": kind,
            "terms_version": loan.terms_version,
            "due_on": loan.due_on.isoformat() if loan.due_on else None,
            "recommendation": plan.recommendation,
            "options": list(plan.options),
            "tone_reason": plan.tone_reason,
            "invalidated": False,
            **(meta or {}),
        },
    }
    if plan.invalidate_previous:
        _invalidate_open(store, loan.loan_id)
    store.put_doc(CASE, case_id, row)
    store.record(RecordKind.DECIDED, f"[차용 {plan.decision}] {case.summary}", case_id=case_id)
    return row


def _invalidate_open(store, loan_id: str) -> None:
    """대기 중 결과물과 이전 판단을 무효로 (정정·증빙 취소·조건 변경)."""
    for aid, _, body in store.list_docs(ART):
        if body["loan_id"] == loan_id and body["status"] == DraftStatus.PENDING_APPROVAL:
            store.put_doc(ART, aid, {**body, "status": DraftStatus.INVALIDATED})
    for cid, _, row in store.list_docs(CASE):
        if row["case"]["loan_id"] == loan_id and not row["meta"]["invalidated"]:
            store.put_doc(CASE, cid, {**row, "meta": {**row["meta"], "invalidated": True}})


def _facts(loan: LoanAgreement, kind: str, **extra) -> dict:
    return {
        "owner_id": OWNER,
        "authorized_owner_id": OWNER,
        "agreement_id": loan.loan_id,
        "kind": kind,
        "principal": loan.principal,
        "due_on": loan.due_on.isoformat() if loan.due_on else None,
        "terms_version": loan.terms_version,
        "interest_kind": str(loan.interest.kind),
        "interest_basis": loan.interest.basis_ref,
        "completed": loan.status is LoanStatus.COMPLETED,
        "inactive": loan.status is LoanStatus.CANCELLED,
        **extra,
    }


# ---------------- 조건 등록·변경 (S10·S11·S12) ----------------
def _interest(kind: str | None, basis: str | None, rate: float | None) -> InterestTerms:
    try:
        return InterestTerms(
            kind=InterestKind(kind or "unknown"), basis_ref=basis, annual_rate_pct=rate
        )
    except ValueError as e:
        raise LoanError(422, "invalid_terms", str(e)) from None


def _terms_plan(loan: LoanAgreement) -> Plan:
    plan = evaluate(_facts(loan, "loan_message"))  # 송금 미확인 HOLD는 정책 밖이라 설명 대상 아님
    if plan.decision == "ACTION" and loan.funded_status is not FundedStatus.CONFIRMED:
        # 송금 여부를 모르면 약속은 저장하되 완료 판단에서 막힌다 (임의 확정 금지, S10)
        return Plan("HOLD", "missing_terms", ("돈을 실제로 보냈는지 확인해 주세요.",))
    return plan


def create_loan(store, req: dict) -> dict:
    loan_id = new_id("loan")
    with store.lock:
        loan = LoanAgreement(
            loan_id=loan_id,
            owner_id=OWNER,
            role=LoanRole(req.get("role") or "lender"),
            counterparty_ref=req.get("counterparty_ref") or "상대 B",
            principal=req.get("principal"),
            due_on=req.get("due_on"),
            interest=_interest(
                req.get("interest_kind"), req.get("interest_basis"), req.get("annual_rate_pct")
            ),
            installment_count=req.get("installment_count"),
            funded_status=FundedStatus.CONFIRMED if req.get("funded") else FundedStatus.UNKNOWN,
            terms_version=1,
            source_refs=list(req.get("source_refs") or []),
        )
        plan = _terms_plan(loan)
        if plan.decision == "ACTION":
            loan = loan.model_copy(update={"status": LoanStatus.ACTIVE})
        _save_loan(store, loan)
        row = _decide(store, loan, plan, "terms")
    return {**view(store, loan), "case": row}


def update_terms(store, loan_id: str, req: dict) -> dict:
    """빈 조건 채우기, 또는 양측이 합의한 변경 반영. 기대 terms_version이 다르면 409."""
    with store.lock:
        loan = get_loan(store, loan_id)
        if req.get("expected_terms_version") != loan.terms_version:
            raise LoanError(409, "stale", "약속 조건이 그새 바뀌었어요. 새로고침해 주세요")
        if loan.status is LoanStatus.COMPLETED:
            raise LoanError(409, "completed", "완료된 약속은 바꿀 수 없어요")
        upd: dict[str, Any] = {}
        for key in ("principal", "due_on"):
            if key in req and req[key] is not None:
                upd[key] = req[key]
        if "installment_count" in req:
            # None = 분할 취소(한 번에 갚기). 2~120 범위는 모델이 검사한다
            upd["installment_count"] = req["installment_count"]
        if req.get("interest_kind") is not None:
            upd["interest"] = _interest(
                req["interest_kind"], req.get("interest_basis"), req.get("annual_rate_pct")
            )
        if req.get("funded") is not None:
            upd["funded_status"] = FundedStatus.CONFIRMED if req["funded"] else FundedStatus.UNKNOWN
        changed = any(getattr(loan, k) != v for k, v in upd.items())
        if not changed:
            raise LoanError(422, "no_change", "바뀐 조건이 없어요")
        # 이미 확인한 상환과 어긋나는 조건으로는 바꾸지 않는다 (잔액이 0보다 작아지는 일 방지)
        paid = loan.confirmed_principal_paid()
        if "principal" in upd and upd["principal"] < paid:
            raise LoanError(
                422, "invalid_terms", f"이미 갚은 원금 {paid:,}원보다 적게 바꿀 수 없어요"
            )
        if (
            "interest" in upd
            and upd["interest"].kind is not InterestKind.AGREED
            and _interest_paid(loan)
        ):
            raise LoanError(
                422, "invalid_terms", "이자로 기록한 상환이 있어요. 그 기록을 먼저 취소해 주세요"
            )
        was_active = loan.status is LoanStatus.ACTIVE
        if was_active:
            upd["terms_version"] = loan.terms_version + 1  # 알림·확인은 새 버전 기준으로 다시
            _invalidate_open(store, loan_id)
        loan = LoanAgreement.model_validate({**_j(loan), **_jsonable(upd)})
        plan = _terms_plan(loan)
        status = LoanStatus.ACTIVE if plan.decision == "ACTION" else LoanStatus.PENDING_REVIEW
        loan = loan.model_copy(update={"status": status})
        _save_loan(store, loan)
        row = _decide(store, loan, plan, "terms")
    return {**view(store, loan), "case": row}


def _jsonable(upd: dict) -> dict:
    return {
        k: (_j(v) if hasattr(v, "model_dump") else v.isoformat() if isinstance(v, date) else v)
        for k, v in upd.items()
    }


# ---------------- 이자·분할 상환 (F05-03) ----------------


def _rot_won(value: Decimal) -> int:
    """원 단위 반올림(사사오입). 계산 규칙을 한 곳에 둔다."""
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _sub_months(day: date, months: int) -> date:
    """day에서 months개월 전 날짜. 그 달에 없는 날(31일)은 말일로 맞춘다."""
    total = day.year * 12 + (day.month - 1) - months
    year, month0 = divmod(total, 12)
    month = month0 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def _build_installment_plan(
    *,
    loan_id: str | None,
    principal: int,
    due_on: date,
    interest: InterestTerms,
    installment_count: int,
    paid_map: dict[int, str],
    as_of: date,
) -> dict[str, Any]:
    """결정형 분할 상환 계획. 추정·LLM 없이 원금과 약정 이율만으로 계산한다.

    - 원금: 원 단위까지 나누고, 나머지는 앞 회차에 1원씩 더한다 (합계 = 원금)
    - 만기일: 마지막 회차 = due_on, 앞 회차는 한 달 간격으로 뒤로 센다 (31일은 말일)
    - 무이자 명시: 회차 이자 0
    - 이자 약정: 회차 시작 시 남은 원금 × 연이율 ÷ 12 (월 단순, 원 단위 반올림)
    - 이자 미확정(unknown): 이자를 지어내지 않는다. 회차 이자·합계는 None, status=interest_unknown
    """
    interest_known = interest.kind is not InterestKind.UNKNOWN
    base, remainder = divmod(principal, installment_count)
    remaining = principal
    rows: list[dict[str, Any]] = []
    total_interest = 0
    for no in range(1, installment_count + 1):
        p = base + (1 if no <= remainder else 0)
        if interest.kind is InterestKind.NONE_EXPLICIT:
            i: int | None = 0
        elif interest.kind is InterestKind.AGREED and interest.annual_rate_pct is not None:
            i = _rot_won(
                Decimal(remaining) * Decimal(str(interest.annual_rate_pct)) / Decimal(1200)
            )
        else:
            i = None
        total = None if i is None else p + i
        if i is not None:
            total_interest += i
        after = remaining - p
        row_due = _sub_months(due_on, installment_count - no)
        paid_id = paid_map.get(no)
        rows.append(
            {
                "installment_no": no,
                "due_on": row_due.isoformat(),
                "principal": p,
                "interest": i,
                "total": total,
                "remaining_principal_after": after,
                "status": "paid" if paid_id else "unpaid",
                "repayment_id": paid_id,
            }
        )
        remaining = after
    paid_rows = [r for r in rows if r["status"] == "paid"]
    status = "ok" if interest_known else "interest_unknown"
    note = (
        "연이율 ÷ 12 × 그 회차 시작 시 남은 원금으로 계산했어요. "
        "실제 이자·수수료는 약속한 내용을 따라요"
        if interest.kind is InterestKind.AGREED
        else "무이자로 정한 약속이라 이자 없이 원금만 나눴어요"
        if interest.kind is InterestKind.NONE_EXPLICIT
        else "이자 약정 근거가 없어 이자 금액은 계산하지 않았어요. 원금만 나눈 금액이에요"
    )
    return {
        "loan_id": loan_id,
        "as_of": as_of.isoformat(),
        "status": status,
        "interest_kind": str(interest.kind),
        "annual_rate_pct": interest.annual_rate_pct,
        "installment_count": installment_count,
        "principal": principal,
        "rows": rows,
        "total_interest": total_interest if interest_known else None,
        "total_amount": (principal + total_interest) if interest_known else None,
        "paid_count": len(paid_rows),
        "paid_principal": sum(r["principal"] for r in paid_rows),
        "remaining_principal": principal - sum(r["principal"] for r in paid_rows),
        "basis": {
            "principal_split": "원금 ÷ 회차, 나머지는 앞 회차에 1원씩",
            "due_dates": "마지막 회차 = 상환일, 앞 회차는 한 달 간격",
            "interest_formula": (
                "round(회차 시작 남은 원금 × 연이율 ÷ 12)"
                if interest.kind is InterestKind.AGREED
                else None
            ),
        },
        "note": note,
    }


def preview_installment_plan(req: dict) -> dict:
    """저장하기 전 분할 상환 미리보기 (POST /api/loans/installment-plan)."""
    principal = req.get("principal")
    due_on = req.get("due_on")
    count = req.get("installment_count")
    if principal is None or principal <= 0:
        raise LoanError(422, "invalid_terms", "나눠 갚을 원금을 1원 이상으로 적어 주세요")
    if due_on is None:
        raise LoanError(422, "invalid_terms", "마지막 회차의 상환일을 골라 주세요")
    if count is None or count < 2 or count > 120:
        raise LoanError(422, "invalid_terms", "분할 상환 횟수는 2~120회예요")
    interest = _interest(
        req.get("interest_kind"), req.get("interest_basis"), req.get("annual_rate_pct")
    )
    return _build_installment_plan(
        loan_id=None,
        principal=int(principal),
        due_on=due_on,
        interest=interest,
        installment_count=int(count),
        paid_map={},
        as_of=now().date(),
    )


def installment_plan_for(
    store, loan_id: str, *, as_of: date | None = None, loan: LoanAgreement | None = None
) -> dict:
    """저장한 약속의 분할 상환 계획 + 기록된 회차 (GET /api/loans/{id}/installment-plan)."""
    loan = loan or get_loan(store, loan_id)  # 저장 전인 약속은 넘겨받은 값으로 계산한다
    if loan.installment_count is None:
        raise LoanError(422, "no_installment_plan", "분할 상환으로 정하지 않은 약속이에요")
    if loan.principal is None or loan.due_on is None:
        raise LoanError(422, "missing_terms", "금액과 상환일을 먼저 정해 주세요")
    paid_map = {
        r.installment_no: r.repayment_id
        for r in loan.repayments
        if r.status is RepaymentStatus.CONFIRMED and r.installment_no is not None
    }
    return _build_installment_plan(
        loan_id=loan.loan_id,
        principal=loan.principal,
        due_on=loan.due_on,
        interest=loan.interest,
        installment_count=loan.installment_count,
        paid_map=paid_map,
        as_of=as_of or now().date(),
    )


# ---------------- 알림 설정 (D-3 · D0 · 끔 · 미설정) ----------------
def set_preference(
    store,
    loan_id: str,
    reminder: str | None,
    tone: str | None,
    goal: Any = _KEEP,
    expected_version: int | None = None,
) -> dict:
    """reminder: 'd3' | 'd0' | 'off' | None(미설정). 기존 정책 그대로 (나경 12/18).

    goal: 'deadline_matters' | 'flexible' | None(목표 지움). 넘기지 않으면 기존 목표 유지.
    """
    if reminder not in ("d3", "d0", "off", None):
        raise LoanError(422, "invalid_preference", "알림은 d3·d0·off 중 하나예요")
    if goal is not _KEEP and goal not in ("deadline_matters", "flexible", None):
        raise LoanError(
            422, "invalid_preference", "차용 목표는 deadline_matters·flexible 중 하나예요"
        )
    with store.lock:
        get_loan(store, loan_id)
        old = get_pref(store, loan_id)
        current = old.version if old else 0
        if expected_version is not None and expected_version != current:
            # 다른 화면이 먼저 바꿨다. 덮어쓰지 않고 기존 선호를 그대로 둔다 (UI-02)
            raise LoanError(
                409,
                "version_conflict",
                "다른 화면에서 설정이 먼저 바뀌었어요. 새로 불러온 뒤 다시 저장해 주세요",
            )
        at = now()
        new_goal = (old.goal if old else None) if goal is _KEEP else (Goal(goal) if goal else None)
        pref = Preference(
            ref=AgreementRef(kind=AgreementKind.LOAN, ref_id=loan_id, owner_id=OWNER),
            version=(old.version + 1) if old else 1,
            reminder_enabled=None if reminder is None else reminder != "off",
            reminder_days=int(reminder[1]) if reminder in ("d3", "d0") else None,
            tone=Tone(tone) if tone else None,
            goal=new_goal,
            confirmed_at=at if (reminder is not None or new_goal is not None) else None,
            updated_at=at,
        )
        store.put_doc(PREF, loan_id, _j(pref))
    return _pref_view(pref)


# ---------------- 기한 점검 (DEADLINE_TICK, S14) ----------------
EVENTS = "events"


def _wave1_profile(store, pref: Preference | None):
    """Wave 1 PersonalProfile·이 약속 선호·확인된 기억을 판단 노드에 넘길 구조화 사실로 만든다."""
    from pydantic import ValidationError

    from app.personal import service as personal

    raw = personal.get_profile(store)
    pref_ref = pref.ref.ref_id if pref is not None else None
    prefs = []
    for item in raw.get("preferences") or []:
        ref = (item or {}).get("ref") or {}
        if ref.get("kind") == AgreementKind.LOAN and ref.get("ref_id") == pref_ref:
            continue
        prefs.append(item)
    if pref is not None:
        prefs.append(_j(pref))
    version = int(raw.get("profile_version") or 0)
    body = {
        "owner_id": OWNER,
        "profile_version": max(1, version),
        "display_name": raw.get("display_name"),
        "default_tone": raw.get("default_tone"),
        "quiet_hours": raw.get("quiet_hours"),
        "daily_notification_limit": raw.get("daily_notification_limit", 1),
        "preferences": prefs,
        "updated_at": raw.get("updated_at") or now().isoformat(),
    }
    try:
        profile = PersonalProfile.model_validate(body)
    except ValidationError:
        profile = PersonalProfile(
            owner_id=OWNER,
            profile_version=1,
            preferences=[pref] if pref is not None else [],
            updated_at=now(),
        )
    memories = [m for m in personal.active_memories(store) if m.confirmed_at is not None]
    # 저장된 프로필(version>=1)의 기본 말투는 사용자가 직접 고른 확인값으로 본다
    tone_confirmed = version >= 1 and profile.default_tone is not None
    return profile, memories, tone_confirmed, version


def _deadline_plan(
    ev, loan: LoanAgreement, profile: PersonalProfile, *, trace_metadata=None, **ctx
):
    """기한 판단 + 가드. 실행 실패·예산 초과는 HOLD로 승격하고 이유를 남긴다."""
    try:
        got = evaluate_deadline_graph(ev, loan, profile, trace_metadata=trace_metadata, **ctx)
        plan = Plan(**got) if isinstance(got, dict) else got
        judgment = {
            "engine": "deterministic_policy",
            "decision": plan.decision,
            "reason": plan.reason,
        }
        return plan, judgment
    except PermissionError:
        raise
    except Exception as e:  # 모델がない 정책 경로도 실패하면 요청서 없이 HOLD
        plan = Plan(
            "HOLD",
            "execution_failed",
            ("판단을 끝까지 확인하지 못했어요. 다시 시도해 주세요",),
        )
        judgment = {
            "engine": "policy_guard",
            "decision": "HOLD",
            "reason": "execution_failed",
            "failure": type(e).__name__,
        }
        return plan, judgment


def run_deadline_tick(
    store, as_of: datetime | None = None, replay_id: str | None = None
) -> tuple[list[Any], list[dict]]:
    """기한 이벤트를 만들고 Personal 기한 판단까지 한다 → (events, case rows).

    - 만든 EventEnvelope는 docs kind `events`에 영속 저장한다 (멱등: event_id 문서가 있으면 안 씀)
    - 판단 노드에는 Wave 1 PersonalProfile·확인된 기억·약속 선호를 구조화 사실로 넘긴다
    - 실행 실패·예산 초과는 HOLD(execution_failed)로 승격하고 판단 이유를 meta·기록에 남긴다
    """
    as_of = as_of or datetime.now(KST)
    if as_of.tzinfo is None:
        raise LoanError(422, "invalid_as_of", "as_of는 시간대가 있어야 해요")
    out: list[dict] = []
    created: list[Any] = []
    with store.lock:
        loans = list_loans(store)
        prefs = [p for p in (get_pref(store, x.loan_id) for x in loans) if p is not None]
        seen = {doc_id for doc_id, _, _ in store.list_docs(SEEN)}
        events = check_deadlines(
            loans, prefs, as_of, seen, lambda: _next_seq(store), replay_id=replay_id, now=now
        )
        by_id = {x.loan_id: x for x in loans}
        for ev in events:
            loan = by_id[ev.ref.ref_id]
            offset = int(ev.source_ref.rsplit("D-", 1)[1])
            pref = get_pref(store, loan.loan_id)
            profile, memories, tone_confirmed, profile_version = _wave1_profile(store, pref)
            st = _state(store, loan.loan_id)
            ctx = dict(
                authorized_owner_id=OWNER,
                declined_cycles=st["declined"],
                responded_cycles=st["responded"],
                sent_cycles=st["sent"],
                default_tone_confirmed=tone_confirmed,
                memories=memories,
            )
            if _paid_claim_pending(loan, st):
                # 상환일 당일(offset 0)에만 입금 확인으로 쓰인다 (deadline_facts가 날짜를 다시 확인)
                ctx.update(payment_check_required=True, paid_claim_pending=True)
            # LangGraph Personal 기한 판단 (#20). 반환은 Plan의 dict
            plan, judgment = _deadline_plan(
                ev,
                loan,
                profile,
                trace_metadata={
                    "agreement_id": loan.loan_id,
                    "profile_version": profile_version,
                    "preference_version": pref.version if pref is not None else 0,
                    "memory_count": len(memories),
                    "trigger": "deadline",
                },
                **ctx,
            )
            judgment.update(
                {
                    "profile_version": profile_version,
                    "preference_version": pref.version if pref is not None else 0,
                    "memory_ids": [m.memory_id for m in memories],
                    "checklist": list(plan.checklist),
                }
            )
            try:
                facts = deadline_facts(ev, loan, profile, **ctx)  # 설명(Deep Agents)이 다시 볼 사실
            except Exception as e:  # 위 사실 확인이 실패해도 가드가 만든 HOLD는 저장한다
                facts = {"error": type(e).__name__}
            artifact = (
                _reminder(loan, plan, offset, ev.sequence) if plan.decision == "ACTION" else None
            )
            meta = {
                "event_id": ev.event_id,
                "offset": offset,
                "as_of": as_of.isoformat(),
                "facts": facts,
                "personal": judgment,
            }
            row = _decide(
                store,
                loan,
                plan,
                "deadline",
                meta={**meta, "replay_id": replay_id},
                artifact=artifact,
            )
            store.record(
                RecordKind.DECIDED,
                f"[차용 판단 이유] {judgment['engine']} {plan.decision} {plan.reason}"
                f" (프로필 v{profile_version}, 기억 {len(memories)}개)",
                row["case"]["case_id"],
            )
            # 이벤트 장부(docs kind `events`)에 영속 저장 (멱등)
            if store.get_doc(EVENTS, ev.event_id) is None:
                store.put_doc(EVENTS, ev.event_id, ev.model_dump(mode="json"), expected_version=0)
            store.put_doc(
                SEEN, deadline_key(loan, offset, replay_id), {"case_id": row["case"]["case_id"]}
            )
            out.append(row)
            created.append(ev)
            # 같은 날 다시 점검해도 같은 이유의 SILENT 기록을 또 만들지 않게 표시
            done = _scan_key(loan, as_of, plan.reason, replay_id)
            store.put_doc(SEEN, done, {"case_id": row["case"]["case_id"]})
            seen.add(done)
        # 이번 점검에서 기한 이벤트가 없던 약속도 '왜 조용한지'를 SILENT로 남긴다 (카드·알림 0).
        # 같은 약속·이유·날짜는 한 번만 (주기 점검이 기록을 쌓지 않게)
        judged = {ev.ref.ref_id for ev in events}
        for loan in loans:
            if loan.loan_id in judged:
                continue
            reason = _scan_reason(store, loan, as_of)
            if reason is None:
                continue
            key = _scan_key(loan, as_of, reason, replay_id)
            if key in seen:
                continue
            row = _decide(
                store,
                loan,
                Plan("SILENT", reason),
                "deadline",
                meta={
                    "as_of": as_of.isoformat(),
                    "replay_id": replay_id,
                    "personal": {"engine": "deadline_scan", "decision": "SILENT", "reason": reason},
                },
            )
            store.put_doc(SEEN, key, {"case_id": row["case"]["case_id"]})
            seen.add(key)
            out.append(row)
    return created, out


def _scan_key(loan: LoanAgreement, as_of: datetime, reason: str, replay_id: str | None) -> str:
    day = as_of.astimezone(KST).date().isoformat()
    return f"{replay_key_prefix(replay_id)}scan|{loan.loan_id}|t{loan.terms_version}|{day}|{reason}"


def _scan_reason(store, loan: LoanAgreement, as_of: datetime) -> str | None:
    """기한 이벤트가 없는 약속이 조용한 이유 (S14-B·C·D 재생, S13-A 재생). 기록할 게 없으면 None."""
    if loan.status is LoanStatus.COMPLETED:
        return "already_completed"
    if loan.status is not LoanStatus.ACTIVE or loan.due_on is None:
        return None  # 조건 확인 전(이미 HOLD로 남김)·취소
    pref = get_pref(store, loan.loan_id)
    if pref is None or pref.reminder_enabled is not True:
        return "reminder_off"
    st, cyc = _state(store, loan.loan_id), _cycle(loan)
    if cyc in st["declined"]:
        return "declined_this_cycle"
    if cyc in st["responded"]:
        return "already_responded"
    if cyc in st["sent"]:
        return "duplicate_event"
    remaining = (loan.due_on - as_of.astimezone(KST).date()).days
    if remaining < 0:
        return "deadline_passed"
    if remaining in trigger_offsets(pref):
        return "duplicate_event"  # 이 시점은 이미 판단했다 (같은 중복 방지 키)
    return "not_deadline_yet"


def deadline_tick(store, as_of: datetime | None = None, replay_id: str | None = None) -> list[dict]:
    """#19 생성기로 지금 시점의 D-3·D0 이벤트를 만들고 Personal 기한 판단까지 한다.

    같은 키(사용자·약속·기한·조건 버전·D-n, 재생이면 재생 ID)는 한 번만. 화면 접속·시연 재생·
    스케줄러 tick이 호출한다. replay_id가 있으면 실제 점검과 키가 섞이지 않는다.
    """
    _, rows = run_deadline_tick(store, as_of, replay_id)
    return rows


def _reminder(loan: LoanAgreement, plan: Plan, offset: int, seq: int) -> LoanArtifact:
    """기한 안내 문구. 금액·날짜는 코드가 넣는다. 상대에게 자동 발송하지 않는다."""
    tone = next((k for k, v in TONES.items() if v == plan.recommendation), "plain")
    left = balance(loan) or 0
    day = f"{loan.due_on.month}월 {loan.due_on.day}일"
    when = "오늘" if offset == 0 else f"{day}({offset}일 뒤)"
    body = {
        "warm": f"잘 지내지? {when}이 이야기했던 날이라 가볍게 남겨. "
        f"남은 {left:,}원은 편할 때 알려 줘.",
        "plain": f"{day} 상환일 안내예요. 남은 금액은 {left:,}원이에요.",
        "coordinating": f"{when}이 상환일이야. 남은 {left:,}원, "
        "그날 괜찮을지 다른 날이 편할지 알려 줘.",
    }[tone]
    digest = hashlib.sha256(body.encode()).hexdigest()
    return LoanArtifact(
        artifact_id=new_id("loanart"),
        case_id="-",
        loan_id=loan.loan_id,
        kind=ArtifactKind.REMINDER,
        title=f"상환일 안내 (D-{offset})",
        body=body,
        version=1,
        snapshot=LoanSnapshot(
            terms_version=loan.terms_version,
            repayment_version=loan.repayment_version,
            latest_event_sequence=seq,
            artifact_hash=digest,
            recipient_ref=loan.counterparty_ref,
        ),
        created_at=now(),
    )


def _cycle(loan: LoanAgreement) -> list:
    return list(cycle_key(OWNER, loan.loan_id, loan.terms_version, loan.due_on.isoformat()))


def _add_cycle(store, loan: LoanAgreement, which: str) -> None:
    st = _state(store, loan.loan_id)
    if _cycle(loan) not in st[which]:
        st[which].append(_cycle(loan))
        store.put_doc(STATE, loan.loan_id, st)


# ---------------- 결과물 승인·거절 (S14-C) ----------------
def approve_artifact(store, artifact_id: str) -> dict:
    """모의 발송함에 1건. 여러 번 눌러도 1건 (S14-C1). 약속이 바뀌었으면 409."""
    with store.lock:
        art = get_artifact(store, artifact_id)
        hit = store.get_doc(OUTBOX, artifact_id)
        if hit is not None:
            return hit[1]
        if art.status is not DraftStatus.PENDING_APPROVAL:
            raise LoanError(409, "not_pending", f"이미 처리된 결과물이에요 ({art.status})")
        loan = get_loan(store, art.loan_id)
        snap = art.snapshot
        if (snap.terms_version, snap.repayment_version) != (
            loan.terms_version,
            loan.repayment_version,
        ) or loan.status is not LoanStatus.ACTIVE:
            store.put_doc(ART, artifact_id, {**_j(art), "status": DraftStatus.INVALIDATED})
            raise StaleLoan(409, "stale", "약속이 그새 바뀌어 이 문구는 무효가 됐어요")
        item = LoanOutboxItem(
            outbox_id=new_id("loanout"),
            artifact_id=artifact_id,
            recipient_ref=snap.recipient_ref or loan.counterparty_ref,
            saved_at=now(),
        )
        store.put_doc(OUTBOX, artifact_id, _j(item))
        store.put_doc(ART, artifact_id, {**_j(art), "status": DraftStatus.MOCK_SENT})
        _add_cycle(store, loan, "sent")
        store.record(
            RecordKind.MOCK_SENT,
            "[차용] 모의 발송함에 저장 (실제로는 보내지 않았어요)",
            art.case_id,
        )
    return _j(item)


def decline_artifact(store, artifact_id: str) -> dict:
    """이번 기한에는 보내지 않기 (S14-C2). 전역 알림 설정은 그대로."""
    with store.lock:
        art = get_artifact(store, artifact_id)
        if art.status is not DraftStatus.PENDING_APPROVAL:
            raise LoanError(409, "not_pending", f"이미 처리된 결과물이에요 ({art.status})")
        loan = get_loan(store, art.loan_id)
        store.put_doc(ART, artifact_id, {**_j(art), "status": DraftStatus.REJECTED})
        _add_cycle(store, loan, "declined")
        store.record(RecordKind.REJECTED, "[차용] 이번 기한에는 보내지 않기로 했어요", art.case_id)
    return {"artifact_id": artifact_id, "status": DraftStatus.REJECTED}


def list_outbox(store) -> list[dict]:
    return [b for _, _, b in store.list_docs(OUTBOX)]


# ---------------- 상대 응답 (모의 B, S14-D · S15) ----------------
def respond(store, loan_id: str, req: dict) -> dict:
    choice = ResponseChoice(req["choice"])
    proposed = req.get("proposed_due_on")
    if (choice is ResponseChoice.RESCHEDULE) != (proposed is not None):
        raise LoanError(422, "invalid_response", "날짜 조정 응답에만 제안 날짜를 넣어요")
    with store.lock:
        loan = get_loan(store, loan_id)
        st = _state(store, loan_id)
        facts_v = {"choice": str(choice), "proposed_due_on": proposed and str(proposed)}
        raw = req.get("text") or json.dumps(facts_v, sort_keys=True)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        occurred = req.get("occurred_at") or now()
        ev = VerifiedEvent(
            owner_id=OWNER,
            agreement_id=loan_id,
            kind="loan_response",
            terms_version=loan.terms_version,
            replay_id=req.get("replay_id"),
            event_id=f"resp-{digest[:16]}",
            payload_hash=digest,
            occurred_at=occurred.isoformat() if isinstance(occurred, datetime) else str(occurred),
            verified_facts=facts_v,
        )
        history = [VerifiedEvent(**h) for h in st["history"]]
        try:
            flags = derive_history_flags(ev, history, authorized_owner_id=OWNER)
        except ValueError as e:
            raise LoanError(422, "invalid_event", str(e)) from None
        corrects = req.get("corrects_event_id")
        if corrects is not None:
            if not any(h.event_id == corrects for h in history):
                raise LoanError(404, "not_found", f"정정할 응답 없음: {corrects}")
            flags = {k: v for k, v in flags.items() if k != "older_than_latest"}
            flags["correction_verified"] = True
        facts = _facts(
            loan, "loan_response", choice=str(choice), **flags, **_goal_pref(store, loan_id)
        )
        plan = evaluate(facts)
        if not flags.get("exact_duplicate"):
            st["history"].append(ev.__dict__)
            if choice is ResponseChoice.PAID_CLAIM:
                st["paid_claims"][ev.event_id] = {
                    "terms_version": loan.terms_version,
                    "repayment_version": loan.repayment_version,
                }
            if plan.reason == "already_responded" and loan.due_on:
                if _cycle(loan) not in st["responded"]:
                    st["responded"].append(_cycle(loan))
            store.put_doc(STATE, loan_id, st)
        row = _decide(store, loan, plan, "response", meta={"event_id": ev.event_id, "facts": facts})
    return row


def submit_message(store, loan_id: str, req: dict) -> dict:
    """차용 대화 한 마디 (LOAN_MESSAGE). 응답과 같은 기록·중복·정정 경로로 판단한다.

    원문에서 뽑는 사실은 상환일 변경 요청과 제안 날짜뿐이다(app.loans.message).
    원장은 바뀌지 않는다.
    """
    from app.loans.message import extract

    with store.lock:
        loan = get_loan(store, loan_id)
        if req.get("matching_uncertain"):
            # 어느 약속의 대화인지 매칭이 불확실: 원장·이력·초안은 바꾸지 않고 HOLD로 확인받는다.
            facts = _facts(
                loan, "loan_message", matching_uncertain=True, **_goal_pref(store, loan_id)
            )
            plan = evaluate(facts)
            return _decide(store, loan, plan, "message", meta={"matching_uncertain": True})
        st = _state(store, loan_id)
        occurred = req.get("occurred_at") or now()
        if not isinstance(occurred, datetime):
            occurred = datetime.fromisoformat(str(occurred))
        facts_v = extract(req["text"], occurred)
        digest = hashlib.sha256(req["text"].strip().encode()).hexdigest()
        ev = VerifiedEvent(
            owner_id=OWNER,
            agreement_id=loan_id,
            kind="loan_message",
            terms_version=loan.terms_version,
            replay_id=req.get("replay_id"),
            event_id=f"msg-{digest[:16]}",
            payload_hash=digest,
            occurred_at=occurred.isoformat(),
            verified_facts=facts_v
            if facts_v["intent"] == "reschedule"
            else {**facts_v, "text": digest[:16]},
        )
        history = [VerifiedEvent(**h) for h in st["history"]]
        try:
            flags = derive_history_flags(ev, history, authorized_owner_id=OWNER)
        except ValueError as e:
            raise LoanError(422, "invalid_event", str(e)) from None
        corrects = req.get("corrects_event_id")
        if corrects is not None:
            if not any(h.event_id == corrects and h.kind == "loan_message" for h in history):
                raise LoanError(404, "not_found", f"정정할 대화 없음: {corrects}")
            flags = {k: v for k, v in flags.items() if k != "older_than_latest"}
            flags["correction_verified"] = True
        extra = {"reschedule_requested": True} if facts_v["intent"] == "reschedule" else {}
        facts = _facts(loan, "loan_message", **extra, **flags, **_goal_pref(store, loan_id))
        plan = evaluate(facts)
        if not flags.get("exact_duplicate"):
            st["history"].append(ev.__dict__)
            store.put_doc(STATE, loan_id, st)
        meta = {"event_id": ev.event_id, "extracted": facts_v, "facts": facts}
        if corrects is not None:
            updated = _update_corrected_case(store, loan, corrects, plan, meta)
            if updated is not None:
                return updated
        row = _decide(store, loan, plan, "message", meta=meta)
    return row


def _update_corrected_case(store, loan: LoanAgreement, corrects: str, plan: Plan, meta: dict):
    """정정: 앞 대화로 만든 카드를 새 내용으로 고친다(새 카드를 하나 더 만들지 않음).

    그 카드의 대기 중 결과물만 무효로 하고, 이전 내용은 revisions에 남긴다.
    같은 약속의 다른 카드(기한 알림 등)는 건드리지 않는다.
    """
    target = None
    for cid, _, row in store.list_docs(CASE):
        if (
            row["case"]["loan_id"] == loan.loan_id
            and row["meta"].get("event_id") == corrects
            and not row["meta"].get("invalidated")
        ):
            target = (cid, row)
    if target is None:
        return None
    cid, row = target
    for aid in row["case"]["artifact_ids"]:
        art = store.get_doc(ART, aid)
        if art is not None:
            _, body = art
            if body["status"] == DraftStatus.PENDING_APPROVAL:
                store.put_doc(ART, aid, {**body, "status": DraftStatus.INVALIDATED})
    reason = LoanReasonCode(plan.reason)
    revision = {k: row["case"][k] for k in ("decision", "reasons", "summary")}
    case = {
        **row["case"],
        "decision": str(Decision(plan.decision)),
        "reasons": [str(reason)],
        "summary": SUMMARY.get(reason, row["case"]["summary"]),
        "checklist": list(plan.checklist),
        "artifact_ids": [],
    }
    new_meta = {
        **row["meta"],
        **meta,
        "recommendation": plan.recommendation,
        "options": list(plan.options),
        "revisions": [*row["meta"].get("revisions", []), revision],
    }
    updated = {"case": case, "meta": new_meta}
    store.put_doc(CASE, cid, updated)
    store.record(
        RecordKind.DECIDED, f"[차용 {plan.decision}] 정정 반영: {case['summary']}", case_id=cid
    )
    return updated


def _paid_claim_pending(loan: LoanAgreement, st: dict) -> bool:
    """가장 최근 응답이 증빙 없는 '갚았다'이고, 그 뒤로 상환 기록·약속 변경이 없는가 (S14-E2).

    증빙을 등록하거나(상환 버전 증가) 조건을 바꾸면(약속 버전 증가)
    옛 주장으로 계속 HOLD하지 않는다.
    """
    if loan.status is not LoanStatus.ACTIVE:
        return False
    latest = next(
        (h for h in reversed(st["history"]) if h.get("terms_version") == loan.terms_version),
        None,
    )
    if latest is None:
        return False
    claim = st["paid_claims"].get(latest.get("event_id"))
    return (
        claim is not None
        and claim["terms_version"] == loan.terms_version
        and claim["repayment_version"] == loan.repayment_version
    )


# ---------------- 상환·양측 확인 (S12 · S13) ----------------
def _repayment_plan(store, loan: LoanAgreement, previously_completed: bool) -> Plan:
    confirmations = [
        LoanConfirmation.model_validate(c) for c in _state(store, loan.loan_id)["confirmations"]
    ]
    interest = interest_left(store, loan)
    return evaluate_repayment_snapshot(
        loan,
        confirmations,
        authorized_owner_id=OWNER,
        target_hash=snapshot_hash(loan),
        verified_interest_balance=interest,
        previously_completed=previously_completed,
    )


def _emit_balance_done(store, result: dict) -> None:
    """잔액을 실제로 다시 계산했을 때만 SSE balance.done을 남긴다 (UI-12)."""
    case_id = ((result.get("case") or {}).get("case") or {}).get("case_id")
    if not case_id:
        return
    bal = result.get("balance")
    # 이자가 있는 약속의 balance는 원금만이라 '남은 금액'이라고 하지 않는다
    agreed = result["loan"]["interest"]["kind"] == InterestKind.AGREED
    name = "남은 원금" if agreed else "남은 금액"
    detail = f"{name} {bal:,}원" if isinstance(bal, int) else ""
    store.emit(case_id, ProgressStep.BALANCE_DONE, detail)


def _apply_repayment_plan(store, loan: LoanAgreement, plan: Plan, kind: str) -> dict:
    if plan.reason == "fully_repaid":
        loan = loan.model_copy(update={"status": LoanStatus.COMPLETED})
        LoanAgreement.model_validate(_j(loan))  # 완료 최소 조건 다시 확인
    elif loan.status is LoanStatus.COMPLETED and plan.invalidate_previous:
        loan = loan.model_copy(update={"status": LoanStatus.ACTIVE})  # 완료 표시 무효 (S13-B3)
    _save_loan(store, loan)
    return {**view(store, loan), "case": _decide(store, loan, plan, kind)}


def add_repayment(store, loan_id: str, req: dict) -> dict:
    """증빙이 있는 상환 기록. 증빙 없는 '갚았다'는 상대 응답(paid_claim)으로 HOLD."""
    with store.lock:
        loan = get_loan(store, loan_id)
        if loan.status is not LoanStatus.ACTIVE:
            raise LoanError(409, "not_active", "진행 중인 약속에만 상환을 기록해요")
        amount = req["amount"]
        p, i = req.get("principal_applied"), req.get("interest_applied")
        if p is None and i is None and loan.interest.kind is InterestKind.NONE_EXPLICIT:
            p, i = amount, 0  # 무이자 명시면 전액 원금
        if p is not None and i is not None and p + i != amount:
            return _amount_conflict(store, loan, req, p, i)
        rest = interest_left(store, loan)
        if i and rest is not None and i > rest:
            raise LoanError(
                422,
                "interest_overpaid",
                f"남은 이자 {max(rest, 0):,}원보다 많은 금액은 이자로 기록할 수 없어요. "
                "이자 총액이 달라졌으면 먼저 고쳐 주세요",
            )
        installment_no = req.get("installment_no")
        if installment_no is not None:
            in_range = loan.installment_count is not None and (
                1 <= installment_no <= loan.installment_count
            )
            if not in_range:
                raise LoanError(
                    422,
                    "invalid_installment_no",
                    f"분할 회차는 1~{loan.installment_count or 0} 사이예요",
                )
            if any(
                r.status is RepaymentStatus.CONFIRMED and r.installment_no == installment_no
                for r in loan.repayments
            ):
                raise LoanError(
                    409, "duplicate_installment", f"{installment_no}회차는 이미 기록돼 있어요"
                )
        # 같은 날·같은 금액·같은 증빙이면 같은 입금을 두 번 적은 것으로 본다 (QA-P1-02)
        if any(
            r.status is RepaymentStatus.CONFIRMED
            and r.amount == amount
            and str(r.on) == str(req["on"])
            and r.evidence_ref == req["evidence_ref"]
            for r in loan.repayments
        ):
            raise LoanError(
                409, "duplicate_repayment", "같은 날·같은 금액·같은 증빙의 상환이 이미 있어요"
            )
        left = balance(loan)
        if p is not None and left is not None and p > left:
            raise LoanError(
                422, "overpaid", f"남은 원금 {left:,}원보다 많은 금액은 원금으로 기록할 수 없어요"
            )
        try:
            row = Repayment(
                repayment_id=new_id("repay"),
                amount=amount,
                on=req["on"],
                evidence_ref=req["evidence_ref"],
                principal_applied=p,
                interest_applied=i,
                installment_no=installment_no,
                status=RepaymentStatus.CONFIRMED,
            )
        except ValueError as e:
            raise LoanError(422, "invalid_repayment", str(e)) from None
        loan = loan.model_copy(
            update={
                "repayments": [*loan.repayments, row],
                "repayment_version": loan.repayment_version + 1,
            }
        )
        plan = _repayment_plan(store, loan, previously_completed=False)
        result = _apply_repayment_plan(store, loan, plan, "repayment")
        _emit_balance_done(store, result)
        return result


def _amount_conflict(store, loan: LoanAgreement, req: dict, p: int, i: int) -> dict:
    """상환액과 원금·이자 배분이 다르면 어느 쪽이 맞는지 추측하지 않는다 (S12).

    상환 기록·잔액·원금·이자는 그대로 두고 HOLD evidence_conflict로 확인을 받는다.
    요청서·발송은 만들지 않는다. 사용자가 금액을 고쳐 다시 기록해야 반영된다.
    같은 약속·상환 버전에서 같은 접수가 다시 오면 HOLD를 또 만들지 않는다 (중복 접수 방지).
    """
    amount = req["amount"]
    body = {
        "amount": amount,
        "on": str(req["on"]),
        "evidence_ref": req["evidence_ref"],
        "principal_applied": p,
        "interest_applied": i,
    }
    raw = json.dumps([loan.terms_version, loan.repayment_version, body], sort_keys=True)
    key = hashlib.sha256(raw.encode()).hexdigest()[:16]
    st = _state(store, loan.loan_id)
    if key in st["amount_conflicts"]:
        plan = Plan("SILENT", "duplicate_event")
    else:
        st["amount_conflicts"][key] = body
        store.put_doc(STATE, loan.loan_id, st)
        plan = Plan(
            "HOLD",
            "evidence_conflict",
            (
                f"상환액 {amount:,}원과 원금·이자 배분 합계 {p + i:,}원이 달라요.",
                "입금 내역을 확인하고 금액을 고쳐 다시 기록해 주세요.",
            ),
        )
    case = _decide(store, loan, plan, "repayment", meta={"amount_conflict": key})
    return {**view(store, loan), "case": case}


def revoke_repayment(store, loan_id: str, repayment_id: str) -> dict:
    """증빙 취소. 완료였다면 완료 표시를 무효로 하고 이력은 남긴다 (S13-B3)."""
    with store.lock:
        loan = get_loan(store, loan_id)
        if not any(r.repayment_id == repayment_id for r in loan.repayments):
            raise LoanError(404, "not_found", f"상환 기록 없음: {repayment_id}")
        if any(
            r.repayment_id == repayment_id and r.status is RepaymentStatus.REVERSED
            for r in loan.repayments
        ):
            raise LoanError(409, "already_revoked", "이미 취소한 상환 기록이에요")
        rows = [
            r.model_copy(update={"status": RepaymentStatus.REVERSED})
            if r.repayment_id == repayment_id
            else r
            for r in loan.repayments
        ]
        was_completed = loan.status is LoanStatus.COMPLETED
        loan = LoanAgreement.model_validate(
            {
                **_j(loan),
                "repayments": [_j(r) for r in rows],
                "repayment_version": loan.repayment_version + 1,
                "status": LoanStatus.ACTIVE,
            }
        )
        plan = _repayment_plan(store, loan, previously_completed=was_completed)
        if was_completed and plan.decision != "HOLD":
            plan = Plan(
                "HOLD",
                "evidence_conflict",
                ("취소된 증빙을 다시 확인해 주세요.",),
                invalidate_previous=True,
            )
        result = _apply_repayment_plan(store, loan, plan, "repayment")
        _emit_balance_done(store, result)
        return result


def confirm(store, loan_id: str, req: dict) -> dict:
    """한쪽 확인 기록. 화면이 본 버전·해시를 그대로 보낸다. 다르면 확인으로 세지 않는다 (S13)."""
    with store.lock:
        loan = get_loan(store, loan_id)
        if loan.status is LoanStatus.COMPLETED:
            plan = Plan("SILENT", "already_completed")
            return {**view(store, loan), "case": _decide(store, loan, plan, "confirmation")}
        if loan.repayment_version < 1:
            raise LoanError(409, "nothing_to_confirm", "확인할 상환 기록이 없어요")
        row = LoanConfirmation(
            confirmation_id=new_id("conf"),
            loan_id=loan_id,
            target_kind=ConfirmTargetKind.REPAYMENT,
            target_id=loan_id,
            target_version=req["target_version"],
            target_hash=req["target_hash"],
            actor_role=ActorRole(req["actor_role"]),
            choice=ConfirmChoice(req.get("choice") or "confirm"),
            confirmed_at=now(),
        )
        st = _state(store, loan_id)
        st["confirmations"].append(_j(row))
        store.put_doc(STATE, loan_id, st)
        plan = _repayment_plan(store, loan, previously_completed=False)
        return _apply_repayment_plan(store, loan, plan, "confirmation")
