import json
from datetime import date, timedelta
from types import SimpleNamespace as Row

from app.api import personal
from app.approval.store import InMemoryStore
from app.schemas import RefundCheckStatus
from app.schemas.loan import FundedStatus, LoanRole, LoanStatus


def test_dashboard_private_and_read_only(client):
    url = "/api/personal/money-dashboard"
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["summary"] == client.get("/api/personal/money-summary").json()
    assert data["graph"] == client.get("/api/personal/money-graph").json()
    assert client.get(url).json() == data


def test_agenda_calendar_boundaries_and_duplicate_reads():
    today = date(2026, 12, 31)
    agenda = personal._Agenda(today)
    for days in (-1, 0, 1, 7, 8, 30, 31):
        for _ in range(2):
            agenda.add("check_payable", "loan", str(days), today + timedelta(days=days))
    result = agenda.render()
    assert [i["days_left"] for i in result["items"]] == [-1, 0, 1, 7, 8, 30, 31]
    assert result["counts"]["next_7_days"] == 2
    assert result["counts"]["next_30_days"] == 2


def test_no_automatic_approval_or_leak():
    store = InMemoryStore()
    for status in ("waiting_approval", "completed", "paused", "cancelled", "waiting_external"):
        goal = dict(goal_id=status, status=status, title="PRIVATE", next_check_on="2026-01-01")
        store.put_doc(personal.lifecycle.KIND, status, goal)
    before = list(store.list_docs(personal.lifecycle.KIND))
    result = personal.money_dashboard(store)
    assert b"PRIVATE" not in result.body
    assert list(store.list_docs(personal.lifecycle.KIND)) == before
    items = json.loads(result.body)["agenda"]["items"]
    assert [i["kind"] for i in items] == ["review_approval", "follow_up"]
    other = personal.money_dashboard(InMemoryStore())
    assert not json.loads(other.body)["agenda"]["items"]


def test_pass_projections_do_not_mix_with_balances():
    today = date(2026, 12, 31)
    agenda = personal._Agenda(today)
    for key, days, paused in (("a", 0, False), ("b", 5, True), ("c", 40, False)):
        contract = Row(expires_on=today + timedelta(days=days))
        entry = Row(pass_id=key, contract=contract)
        agenda.pass_review(entry, 1000, None if paused else 300, paused)
    rows = agenda.render()["items"]
    assert [r["kind"] for r in rows] == ["check_expiry", "review_pause", "review_pace"]
    assert rows[1]["projected_unused_value"] is None


def test_unknown_loans_and_ambiguous_refunds(monkeypatch):
    store = InMemoryStore()
    loan = Row(
        loan_id="l",
        role=LoanRole.LENDER,
        status=LoanStatus.ACTIVE,
        funded_status=FundedStatus.UNKNOWN,
        repayments=[],
    )
    monkeypatch.setattr(personal.loans, "list_loans", lambda _: [loan])
    progress = {"confirmed_received_amount": 0, "balance": 1000}
    monkeypatch.setattr(personal.loans, "repayment_progress", lambda _: progress)
    checks = [Row(case_id=k, pass_id="p", status=RefundCheckStatus.WAITING) for k in ("a", "b")]
    monkeypatch.setattr(personal, "list_checks", lambda _: checks)
    data = json.loads(personal.money_dashboard(store).body)
    assert data["summary"]["receivable_principal"] == 0
    assert data["summary"]["refund_expected_remaining"] == 0
    assert {i["kind"] for i in data["agenda"]["items"]} == {"verify_loan", "verify_refunds"}
