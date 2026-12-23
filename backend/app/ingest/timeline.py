"""사람별 누적 타임라인 — 같은 사람(sender_name)의 돈 얘기를 차곡차곡 쌓는다.

흐름 예(김민수):
  차용 후보 → 기한 업데이트 → 부분 상환·잔액 → 재요청 미상환 경고

여기서 하는 일은 기록과 상태 업데이트뿐이다. 답장·송금·이체 같은 외부 동작은 절대 하지 않는다.
필요한 후속 동작은 ``requires_approval=True`` · ``auto_executed=False`` · ``follow_up.status =
"awaiting_approval"`` 으로 표시만 남기고, 실제 실행은 사용자가 승인한 뒤 별도 경로에서 한다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.approval.store import KST, new_id

# 분류 의도 → 타임라인 항목 종류
ENTRY_LOAN_CANDIDATE = "loan_candidate"
ENTRY_LOAN_DUE_UPDATE = "loan_due_update"
ENTRY_LOAN_REPAYMENT = "loan_repayment"
ENTRY_LOAN_REASK_WARNING = "loan_reask_warning"

ENTRY_LABELS = {
    ENTRY_LOAN_CANDIDATE: "차용 후보",
    ENTRY_LOAN_DUE_UPDATE: "기한 업데이트",
    ENTRY_LOAN_REPAYMENT: "상환",
    ENTRY_LOAN_REASK_WARNING: "미상환 경고",
    "pass_payment": "이용권 결제 후보",
    "refund_closure": "환불·폐업 신호",
}


def _won(amount: int | None) -> str:
    return "금액 미확인" if amount is None else f"{amount:,}원"


def _open_loan(loan: dict[str, Any] | None) -> bool:
    """아직 갚지 않은 차용 건이 있는지. 금액을 모르는 후보도 열린 건으로 본다."""
    if not loan:
        return False
    if loan.get("status") == "repaid":
        return False
    balance = loan.get("balance")
    return balance is None or balance > 0


def new_timeline(
    *, owner_user_id: str | None, owner_session_id: str, sender_name: str, person_key: str, at: str
) -> dict[str, Any]:
    return {
        "timeline_id": new_id("tl-"),
        "owner_user_id": owner_user_id,
        "owner_session_id": owner_session_id,
        "sender_name": sender_name,
        "person_key": person_key,
        "created_at": at,
        "updated_at": at,
        "entries": [],
        "loan": None,
        "counts": {"total": 0, "pass_payment": 0, "refund_closure": 0, "loan": 0},
    }


def _entry(
    *,
    event_id: str,
    kind: str,
    category: str,
    summary: str,
    amount: int | None,
    balance_after: int | None,
    due_on: str | None,
    occurred_at: str,
    evidence: str,
    follow_up: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "entry_id": new_id("te-"),
        "event_id": event_id,
        "kind": kind,
        "label": ENTRY_LABELS.get(kind, kind),
        "category": category,
        "summary": summary,
        "amount": amount,
        "balance_after": balance_after,
        "due_on": due_on,
        "occurred_at": occurred_at,
        "evidence": evidence,
        # 기록·업데이트만 자동. 답장·송금은 사용자 승인 없이 실행하지 않는다.
        "requires_approval": True,
        "auto_executed": False,
        "follow_up": follow_up,
    }


def apply_event(
    timeline: dict[str, Any] | None,
    *,
    owner_user_id: str | None,
    owner_session_id: str,
    event_id: str,
    category: str,
    intent: str,
    sender_name: str,
    person_key: str,
    amount: int | None,
    due_on: str | None,
    vendor: str | None,
    occurred_at: datetime,
    evidence: str,
    now: datetime,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """이벤트 하나를 타임라인에 반영해 (새 타임라인, 방금 추가한 항목)을 돌려준다."""
    at = now.astimezone(KST).isoformat()
    occurred = occurred_at.astimezone(KST).isoformat()
    tl = (
        dict(timeline)
        if timeline is not None
        else new_timeline(
            owner_user_id=owner_user_id,
            owner_session_id=owner_session_id,
            sender_name=sender_name,
            person_key=person_key,
            at=at,
        )
    )
    tl["entries"] = list(tl.get("entries", []))
    tl["counts"] = dict(
        tl.get("counts") or {"total": 0, "pass_payment": 0, "refund_closure": 0, "loan": 0}
    )
    loan = dict(tl["loan"]) if tl.get("loan") else None
    follow_up: dict[str, str] | None = None

    if category == "loan":
        if intent == "loan_repayment":
            if loan is None:
                loan = {
                    "principal": None,
                    "repaid": 0,
                    "balance": None,
                    "due_on": None,
                    "status": "active",
                    "warning": False,
                }
            if amount is not None:
                loan["repaid"] = int(loan.get("repaid") or 0) + amount
            if loan.get("principal") is not None:
                loan["balance"] = max(int(loan["principal"]) - int(loan.get("repaid") or 0), 0)
                loan["status"] = "repaid" if loan["balance"] == 0 else "active"
                if loan["balance"] == 0:
                    loan["warning"] = False
            else:
                loan["balance"] = None
                loan["status"] = "active"
            if amount is None:
                summary = "상환 기록 · 금액 미확인"
            elif loan.get("balance") is not None and loan["balance"] == 0:
                summary = f"{_won(amount)} 상환 · 다 갚았어요"
            elif loan.get("balance") is not None:
                summary = f"{_won(amount)} 상환 · 잔액 {_won(loan['balance'])}"
            else:
                summary = f"{_won(amount)} 상환 · 남은 잔액은 원금을 확인해야 알 수 있어요"
            kind = ENTRY_LOAN_REPAYMENT
        elif intent == "loan_due_update":
            if loan is None:
                loan = {
                    "principal": None,
                    "repaid": 0,
                    "balance": None,
                    "due_on": due_on,
                    "status": "candidate",
                    "warning": False,
                }
            if due_on:
                loan["due_on"] = due_on
            if loan.get("status") == "candidate" and loan.get("due_on"):
                loan["status"] = "active"
            summary = (
                f"기한이 {due_on}(으)로 바뀌었어요"
                if due_on
                else "기한 이야기가 있었어요(날짜 미확인)"
            )
            kind = ENTRY_LOAN_DUE_UPDATE
        elif intent == "loan_request":
            if _open_loan(loan) and loan is not None:
                kind = ENTRY_LOAN_REASK_WARNING
                loan["warning"] = True
                balance = loan.get("balance")
                if balance is None:
                    summary = "추가 차용 요청 · 앞선 차용 건의 잔액이 아직 확인되지 않았어요"
                else:
                    summary = (
                        f"또 차용을 요청했어요. 아직 {_won(balance)}이 남아 있어요. "
                        "더 보내기 전에 먼저 확인하세요"
                    )
                follow_up = {
                    "kind": "draft_only",
                    "label": "미상환 확인 메시지 초안은 승인 후에만 보내요",
                    "status": "awaiting_approval",
                }
            else:
                loan = {
                    "principal": amount,
                    "repaid": 0,
                    "balance": amount,
                    "due_on": due_on,
                    "status": "candidate",
                    "warning": False,
                }
                summary = f"{_won(amount)} 차용 후보"
                if due_on:
                    summary += f" · 기한 {due_on}"
                else:
                    summary += " · 기한 아직 없음"
                kind = ENTRY_LOAN_CANDIDATE
        else:  # 알 수 없는 의도 → 차용 후보로만 남긴다
            kind = ENTRY_LOAN_CANDIDATE
            summary = "차용 관련 내용"
        tl["loan"] = loan
        tl["counts"]["loan"] = int(tl["counts"].get("loan", 0)) + 1
    elif category == "pass_payment":
        kind = "pass_payment"
        summary = f"{_won(amount)} 결제 후보"
        if vendor:
            summary += f" · {vendor}"
        tl["counts"]["pass_payment"] = int(tl["counts"].get("pass_payment", 0)) + 1
    elif category == "refund_closure":
        kind = "refund_closure"
        summary = "환불·폐업 신호"
        if amount is not None:
            summary += f" · {_won(amount)}"
        follow_up = {
            "kind": "draft_only",
            "label": "환불 요청 초안은 승인 후에만 보내요",
            "status": "awaiting_approval",
        }
        tl["counts"]["refund_closure"] = int(tl["counts"].get("refund_closure", 0)) + 1
    else:
        raise ValueError(f"타임라인에 넣지 않는 분류: {category}")

    entry = _entry(
        event_id=event_id,
        kind=kind,
        category=category,
        summary=summary,
        amount=amount,
        balance_after=(loan or {}).get("balance") if category == "loan" else None,
        due_on=due_on,
        occurred_at=occurred,
        evidence=evidence,
        follow_up=follow_up,
    )
    tl["entries"].append(entry)
    tl["counts"]["total"] = int(tl["counts"].get("total", 0)) + 1
    tl["updated_at"] = at
    return tl, entry


def summarize(timeline: dict[str, Any]) -> dict[str, Any]:
    """응답용 짧은 요약. 원문·소유자 식별자는 넣지 않는다."""
    loan = timeline.get("loan")
    return {
        "timeline_id": timeline["timeline_id"],
        "sender_name": timeline["sender_name"],
        "entry_count": len(timeline.get("entries", [])),
        "loan": dict(loan) if loan else None,
        "warning": bool(loan and loan.get("warning")),
        "updated_at": timeline.get("updated_at"),
    }


def public_timeline(timeline: dict[str, Any]) -> dict[str, Any]:
    """화면에 주는 타임라인. 소유자 필드는 뺀다."""
    return {
        "timeline_id": timeline["timeline_id"],
        "sender_name": timeline["sender_name"],
        "created_at": timeline.get("created_at"),
        "updated_at": timeline.get("updated_at"),
        "entries": list(timeline.get("entries", [])),
        "loan": dict(timeline["loan"]) if timeline.get("loan") else None,
        "counts": dict(timeline.get("counts") or {}),
    }
