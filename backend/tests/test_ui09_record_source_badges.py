"""UI-09: 처리 기록이 출처(직접 입력·예제 재생·자동 점검)를 함께 돌려준다."""

FULL = {
    "counterparty_ref": "친구 B",
    "principal": 1_000_000,
    "due_on": "2027-01-25",
    "interest_kind": "none_explicit",
    "interest_basis": "메신저 무이자 약속",
    "funded": True,
}
D3 = "2027-01-22T09:00:00+09:00"
CLOSURE = "안녕하세요 A필라테스 연남점입니다. 사정으로 12월 15일부로 운영을 종료합니다."


def test_records_carry_manual_replay_internal_source_kind(client):
    loan_id = client.post("/api/loans", json=FULL).json()["loan"]["loan_id"]
    client.put(f"/api/loans/{loan_id}/preference", json={"reminder": "d3", "tone": "warm"})
    # 직접 입력한 차용 대화 (manual)
    m = client.post(
        f"/api/loans/{loan_id}/messages",
        json={
            "text": "2월 25일로 갚는 날짜를 바꿀 수 있을까?",
            "occurred_at": "2027-01-20T10:00:00+09:00",
        },
    )
    assert m.status_code == 200, m.text
    manual_case = m.json()["case"]["case_id"]
    # 자동 기한 점검 (internal) 과 예제 재생 (replay)
    tick = client.post("/api/loans/deadline-tick", json={"as_of": D3}).json()
    replay = client.post(
        "/api/loans/deadline-tick", json={"as_of": D3, "replay_id": "UI-09-replay"}
    ).json()
    internal_case = next(r for r in tick if r["case"]["loan_id"] == loan_id)["case"]["case_id"]
    replay_case = next(r for r in replay if r["case"]["loan_id"] == loan_id)["case"]["case_id"]

    rows = client.get("/api/records").json()
    by_case: dict[str, set[str]] = {}
    for r in rows:
        if r.get("source_kind"):
            by_case.setdefault(r["case_id"], set()).add(r["source_kind"])
    assert by_case[manual_case] == {"manual"}
    assert by_case[internal_case] == {"internal"}
    assert by_case[replay_case] == {"replay"}
    assert {"manual", "replay", "internal"} <= {r["source_kind"] for r in rows}


def test_manual_notice_record_is_manual_and_case_filter_keeps_source_kind(client):
    acc = client.post(
        "/api/notices",
        json={
            "pass_id": "pass-a",
            "body": CLOSURE,
            "channel": "manual",
            "source_trust": "official",
        },
    ).json()
    case_id = acc["case_id"]
    rows = client.get(f"/api/records?case_id={case_id}").json()
    assert rows and {r["source_kind"] for r in rows} == {"manual"}
    # 출처 표시 없는(사건과 무관한) 기록에는 값을 채우지 않는다
    store = client.app.state.store
    store.record(store.records[0].kind, "사건 없는 기록")
    last = client.get("/api/records").json()[-1]
    assert last["case_id"] is None and last["source_kind"] is None
