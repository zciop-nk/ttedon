import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from app.api import personal
from app.approval.store import InMemoryStore
from app.schemas import RefundCheckStatus
from app.schemas.loan import FundedStatus, LoanRole, LoanStatus


def test_money_summary_empty():
    response = personal.money_summary(InMemoryStore())
    body = json.loads(response.body)
    assert body["receivable_principal"] == 0
    assert body["payable_principal"] == 0
    assert body["scope"] == "loans_and_passes"
    assert response.headers["cache-control"] == "no-store"


def test_money_summary_separates_directions_and_unverified(monkeypatch):
    store = InMemoryStore()
    rows = [
        SimpleNamespace(
            role=LoanRole.LENDER,
            status=LoanStatus.ACTIVE,
            funded_status=FundedStatus.CONFIRMED,
        ),
        SimpleNamespace(
            role=LoanRole.BORROWER,
            status=LoanStatus.ACTIVE,
            funded_status=FundedStatus.CONFIRMED,
        ),
        SimpleNamespace(
            role=LoanRole.LENDER,
            status=LoanStatus.PENDING_REVIEW,
            funded_status=FundedStatus.UNKNOWN,
        ),
    ]
    monkeypatch.setattr(personal.loans, "list_loans", lambda _: rows)
    monkeypatch.setattr(
        personal.loans,
        "repayment_progress",
        Mock(
            side_effect=[
                {"balance": 700000, "confirmed_received_amount": 300000},
                {"balance": 200000, "confirmed_received_amount": 100000},
                {"balance": 900000, "confirmed_received_amount": 0},
            ]
        ),
    )
    body = json.loads(personal.money_summary(store).body)
    assert body["receivable_principal"] == 700000
    assert body["payable_principal"] == 200000
    assert body["confirmed_received"] == 300000
    assert body["confirmed_paid"] == 100000
    assert body["unverified_agreements"] == 1


def test_money_summary_pass_values_are_separate(monkeypatch):
    store = InMemoryStore()
    entries = [
        SimpleNamespace(
            is_settled=lambda: False,
            payment=SimpleNamespace(installment=True),
            contract=SimpleNamespace(expires_on=date(2000, 1, 1)),
        ),
        SimpleNamespace(is_settled=lambda: False, payment=SimpleNamespace(installment=True)),
        SimpleNamespace(is_settled=lambda: True),
    ]
    monkeypatch.setattr(store, "list_passes", lambda: entries)
    summarize = Mock(
        side_effect=[
            SimpleNamespace(unused_value=420000, remaining_installment_principal=200000),
            SimpleNamespace(unused_value=None, remaining_installment_principal=None),
        ]
    )
    monkeypatch.setattr(personal, "summarize", summarize)
    body = json.loads(personal.money_summary(store).body)
    assert body["unused_pass_value"] == 420000
    assert body["expired_unused_value"] == 420000
    assert body["expiry_unknown_value"] == 0
    assert body["remaining_installment_principal"] == 200000
    assert body["unknown_pass_values"] == 1
    assert body["projection_unknown_count"] == 1
    assert body["unknown_installment_values"] == 1
    assert summarize.call_count == 2


def test_refund_summary_excludes_ambiguous_and_superseded(monkeypatch):
    store = InMemoryStore()

    def check(case, entry, status, received, remaining):
        return SimpleNamespace(
            case_id=case,
            pass_id=entry,
            status=status,
            received_amount=received,
            remaining_amount=remaining,
        )

    waiting = RefundCheckStatus.WAITING
    rows = [
        check("old", "p1", RefundCheckStatus.SUPERSEDED, 100, 900),
        check("new", "p1", waiting, 100, 900),
        check("a", "p2", waiting, 50, 100),
        check("b", "p2", waiting, 50, 100),
        check("c", "p3", waiting, None, None),
        check("d", "p4", RefundCheckStatus.RECEIVED, 500, 0),
    ]
    monkeypatch.setattr(personal, "list_checks", lambda _: rows)
    body = json.loads(personal.money_summary(store).body)
    assert body["refund_expected_remaining"] == 900
    assert body["refund_recorded_received"] == 600
    assert body["refund_unknown_remaining_count"] == 1
    assert body["refund_ambiguous_pass_count"] == 1


def test_expiring_value_includes_today_and_day_30_only(monkeypatch):
    store = InMemoryStore()
    today = personal.now().astimezone(personal.KST).date()
    dates = [
        today - timedelta(days=1),
        today,
        today + timedelta(days=30),
        today + timedelta(days=31),
        None,
    ]
    entries = [
        SimpleNamespace(
            is_settled=lambda: False,
            payment=SimpleNamespace(installment=None),
            contract=SimpleNamespace(expires_on=expiry),
            pass_id=str(expiry),
        )
        for expiry in dates
    ]
    monkeypatch.setattr(store, "list_passes", lambda: entries)
    monkeypatch.setattr(personal, "summarize", lambda _: SimpleNamespace(unused_value=1000))
    monkeypatch.setattr(personal.prevention, "predict_pace", lambda *args: {})
    body = json.loads(personal.money_summary(store).body)
    assert body["projection_unknown_count"] == 4
    assert body["unused_pass_value"] == 5000
    assert body["expired_unused_value"] == 1000
    assert body["expiring_within_30_days_value"] == 2000
    assert body["expiry_unknown_value"] == 1000


def test_projection_caps_value_and_skips_paused_pass(monkeypatch):
    store = InMemoryStore()
    today = personal.now().astimezone(personal.KST).date()
    entries = [
        SimpleNamespace(
            pass_id=key,
            is_settled=lambda: False,
            payment=SimpleNamespace(installment=None),
            contract=SimpleNamespace(expires_on=today),
        )
        for key in ("active", "paused", "scheduled")
    ]
    monkeypatch.setattr(store, "list_passes", lambda: entries)
    monkeypatch.setattr(personal, "summarize", lambda _: SimpleNamespace(unused_value=1000))
    monkeypatch.setattr(
        personal.pauses,
        "pause_state",
        lambda _, key, **kw: {
            "paused": key == "paused",
            "scheduled": [1] if key == "scheduled" else [],
        },
    )
    predict = Mock(return_value={"projected_unused_value": 2000})
    monkeypatch.setattr(personal.prevention, "predict_pace", predict)
    body = json.loads(personal.money_summary(store).body)
    assert body["projected_unused_value"] == 1000
    assert body["projection_unknown_count"] == 2
    assert predict.call_count == 1
