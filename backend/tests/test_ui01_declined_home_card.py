"""UI-01: 거절한 차용 기한 카드는 홈 활성 카드에서 빠지고, 기록·선호는 그대로다."""

FULL = {
    "counterparty_ref": "친구 B",
    "principal": 1_000_000,
    "due_on": "2027-01-25",
    "interest_kind": "none_explicit",
    "interest_basis": "메신저 무이자 약속",
    "funded": True,
}
D3 = "2027-01-22T09:00:00+09:00"


def _loan(client):
    r = client.post("/api/loans", json=FULL)
    assert r.status_code == 201, r.text
    loan_id = r.json()["loan"]["loan_id"]
    r = client.put(f"/api/loans/{loan_id}/preference", json={"reminder": "d3", "tone": "warm"})
    assert r.status_code == 200, r.text
    return loan_id


def test_decline_marks_cycle_and_keeps_record_and_preference(client):
    loan_id = _loan(client)
    rows = client.post("/api/loans/deadline-tick", json={"as_of": D3}).json()
    art = next(r for r in rows if r["case"]["loan_id"] == loan_id)["case"]["artifact_ids"][0]
    before = client.get(f"/api/loans/{loan_id}").json()
    assert before["deadline_declined"] is False
    records_before = client.get("/api/records").json()

    r = client.post(f"/api/loan-artifacts/{art}/decline")
    assert r.status_code == 200 and r.json()["status"] == "rejected"

    after = client.get(f"/api/loans/{loan_id}").json()
    assert after["deadline_declined"] is True
    # 홈이 읽는 목록에도 같은 표시가 실린다
    listed = {x["loan"]["loan_id"]: x for x in client.get("/api/loans").json()}
    assert listed[loan_id]["deadline_declined"] is True
    # 선호(말투·알림)는 그대로, 처리 기록은 남는다
    assert after["preference"] == before["preference"]
    new_records = [x for x in client.get("/api/records").json() if x not in records_before]
    assert any(x["kind"] == "rejected" for x in new_records)
    # 같은 기한의 다음 점검도 같은 주기 거절로 조용히 넘어간다
    rows2 = client.post("/api/loans/deadline-tick", json={"as_of": D3}).json()
    assert any(r["case"]["reasons"] == ["declined_this_cycle"] for r in rows2)


def test_decline_flag_is_per_cycle_and_per_loan(client):
    loan_id = _loan(client)
    other_id = _loan(client)
    rows = client.post("/api/loans/deadline-tick", json={"as_of": D3}).json()
    art = next(r for r in rows if r["case"]["loan_id"] == loan_id)["case"]["artifact_ids"][0]
    assert client.post(f"/api/loan-artifacts/{art}/decline").status_code == 200
    listed = {x["loan"]["loan_id"]: x for x in client.get("/api/loans").json()}
    assert listed[loan_id]["deadline_declined"] is True
    assert listed[other_id]["deadline_declined"] is False
    # 약속 조건(기한)이 바뀌면 새 주기라 거절 표시가 풀린다
    r = client.patch(
        f"/api/loans/{loan_id}/terms",
        json={"expected_terms_version": 1, "due_on": "2027-02-25"},
    )
    assert r.status_code == 200, r.text
    assert client.get(f"/api/loans/{loan_id}").json()["deadline_declined"] is False
