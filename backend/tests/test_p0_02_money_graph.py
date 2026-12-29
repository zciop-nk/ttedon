import json
from types import SimpleNamespace as Row

from app.api import personal
from app.approval.store import InMemoryStore
from app.schemas import RefundCheckStatus
from app.schemas.loan import LoanRole, LoanStatus, RepaymentStatus
from app.v15 import evidence_links


def graph(store):
    response = personal.money_graph(store)
    assert response.headers["cache-control"] == "no-store"
    assert b"PRIVATE" not in response.body
    return json.loads(response.body)


def test_graph_evidence_relink_and_unlink(monkeypatch):
    store = InMemoryStore()
    entries = [Row(pass_id=k, is_settled=lambda: False) for k in ("b", "a")]
    monkeypatch.setattr(store, "list_passes", lambda: entries)

    def write(kind, pid, status="linked"):
        data = dict(evidence_id="e", pass_id=pid, status=status, text="PRIVATE")
        store.put_doc(kind, "e", data)

    def ids():
        return [row["evidence_ids"] for row in graph(store)["passes"]]

    write(evidence_links.EVIDENCE, "a")
    assert ids() == [[], []]
    write(evidence_links.LINK, "a", "needs_confirmation")
    assert ids() == [[], []]
    write(evidence_links.LINK, "a")
    assert ids() == [["e"], []]
    write(evidence_links.LINK, "b")
    assert ids() == [[], []]
    write(evidence_links.EVIDENCE, "b")
    assert ids() == [[], ["e"]]
    write(evidence_links.LINK, None, "unlinked")
    assert ids() == [[], []]
    assert graph(InMemoryStore()) == {"passes": [], "loans": []}


def test_graph_excludes_stale_cases_and_flags_ambiguity(monkeypatch):
    store = InMemoryStore()
    entry = Row(pass_id="a", is_settled=lambda: True)
    monkeypatch.setattr(store, "list_passes", lambda: [entry])
    checks = [
        Row(pass_id="a", case_id=k, status=RefundCheckStatus.RECEIVED)
        for k in ("z", "old", "a")
    ]
    checks.append(Row(pass_id="a", case_id="void", status=RefundCheckStatus.SUPERSEDED))
    monkeypatch.setattr(personal, "list_checks", lambda _: checks)
    monkeypatch.setattr(store, "successor_case", lambda k: "a" if k == "old" else None)
    row = graph(store)["passes"][0]
    assert row["refund_case_ids"] == ["a", "z"]
    assert row["refund_ambiguous"] and row["settled"]


def test_graph_preserves_reversal_without_exposing_refs(monkeypatch):
    payment = Row(repayment_id="r", status=RepaymentStatus.REVERSED, evidence_ref="PRIVATE")
    loan = Row(
        loan_id="l",
        role=LoanRole.LENDER,
        status=LoanStatus.ACTIVE,
        repayments=[payment],
        counterparty_ref="PRIVATE",
        source_refs=["PRIVATE"],
    )
    monkeypatch.setattr(personal.loans, "list_loans", lambda _: [loan])
    row = graph(InMemoryStore())["loans"][0]
    assert row["repayments"] == [{"repayment_id": "r", "status": "reversed"}]
