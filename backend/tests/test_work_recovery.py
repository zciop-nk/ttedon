from datetime import datetime
from types import SimpleNamespace

from app.billing.pilot import KST, may_advance
from app.billing.store import BillingRegistry
from app.tasks import lifecycle as lc


def test_single_binding_refund_expiry_and_revocation():
    reg = BillingRegistry()
    stamp = datetime(2027, 1, 1, tzinfo=KST)
    payment = dict(
        payment_id="p",
        owner_principal="user:a",
        plan_id="work_package",
        amount_krw=9900,
        status="paid",
        real_payment=True,
        test_mode=False,
        pg_provider="toss",
        pg_tx_id="tx",
        paid_at=stamp.isoformat(),
    )
    reg.put("payment", "p", payment)
    grant = {"owner_principal": "user:a", "goal_id": "g", "case_id": "c"}
    assert reg.claim_once("work_grant", "p", grant)
    assert not reg.claim_once("work_grant", "p", dict(grant, goal_id="other"))
    goal = dict(work_payment_id="p", goal_id="g", case_ids=["c"])
    assert may_advance(reg, goal, stamp)
    assert not may_advance(reg, goal, stamp.replace(day=31))
    assert not may_advance(reg, dict(goal, case_ids=["wrong"]), stamp)
    assert not may_advance(reg, dict(goal, work_revoked=True), stamp)
    assert not may_advance(None, goal, stamp)
    reg.put("payment", "p", dict(payment, refunded_krw=1))
    assert not may_advance(reg, goal, stamp)


def test_failure_isolated_next_tick_retries(monkeypatch):
    rows = [dict(goal_id=k, status="running", plan_version=1, steps=[]) for k in ("a", "b")]
    monkeypatch.setattr(lc, "list_goals", lambda store: rows)
    calls = []

    def run(store, key, **kwargs):
        calls.append((key, kwargs["trigger"]))
        if len(calls) == 1:
            raise TimeoutError()
        return dict(status="completed", plan_version=1)

    monkeypatch.setattr(lc, "advance", run)
    store = SimpleNamespace()
    stamp = datetime(2027, 1, 1, tzinfo=KST)
    result = lc.advance_all(store, as_of=stamp)
    assert result == {"goals_changed": 1, "goals_retry_pending": 1}
    assert lc.advance_all(store, as_of=stamp)["goals_changed"] == 2
    assert calls[0] == calls[2]
