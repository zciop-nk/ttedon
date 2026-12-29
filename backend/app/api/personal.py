"""PersonalProfile API (Wave 1 / 02a).

GET   /api/personal/profile → PersonalProfile (없으면 profile_version=0 기본값)
PATCH /api/personal/profile → 이름·기본 말투·조용한 시간·일일 한도 부분 수정
      expected_version을 보내면 다를 때 409 stale
"""

from datetime import date
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.approval.store import KST, VersionConflict, now
from app.loans import service as loans
from app.p0b import prevention
from app.passes import pauses
from app.passes.refund_check import list_checks
from app.personal import service as personal
from app.schemas import RefundCheckStatus, Tone
from app.schemas.loan import FundedStatus, LoanRole, LoanStatus
from app.tasks import lifecycle
from app.v15 import evidence_links
from app.verify.money import summarize

from .deps import Store

router = APIRouter(prefix="/api/personal", tags=["personal"])


class ProfilePatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = None
    name: str | None = None  # display_name 별칭
    default_tone: Tone | None = None
    quiet_hours: dict[str, Any] | None = None
    daily_notification_limit: int | None = None
    expected_version: int | None = None


def _err(e: personal.PersonalError) -> JSONResponse:
    return JSONResponse({"error": e.code, "detail": e.detail, **e.extra}, status_code=e.status)


@router.get("/profile")
def get_profile(store: Store):
    return personal.get_profile(store)


@router.patch("/profile")
def patch_profile(body: ProfilePatchIn, store: Store):
    updates = body.model_dump(exclude_unset=True)
    expected = updates.pop("expected_version", None)
    try:
        return personal.patch_profile(store, updates, expected_version=expected)
    except VersionConflict as e:
        return JSONResponse(
            {
                "error": "stale",
                "detail": "프로필이 그새 바뀌었어요. 최신 내용을 확인해 주세요",
                "current_version": e.current,
                "latest": personal.get_profile(store),
            },
            status_code=409,
        )
    except personal.PersonalError as e:
        return _err(e)


@router.get("/money-summary")
def money_summary(store: Store):
    """현재 세션의 차용 및 이용권 금액을 서로 합산하지 않고 집계한다."""
    return _private(_summary(store, now().astimezone(KST).date()))


def _private(body):
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


def _summary(store, today, agenda=None):
    result = {
        "receivable_principal": 0,
        "payable_principal": 0,
        "confirmed_received": 0,
        "confirmed_paid": 0,
        "unverified_agreements": 0,
        "unused_pass_value": 0,
        "expired_unused_value": 0,
        "expiry_unknown_value": 0,
        "expiring_within_30_days_value": 0,
        "projected_unused_value": 0,
        "projection_unknown_count": 0,
        "remaining_installment_principal": 0,
        "unknown_pass_values": 0,
        "unknown_installment_values": 0,
        "refund_expected_remaining": 0,
        "refund_recorded_received": 0,
        "refund_unknown_remaining_count": 0,
        "refund_ambiguous_pass_count": 0,
    }
    with store.lock:
        for entry in store.list_passes():
            if entry.is_settled():
                continue
            money = summarize(entry)
            projected = None
            paused = False
            if money.unused_value is None:
                result["unknown_pass_values"] += 1
            else:
                result["unused_pass_value"] += money.unused_value
                expiry = entry.contract.expires_on
                if expiry is None:
                    result["expiry_unknown_value"] += money.unused_value
                elif expiry < today:
                    result["expired_unused_value"] += money.unused_value
                elif (expiry - today).days <= 30:
                    result["expiring_within_30_days_value"] += money.unused_value
            # 예측은 실제 손실이나 환급액이 아니다. 휴회 중에는 추정하지 않는다.
            if money.unused_value is None:
                result["projection_unknown_count"] += 1
            elif money.unused_value > 0:
                expiry = entry.contract.expires_on
                if expiry is None:
                    result["projection_unknown_count"] += 1
                elif expiry >= today:
                    state = pauses.pause_state(store, entry.pass_id, as_of=today)
                    paused = bool(state["paused"] or state["scheduled"])
                    if paused:
                        result["projection_unknown_count"] += 1
                    else:
                        forecast = prevention.predict_pace(
                            entry, prevention.usage_logs(store, entry.pass_id), today
                        )
                        value = forecast.get("projected_unused_value")
                        if value is None:
                            result["projection_unknown_count"] += 1
                        else:
                            projected = min(money.unused_value, max(0, value))
                            result["projected_unused_value"] += projected
            if agenda is not None:
                agenda.pass_review(entry, money.unused_value, projected, paused)
            if entry.payment.installment is not None:
                if money.remaining_installment_principal is None:
                    result["unknown_installment_values"] += 1
                else:
                    result["remaining_installment_principal"] += (
                        money.remaining_installment_principal
                    )
        checks_by_pass = {}
        for check in list_checks(store):
            if check.status is RefundCheckStatus.SUPERSEDED:
                continue
            if store.successor_case(check.case_id) is not None:
                continue
            checks_by_pass.setdefault(check.pass_id, []).append(check)
        for checks in checks_by_pass.values():
            if len(checks) != 1:
                if agenda is not None:
                    agenda.add("verify_refunds", "pass", checks[0].pass_id)
                result["refund_ambiguous_pass_count"] += 1
                continue
            check = checks[0]
            if check.received_amount is not None:
                result["refund_recorded_received"] += check.received_amount
            if check.status is RefundCheckStatus.RECEIVED:
                continue
            if agenda is not None and check.remaining_amount != 0:
                agenda.add(
                    "check_refund",
                    "case",
                    check.case_id,
                    check.next_check_on,
                    pass_id=check.pass_id,
                    remaining_amount=check.remaining_amount,
                )
            if check.remaining_amount is None:
                result["refund_unknown_remaining_count"] += 1
            else:
                result["refund_expected_remaining"] += check.remaining_amount
        for loan in loans.list_loans(store):
            progress = loans.repayment_progress(loan)
            lender = loan.role is LoanRole.LENDER
            received_key = "confirmed_received" if lender else "confirmed_paid"
            result[received_key] += progress["confirmed_received_amount"]
            if loan.status is LoanStatus.COMPLETED:
                continue
            if (
                loan.status is not LoanStatus.ACTIVE
                or loan.funded_status is not FundedStatus.CONFIRMED
                or progress["balance"] is None
            ):
                if agenda is not None:
                    agenda.add("verify_loan", "loan", loan.loan_id)
                result["unverified_agreements"] += 1
                continue
            key = "receivable_principal" if lender else "payable_principal"
            balance = max(0, progress["balance"])
            result[key] += balance
            if agenda is not None and balance:
                agenda.add(
                    "check_receivable" if lender else "check_payable",
                    "loan",
                    loan.loan_id,
                    loan.due_on,
                    principal=balance,
                )
    return {"currency": "KRW", "scope": "loans_and_passes", **result}


@router.get("/money-graph")
def money_graph(store: Store):
    """현재 세션의 관계만 반환한다. 원문과 외부 참조는 포함하지 않는다."""
    return _private(_graph(store))


def _graph(store):
    with store.lock:
        passes = {
            entry.pass_id: {
                "pass_id": entry.pass_id,
                "settled": entry.is_settled(),
                "evidence_ids": [],
                "refund_case_ids": [],
            }
            for entry in store.list_passes()
        }
        for eid, pid, _ in evidence_links.current_links(store):
            if pid in passes:
                passes[pid]["evidence_ids"].append(eid)
        for check in list_checks(store):
            if (
                check.pass_id in passes
                and check.status is not RefundCheckStatus.SUPERSEDED
                and store.successor_case(check.case_id) is None
            ):
                passes[check.pass_id]["refund_case_ids"].append(check.case_id)
        for row in passes.values():
            row["evidence_ids"].sort()
            row["refund_case_ids"].sort()
            row["refund_ambiguous"] = len(row["refund_case_ids"]) > 1
        agreements = [
            {
                "loan_id": loan.loan_id,
                "role": loan.role.value,
                "status": loan.status.value,
                "repayments": [
                    {"repayment_id": r.repayment_id, "status": r.status.value}
                    for r in sorted(loan.repayments, key=lambda r: r.repayment_id)
                ],
            }
            for loan in sorted(loans.list_loans(store), key=lambda loan: loan.loan_id)
        ]
    return {"passes": [passes[key] for key in sorted(passes)], "loans": agreements}


class _Agenda:
    def __init__(self, today: date):
        self.today = today
        self.items = {}

    def add(self, kind, source, key, due=None, **values):
        days = (due - self.today).days if due else None
        if days is None:
            bucket = "unscheduled"
        elif days < 0:
            bucket = "overdue"
        elif days == 0:
            bucket = "today"
        elif days <= 7:
            bucket = "next_7_days"
        elif days <= 30:
            bucket = "next_30_days"
        else:
            bucket = "later"
        self.items[source, key, kind] = {
            "kind": kind,
            "source": source,
            "id": key,
            "due_on": due.isoformat() if due else None,
            "days_left": days,
            "bucket": bucket,
            **values,
        }

    def pass_review(self, entry, unused, projected, paused):
        expiry = entry.contract.expires_on
        if unused == 0:
            return
        if unused is None or expiry is None:
            kind = "verify_pass"
        elif expiry < self.today:
            kind = "review_expired"
        elif paused:
            kind = "review_pause"
        elif (expiry - self.today).days <= 30:
            kind = "check_expiry"
        elif projected:
            kind = "review_pace"
        else:
            return
        self.add(
            kind,
            "pass",
            entry.pass_id,
            expiry,
            unused_value=unused,
            projected_unused_value=projected,
        )

    def goal(self, goal):
        status = goal.get("status")
        if status in lifecycle.FINAL or status == "paused":
            return
        try:
            due = date.fromisoformat(goal.get("next_check_on") or "")
        except (TypeError, ValueError):
            due = None
        approval = status == "waiting_approval"
        if approval or due or status in ("replan_needed", "on_hold"):
            self.add(
                "review_approval" if approval else "follow_up",
                "goal",
                goal["goal_id"],
                None if approval else due,
            )

    def render(self):
        buckets = ("overdue", "today", "next_7_days", "unscheduled", "next_30_days", "later")
        counts = dict.fromkeys(buckets, 0)
        for item in self.items.values():
            counts[item["bucket"]] += 1
        ordered = sorted(
            self.items.values(),
            key=lambda i: (
                -1 if i["kind"] == "review_approval" else buckets.index(i["bucket"]),
                i["due_on"] or "",
                i["kind"],
                i["id"],
            ),
        )
        return {"counts": counts, "items": ordered}


@router.get("/money-dashboard")
def money_dashboard(store: Store):
    """한국 날짜 기준 개인 돈 현황과 확인 순서. 조회 중 승인·발송·모델 호출 없음."""
    with store.lock:
        today = now().astimezone(KST).date()
        agenda = _Agenda(today)
        summary = _summary(store, today, agenda)
        graph = _graph(store)
        for goal in lifecycle.list_goals(store):
            agenda.goal(goal)
        for row in graph["passes"]:
            if row["refund_case_ids"] and not row["evidence_ids"]:
                agenda.add("review_evidence", "pass", row["pass_id"])
    return _private(
        {
            "as_of": today.isoformat(),
            "summary": summary,
            "graph": graph,
            "agenda": agenda.render(),
        }
    )
