"""차용 약정 수정(F05-02) · 이자·분할 상환(F05-03).

- PATCH /api/loans/{id}/terms 로 저장한 약정을 화면에서 고친다(버전 충돌 409, 바뀐 것 없음 422)
- POST /api/loans/installment-plan 미리보기 · GET /api/loans/{id}/installment-plan 계획
- 연이율 약정은 회차 시작 시 남은 원금 × 연이율 ÷ 12 로 계산하고, 이자 미확정이면 지어내지 않는다
- 회차 번호로 분할 상환을 기록하고, 같은 회차를 두 번 기록하면 409
"""

from __future__ import annotations

FULL = {
    "principal": 1_000_000,
    "due_on": "2027-01-25",
    "interest_kind": "none_explicit",
    "interest_basis": "fixture-explicit-no-interest",
    "funded": True,
}


def _loan(client, **kw):
    r = client.post("/api/loans", json={**FULL, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _patch(client, loan_id, **body):
    return client.patch(f"/api/loans/{loan_id}/terms", json=body)


# ---------------------------------------------------------------- F05-02 약정 수정


def test_edit_saved_terms_from_screen(client):
    made = _loan(client)
    loan_id = made["loan"]["loan_id"]
    assert made["loan"]["terms_version"] == 1

    r = _patch(
        client,
        loan_id,
        expected_terms_version=1,
        principal=1_200_000,
        due_on="2027-02-10",
        interest_kind="agreed",
        annual_rate_pct=5.0,
        interest_basis="12/20 메신저로 연 5% 약속",
        installment_count=4,
        funded=True,
    )
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["loan"]["terms_version"] == 2
    assert got["loan"]["principal"] == 1_200_000
    assert got["loan"]["due_on"] == "2027-02-10"
    assert got["loan"]["interest"]["kind"] == "agreed"
    assert got["loan"]["interest"]["annual_rate_pct"] == 5.0
    assert got["loan"]["interest"]["basis_ref"] == "12/20 메신저로 연 5% 약속"
    assert got["loan"]["installment_count"] == 4
    assert got["case"]["case"]["decision"] == "ACTION"

    again = client.get(f"/api/loans/{loan_id}").json()
    assert again["loan"]["terms_version"] == 2
    assert again["loan"]["installment_count"] == 4


def test_edit_terms_validates_input_and_version(client):
    loan_id = _loan(client)["loan"]["loan_id"]

    # 이자 약정인데 이율이 없으면 거절
    bad = _patch(
        client,
        loan_id,
        expected_terms_version=1,
        interest_kind="agreed",
        interest_basis="약속",
    )
    assert bad.status_code == 422 and bad.json()["error"] == "invalid_terms"

    # 바뀐 조건이 없으면 422
    same = _patch(client, loan_id, expected_terms_version=1, due_on="2027-01-25")
    assert same.status_code == 422 and same.json()["error"] == "no_change"

    # 그새 다른 곳에서 바꾼 버전이면 409
    stale = _patch(client, loan_id, expected_terms_version=9, due_on="2027-02-10")
    assert stale.status_code == 409 and stale.json()["error"] == "stale"

    # 분할 횟수는 2~120회만
    too_few = _patch(client, loan_id, expected_terms_version=1, installment_count=1)
    assert too_few.status_code == 422


def test_edit_terms_can_clear_installment_plan(client):
    loan_id = _loan(client, installment_count=3)["loan"]["loan_id"]
    r = _patch(client, loan_id, expected_terms_version=1, installment_count=None)
    assert r.status_code == 200, r.text
    assert r.json()["loan"]["installment_count"] is None
    assert r.json()["loan"]["terms_version"] == 2


# ---------------------------------------------------------------- F05-03 이자·분할


def _preview(client, **body):
    payload = {
        "principal": 1_000_000,
        "due_on": "2027-04-25",
        "interest_kind": "agreed",
        "annual_rate_pct": 12.0,
        "interest_basis": "연 12% 약속",
        "installment_count": 4,
        **body,
    }
    return client.post("/api/loans/installment-plan", json=payload)


def test_installment_preview_with_interest(client):
    r = _preview(client)
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["status"] == "ok"
    assert plan["installment_count"] == 4
    assert plan["total_interest"] == 25_000  # 10,000 + 7,500 + 5,000 + 2,500
    assert plan["total_amount"] == 1_025_000
    assert [row["due_on"] for row in plan["rows"]] == [
        "2027-01-25",
        "2027-02-25",
        "2027-03-25",
        "2027-04-25",
    ]
    assert [row["principal"] for row in plan["rows"]] == [250_000] * 4
    assert [row["interest"] for row in plan["rows"]] == [10_000, 7_500, 5_000, 2_500]
    assert [row["total"] for row in plan["rows"]] == [260_000, 257_500, 255_000, 252_500]
    assert [row["remaining_principal_after"] for row in plan["rows"]] == [
        750_000,
        500_000,
        250_000,
        0,
    ]
    assert all(row["status"] == "unpaid" for row in plan["rows"])


def test_installment_preview_splits_remainder_and_clamps_month_end(client):
    r = _preview(
        client,
        principal=100,
        due_on="2027-03-31",
        interest_kind="none_explicit",
        annual_rate_pct=None,
        installment_count=3,
    )
    assert r.status_code == 200, r.text
    plan = r.json()
    assert [row["principal"] for row in plan["rows"]] == [34, 33, 33]
    assert sum(row["principal"] for row in plan["rows"]) == 100
    assert [row["interest"] for row in plan["rows"]] == [0, 0, 0]
    assert plan["total_interest"] == 0
    assert [row["due_on"] for row in plan["rows"]] == [
        "2027-01-31",
        "2027-02-28",
        "2027-03-31",
    ]


def test_installment_preview_does_not_invent_interest_when_unknown(client):
    r = _preview(client, interest_kind="unknown", annual_rate_pct=None, interest_basis=None)
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["status"] == "interest_unknown"
    assert plan["total_interest"] is None and plan["total_amount"] is None
    assert all(row["interest"] is None and row["total"] is None for row in plan["rows"])
    # 원금은 그래도 나눠 보여 준다
    assert sum(row["principal"] for row in plan["rows"]) == 1_000_000


def test_installment_preview_rejects_bad_input(client):
    assert _preview(client, installment_count=1).status_code == 422
    no_rate = _preview(client, annual_rate_pct=None)
    assert no_rate.status_code == 422 and no_rate.json()["error"] == "invalid_terms"


def test_agreed_interest_installment_loan_and_repayment_by_installment_no(client):
    made = _loan(
        client,
        principal=1_000_000,
        due_on="2027-04-25",
        interest_kind="agreed",
        annual_rate_pct=12.0,
        interest_basis="연 12% 약속",
        installment_count=4,
    )
    loan_id = made["loan"]["loan_id"]
    assert made["loan"]["status"] == "active"

    plan = client.get(f"/api/loans/{loan_id}/installment-plan").json()
    assert plan["installment_count"] == 4 and plan["paid_count"] == 0
    first = plan["rows"][0]
    assert (first["principal"], first["interest"], first["total"]) == (250_000, 10_000, 260_000)

    # 1회차를 원금·이자 배분과 함께 기록
    paid = client.post(
        f"/api/loans/{loan_id}/repayments",
        json={
            "amount": first["total"],
            "on": "2027-01-25",
            "evidence_ref": "은행 앱 이체 1/25",
            "principal_applied": first["principal"],
            "interest_applied": first["interest"],
            "installment_no": 1,
        },
    )
    assert paid.status_code == 200, paid.text
    assert paid.json()["balance"] == 750_000
    assert paid.json()["loan"]["repayments"][0]["installment_no"] == 1
    assert paid.json()["loan"]["repayments"][0]["principal_applied"] == 250_000
    assert paid.json()["loan"]["repayments"][0]["interest_applied"] == 10_000

    after = client.get(f"/api/loans/{loan_id}/installment-plan").json()
    assert after["paid_count"] == 1 and after["paid_principal"] == 250_000
    assert after["rows"][0]["status"] == "paid" and after["rows"][1]["status"] == "unpaid"

    # 같은 회차를 다시 기록하면 409
    dup = client.post(
        f"/api/loans/{loan_id}/repayments",
        json={
            "amount": first["total"],
            "on": "2027-01-26",
            "evidence_ref": "다시 찍은 캡처",
            "principal_applied": first["principal"],
            "interest_applied": first["interest"],
            "installment_no": 1,
        },
    )
    assert dup.status_code == 409 and dup.json()["error"] == "duplicate_installment"

    # 없는 회차는 422
    out_of_range = client.post(
        f"/api/loans/{loan_id}/repayments",
        json={
            "amount": 252_500,
            "on": "2027-02-25",
            "evidence_ref": "이체 2/25",
            "principal_applied": 250_000,
            "interest_applied": 2_500,
            "installment_no": 5,
        },
    )
    assert out_of_range.status_code == 422
    assert out_of_range.json()["error"] == "invalid_installment_no"


def test_installment_plan_requires_installment_loan(client):
    loan_id = _loan(client)["loan"]["loan_id"]
    r = client.get(f"/api/loans/{loan_id}/installment-plan")
    assert r.status_code == 422 and r.json()["error"] == "no_installment_plan"


def test_repayment_without_installment_count_rejects_installment_no(client):
    loan_id = _loan(client)["loan"]["loan_id"]
    r = client.post(
        f"/api/loans/{loan_id}/repayments",
        json={
            "amount": 100_000,
            "on": "2027-01-10",
            "evidence_ref": "이체 내역",
            "installment_no": 1,
        },
    )
    assert r.status_code == 422 and r.json()["error"] == "invalid_installment_no"
