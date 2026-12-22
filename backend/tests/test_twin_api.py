"""Track C: 돈의 디지털 트윈(분리 집계) · 미래 손실 시뮬레이션·본전 최적화."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.deps import get_store
from app.approval.store import InMemoryStore
from app.main import app
from app.schemas import Route
from app.schemas.loan import (
    FundedStatus,
    InterestKind,
    InterestTerms,
    LoanAgreement,
    LoanRole,
    LoanStatus,
)
from app.schemas.refund import RefundCheck, RefundCheckStatus
from app.twin import service as twin
from app.v15.common import now_kst
from tests.test_flow import user

FIX = Path(__file__).parent / "fixtures"


@contextmanager
def _client_for_store(store: InMemoryStore):
    old = app.dependency_overrides.get(get_store)
    app.dependency_overrides[get_store] = lambda: store
    try:
        with TestClient(app) as c:
            yield c
    finally:
        if old is None:
            app.dependency_overrides.pop(get_store, None)
        else:
            app.dependency_overrides[get_store] = old


def _loan(loan_id: str, role: LoanRole, principal: int, due_on: date) -> dict:
    loan = LoanAgreement(
        loan_id=loan_id,
        owner_id="me",
        role=role,
        counterparty_ref="가상 B",
        principal=principal,
        due_on=due_on,
        interest=InterestTerms(kind=InterestKind.NONE_EXPLICIT, basis_ref="msg-1"),
        funded_status=FundedStatus.CONFIRMED,
        terms_version=1,
        repayment_version=0,
        status=LoanStatus.ACTIVE,
    )
    return loan.model_dump(mode="json")


def _store_with_everything() -> InMemoryStore:
    store = InMemoryStore()
    p1 = user(
        "pass-a",
        contract__expires_on=date(2027, 1, 15),  # as_of 2026-12-22 기준 24일 남음
    )
    p2 = user(
        "pass-b",
        contract__expires_on=date(2027, 3, 1),  # 30일 밖
    )
    store.save_pass(p1)
    store.save_pass(p2)
    store.put_doc(
        "loan", "loan-rec-1", _loan("loan-rec-1", LoanRole.LENDER, 500_000, date(2027, 1, 15))
    )
    store.put_doc(
        "loan", "loan-pay-1", _loan("loan-pay-1", LoanRole.BORROWER, 300_000, date(2027, 2, 1))
    )
    now = now_kst()
    chk = RefundCheck(
        case_id="case-r1",
        pass_id="pass-a",
        expected_refund_on=date(2027, 1, 10),
        route=Route.BUSINESS,
        status=RefundCheckStatus.WAITING,
        created_at=now,
        updated_at=now,
        expected_refund_amount=300_000,
        received_amount=50_000,
    )
    store.put_doc("refund_check", "case-r1", chk.model_dump(mode="json"))
    return store


def test_twin_summary_is_separated_without_combined_total_and_has_record_ids():
    store = _store_with_everything()
    with _client_for_store(store) as c:
        r = c.get("/api/twin/summary?as_of=2026-12-22")
        assert r.status_code == 200, r.text
        body = r.json()
    assert body["no_combined_total"] is True
    assert "total" not in body and "total_krw" not in body
    assert "합치지" in body["separation_note"]

    passes = body["passes_remaining_value"]
    assert passes["total_krw"] == 1_920_000 * 2
    assert set(passes["record_ids"]) == {"pass-a", "pass-b"}
    assert passes["estimated"] is True

    rec = body["loans_receivable"]
    assert rec["total_krw"] == 500_000
    assert rec["record_ids"] == ["loan-rec-1"]
    pay = body["loans_payable"]
    assert pay["total_krw"] == 300_000
    assert pay["record_ids"] == ["loan-pay-1"]

    refund = body["refunds_expected"]
    assert refund["total_krw"] == 250_000
    assert refund["record_ids"] == ["case-r1"]
    assert refund["confirmed"] is False

    risk = body["at_risk_30d"]
    assert risk["total_krw"] == 1_920_000
    assert risk["record_ids"] == ["pass-a"]
    assert risk["not_added_to_any_total"] is True
    assert risk["items"][0]["days_left"] == 24


def test_twin_summary_empty_store_does_not_invent_amounts():
    with _client_for_store(InMemoryStore()) as c:
        r = c.get("/api/twin/summary?as_of=2026-12-22")
        assert r.status_code == 200
        body = r.json()
    assert body["passes_remaining_value"]["total_krw"] == 0
    assert body["loans_receivable"]["count"] == 0
    assert body["refunds_expected"]["total_krw"] == 0
    assert body["at_risk_30d"]["count"] == 0


def test_simulate_exact_deterministic_math_for_scenarios_and_break_even():
    p = user("pass-a", contract__expires_on=date(2027, 1, 15))
    as_of = date(2026, 12, 22)
    out = twin.simulate_pass(p, as_of=as_of, current_weekly_uses=2)
    assert out["days_left"] == 24
    assert out["remaining_sessions"] == 32
    assert out["price_per_session_krw"] == 60_000
    assert out["pace_source"] == "override"
    assert out["current_weekly_uses"] == 2.0

    cur = out["scenarios"]["current_pace"]
    assert cur["weekly_uses"] == 2.0
    assert cur["horizon_30d"]["used_sessions"] == 8.57
    assert cur["horizon_30d"]["unused_sessions"] == 23.43
    assert cur["horizon_30d"]["expiring_sessions"] == 25.14
    assert cur["horizon_30d"]["unused_expiry_value_krw"] == 1_508_571
    assert cur["horizon_30d"]["expires_within_horizon"] is True
    assert cur["horizon_90d"]["unused_expiry_value_krw"] == 1_508_571

    reduced = out["scenarios"]["reduced"]
    assert reduced["weekly_uses"] == 1.0
    assert reduced["horizon_30d"]["expiring_sessions"] == 28.57
    assert reduced["horizon_30d"]["unused_expiry_value_krw"] == 1_714_286

    pause = out["scenarios"]["pause"]
    assert pause["weekly_uses"] == 0.0
    assert pause["horizon_30d"]["expiring_sessions"] == 32.0
    assert pause["horizon_90d"]["unused_expiry_value_krw"] == 1_920_000

    assert out["break_even"]["weekly_uses_required"] == 9.33
    assert out["break_even"]["possible_before_expiry"] is False
    alts = {a["id"]: a for a in out["alternatives"]}
    assert set(alts) == {"continue", "pause", "transfer", "refund"}
    assert alts["continue"]["estimated_recovery_krw"] == 411_600
    assert alts["pause"]["estimated_recovery_krw"] == 1_920_000
    assert alts["transfer"]["estimated_recovery_krw"] == 1_920_000
    assert alts["transfer"]["fee_known"] is False
    assert alts["refund"]["estimated_recovery_krw"] == 1_920_000
    assert out["best_alternative"] == "pause"
    assert {a["id"] for a in out["alternatives"] if a["recommended"]} == {"pause"}
    assert twin.simulate_pass(p, as_of=as_of, current_weekly_uses=2) == out


def test_simulate_unknown_expiry_does_not_invent_loss():
    p = user("pass-a")  # expires_on 없음
    out = twin.simulate_pass(p, as_of=date(2026, 12, 22), current_weekly_uses=2)
    assert out["break_even"]["weekly_uses_required"] is None
    assert out["break_even"]["reason"] == "no_expiry_date"
    assert out["scenarios"]["current_pace"]["horizon_30d"]["unused_expiry_value_krw"] is None
    assert out["scenarios"]["current_pace"]["horizon_30d"]["expires_within_horizon"] is None


def test_simulate_api_by_pass_and_all_passes():
    store = _store_with_everything()
    with _client_for_store(store) as c:
        one = c.post(
            "/api/twin/simulate",
            json={"pass_id": "pass-a", "as_of": "2026-12-22", "current_weekly_uses": 2},
        )
        assert one.status_code == 200, one.text
        assert one.json()["pass_id"] == "pass-a"
        assert one.json()["best_alternative"] == "pause"
        many = c.post("/api/twin/simulate", json={"as_of": "2026-12-22"})
        assert many.status_code == 200
        assert many.json()["count"] == 2
        assert {p["pass_id"] for p in many.json()["passes"]} == {"pass-a", "pass-b"}
        missing = c.post("/api/twin/simulate", json={"pass_id": "nope"})
        assert missing.status_code == 404


def test_twin_payout_fee_known_subtracts_from_transfer_alternative():
    p = user(
        "pass-a",
        contract__expires_on=date(2027, 1, 15),
        contract__clauses=[
            {
                "clause_id": "c1",
                "title": "양도",
                "text": "회원은 사업자 동의를 받아 양도할 수 있으며 양도 수수료는 5%로 한다.",
            }
        ],
    )
    out = twin.simulate_pass(p, as_of=date(2026, 12, 22), current_weekly_uses=2)
    transfer = next(a for a in out["alternatives"] if a["id"] == "transfer")
    assert transfer["fee_known"] is True
    assert transfer["fee_krw"] == 120_000  # 2,400,000의 5%
    assert transfer["estimated_recovery_krw"] == 1_800_000
    assert json.dumps(out, ensure_ascii=False)  # JSON 직렬화 가능
