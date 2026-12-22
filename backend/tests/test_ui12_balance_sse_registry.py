"""UI-12 배선: balance.done이 Track C EventLogRegistry(stream `loan-case:{case_id}`)에도 남는다.

- 상환·취소로 잔액을 실제로 계산했을 때만 기록(멱등 키)되고, HOLD는 기록하지 않는다
- `/api/event-streams/loan-case:{case_id}` 목록에 보이며, `/api/loan-cases/{case_id}/stream`은
  `id:`를 붙여 보내고 `Last-Event-ID`(또는 `after`) 이후만 이어 보낸다 (재연결 중복·누락 방지)
- 공유 링크 스트림(`loan:{loan_id}`)과는 섞이지 않는다
"""

import json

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


def _lines(client, case_id, **kw):
    with client.stream("GET", f"/api/loan-cases/{case_id}/stream", **kw) as res:
        assert res.status_code == 200, res.read()
        return [ln for ln in res.iter_lines() if ln.startswith(("id: ", "event: ", "data: "))]


def test_balance_done_is_mirrored_to_event_log_registry_and_reconnect_skips_seen(client):
    loan_id = _loan(client)
    r = client.post(
        f"/api/loans/{loan_id}/repayments",
        json={"amount": 400_000, "on": "2027-01-21", "evidence_ref": "receipt-r2"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    case_id = body["case"]["case"]["case_id"]
    assert body["balance"] == 600_000

    # EventLogRegistry에도 같은 이벤트가 남는다 (사건별 스트림)
    listed = client.get(f"/api/event-streams/loan-case:{case_id}").json()
    assert [e["event_type"] for e in listed["events"]] == ["balance.done"]
    ev = listed["events"][0]
    assert ev["data"]["step"] == "balance.done" and ev["data"]["case_id"] == case_id
    assert "남은 금액 600,000원" in ev["data"]["detail"]
    assert listed["last_event_id"] == 1
    # 공유 링크 스트림(loan:{loan_id})과 섞이지 않는다
    assert client.get(f"/api/event-streams/loan:{loan_id}").json()["count"] == 0

    # 스트림은 영속 로그의 event_id를 id: 로 붙여 보낸다 (데이터는 기존 ProgressEvent 모양 유지)
    lines = _lines(client, case_id)
    assert lines[0] == "id: 1"
    assert lines[1] == "event: balance.done"
    payload = json.loads(lines[2].removeprefix("data: "))
    assert payload["step"] == "balance.done" and payload["case_id"] == case_id
    assert "남은 금액 600,000원" in payload["detail"]

    # Last-Event-ID=1 재연결은 이미 본 이벤트를 다시 보내지 않는다 (누락·중복 없음)
    assert _lines(client, case_id, headers={"Last-Event-ID": "1"}) == []
    assert client.get(f"/api/loan-cases/{case_id}/stream", params={"after": 1}).text.strip() == (
        "retry: 2000"
    )
    # 잘못된 Last-Event-ID는 400
    bad = client.get(f"/api/loan-cases/{case_id}/stream", headers={"Last-Event-ID": "nope"})
    assert bad.status_code == 400

    # 취소도 실제로 잔액을 다시 계산하므로 새 사건의 스트림에 기록된다
    repayment_id = body["loan"]["repayments"][-1]["repayment_id"]
    rev = client.post(f"/api/loans/{loan_id}/repayments/{repayment_id}/revoke")
    assert rev.status_code == 200, rev.text
    rev_case = rev.json()["case"]["case"]["case_id"]
    after_revoke = client.get(f"/api/event-streams/loan-case:{rev_case}").json()
    assert [e["event_type"] for e in after_revoke["events"]] == ["balance.done"]
    assert after_revoke["last_event_id"] == 1
    rev_lines = _lines(client, rev_case)
    assert rev_lines[0] == "id: 1" and rev_lines[1] == "event: balance.done"
    assert "남은 금액 1,000,000원" in json.loads(rev_lines[2].removeprefix("data: "))["detail"]


def test_hold_repayment_does_not_write_balance_done_to_event_log_registry(client):
    loan_id = _loan(client)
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
    assert client.get(f"/api/event-streams/loan-case:{case_id}").json()["count"] == 0
    assert _lines(client, case_id) == []
