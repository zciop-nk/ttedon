"""이자가 있는 약속의 완료와, 상환 기록에 어긋나는 조건 변경 막기 (F05-02·F05-03). 상대 B는 모의."""

from tests.test_loans_api import _loan, _reason
from tests.test_share_loan_api import _create_share, _guest, share_env  # noqa: F401

AGREED = {"interest_kind": "agreed", "interest_basis": "fixture-agreed", "annual_rate_pct": 5}


def _get(client, loan_id):
    return client.get(f"/api/loans/{loan_id}").json()


def _repay(client, loan_id, principal, interest, ref, **kw):
    return client.post(
        f"/api/loans/{loan_id}/repayments",
        json={
            "amount": principal + interest,
            "on": "2026-12-20",
            "evidence_ref": ref,
            "principal_applied": principal,
            "interest_applied": interest,
            **kw,
        },
    )


def _confirm(client, loan_id, role):
    snap = _get(client, loan_id)["repayment_snapshot"]
    return client.post(
        f"/api/loans/{loan_id}/confirmations",
        json={"actor_role": role, "target_version": snap["version"], "target_hash": snap["hash"]},
    ).json()


def _total(client, loan_id, amount, version):
    return client.put(
        f"/api/loans/{loan_id}/interest-total",
        json={"amount": amount, "expected_terms_version": version},
    )


def test_installment_loan_with_interest_completes(client):
    loan_id = _loan(client, **AGREED, installment_count=2)["loan"]["loan_id"]
    plan = client.get(f"/api/loans/{loan_id}/installment-plan").json()
    assert _get(client, loan_id)["interest_remaining"] == plan["total_interest"] > 0
    first, last = plan["rows"]
    _repay(client, loan_id, first["principal"], first["interest"], "1", installment_no=1)
    assert client.get(f"/api/loans/{loan_id}/installment-plan").json()["remaining_principal"] == (
        1_000_000 - first["principal"]
    )
    _repay(client, loan_id, last["principal"], last["interest"], "2", installment_no=2)
    assert _confirm(client, loan_id, "owner")["loan"]["status"] == "active"
    assert _confirm(client, loan_id, "counterparty")["loan"]["status"] == "completed"


def test_single_payment_needs_interest_total(client):
    loan_id = _loan(client, **AGREED)["loan"]["loan_id"]
    _repay(client, loan_id, 1_000_000, 0, "1")
    _confirm(client, loan_id, "owner")
    held = _confirm(client, loan_id, "counterparty")
    assert _reason(held["case"]) == ("HOLD", "interest_unknown")
    assert held["interest_total"] is None

    saved = _total(client, loan_id, 5_000, 1).json()
    assert (saved["interest_remaining"], saved["loan"]["terms_version"]) == (5_000, 2)
    over = _repay(client, loan_id, 0, 5_001, "2")
    assert (over.status_code, over.json()["error"]) == (422, "interest_overpaid")
    assert _repay(client, loan_id, 0, 5_000, "2").status_code == 200
    assert _confirm(client, loan_id, "owner")["loan"]["status"] == "active"
    assert _confirm(client, loan_id, "counterparty")["loan"]["status"] == "completed"
    assert _total(client, loan_id, 6_000, 2).status_code == 409


def test_changing_interest_total_voids_confirmation(client):
    loan_id = _loan(client, **AGREED)["loan"]["loan_id"]
    _total(client, loan_id, 5_000, 1)
    _repay(client, loan_id, 1_000_000, 5_000, "1")
    _confirm(client, loan_id, "owner")
    assert _total(client, loan_id, 4_000, 2).status_code == 422  # 이미 받은 이자보다 적음
    _total(client, loan_id, 6_000, 2)
    _repay(client, loan_id, 0, 1_000, "2")
    assert _confirm(client, loan_id, "counterparty")["loan"]["status"] == "active"


def test_entered_total_is_dropped_when_terms_change(client):
    loan_id = _loan(client, **AGREED)["loan"]["loan_id"]
    _total(client, loan_id, 5_000, 1)
    got = client.patch(
        f"/api/loans/{loan_id}/terms", json={"expected_terms_version": 2, "due_on": "2027-02-25"}
    ).json()
    assert got["interest_total"] is None and got["interest_remaining"] is None


def test_interest_total_only_for_agreed_interest(client):
    loan_id = _loan(client)["loan"]["loan_id"]
    assert _total(client, loan_id, 1, 1).status_code == 422
    assert _get(client, loan_id)["interest_remaining"] == 0


def test_terms_cannot_contradict_recorded_repayments(client):
    loan_id = _loan(client, **AGREED)["loan"]["loan_id"]
    _repay(client, loan_id, 400_000, 1_000, "1")
    for change in (
        {"principal": 399_999},
        {"interest_kind": "none_explicit", "interest_basis": "fixture"},
    ):
        r = client.patch(
            f"/api/loans/{loan_id}/terms", json={"expected_terms_version": 1, **change}
        )
        assert (r.status_code, r.json()["error"]) == (422, "invalid_terms"), change
    assert _get(client, loan_id)["balance"] == 600_000


def test_share_link_shows_interest_to_counterparty(share_env):  # noqa: F811
    client = _guest()
    loan_id = _loan(client, **AGREED)["loan"]["loan_id"]
    _total(client, loan_id, 5_000, 1)
    token = _create_share(client, loan_id)["token"]
    face = client.get(f"/api/share/loan/{token}").json()["loan"]
    assert (face["interest_kind"], face["interest_total"], face["interest_remaining"]) == (
        "agreed",
        5_000,
        5_000,
    )
