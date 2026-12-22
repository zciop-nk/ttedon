"""UI-12: 차용 상환으로 잔액을 실제로 계산했을 때만 SSE balance.done이 나온다."""

FULL = {
    "counterparty_ref": "친구 B",
    "principal": 1_000_000,
    "due_on": "2027-01-25",
    "interest_kind": "none_explicit",
    "interest_basis": "메신저 무이자 약속",
    "funded": True,
}


def _loan(client):
    r = client.post("/api/loans", json=FULL)
    assert r.status_code == 201, r.text
    return r.json()["loan"]["loan_id"]


def _stream(client, case_id):
    with client.stream("GET", f"/api/loan-cases/{case_id}/stream") as res:
        assert res.status_code == 200, res.read()
        lines = [ln for ln in res.iter_lines() if ln.startswith(("event: ", "data: "))]
    return lines


def test_repayment_emits_balance_done_with_recalculated_balance(client):
    loan_id = _loan(client)
    before = client.get(f"/api/loans/{loan_id}").json()["balance"]
    assert before == 1_000_000
    r = client.post(
        f"/api/loans/{loan_id}/repayments",
        json={"amount": 400_000, "on": "2027-01-21", "evidence_ref": "receipt-r2"},
    )
    assert r.status_code == 200, r.text
    case_id = r.json()["case"]["case"]["case_id"]
    assert client.get(f"/api/loans/{loan_id}").json()["balance"] == 600_000

    lines = _stream(client, case_id)
    assert lines[0] == "event: balance.done"
    ev = lines[1].removeprefix("data: ")
    assert '"step":"balance.done"' in ev and '"case_id":"' + case_id + '"' in ev
    assert "남은 금액 600,000원" in ev


def test_balance_done_is_not_emitted_when_calculation_did_not_run(client):
    loan_id = _loan(client)
    # 금액과 원금·이자 배분이 달라 계산하지 않고 HOLD (evidence_conflict)
    r = client.post(
        f"/api/loans/{loan_id}/repayments",
        json={
            "amount": 400_000,
            "on": "2027-01-21",
            "evidence_ref": "receipt-conflict",
            "principal_applied": 100_000,
            "interest_applied": 100_000,
        },
    )
    assert r.status_code == 200, r.text
    case_id = r.json()["case"]["case"]["case_id"]
    assert client.get(f"/api/loans/{loan_id}").json()["balance"] == 1_000_000
    lines = _stream(client, case_id)
    assert lines == []
    # 없는 차용 사건 스트림은 404
    assert client.get("/api/loan-cases/loancase-missing/stream").status_code == 404


def test_unknown_loan_case_cannot_be_read_after_session_scope(client):
    # 다른 세션·없는 사건이면 404 (세션 격리는 세션 저장소가 한다)
    assert client.get("/api/loan-cases/loancase-nope/stream").status_code == 404
