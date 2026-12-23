"""P0-B 선결제 예방: 02-02 이용 속도 예측 · 02-08 선결제 전 체크리스트 · 03-06 시간 비용 정책 표."""


def _make_pass(client, pass_id, **kw):
    contract = {
        "product_name": "20회 이용권",
        "total_sessions": 20,
        "price": 1_000_000,
        "signed_on": "2026-11-20",
        "expires_on": "2027-01-10",
        **kw.pop("contract", {}),
    }
    usage = {"used_sessions": 0, **kw.pop("usage", {})}
    payload = {
        "pass_id": pass_id,
        "business": {"name": "T필라테스", "branch": "본점"},
        "contract": contract,
        "payment": {"method": "cash", "amount": contract["price"], "paid_on": "2026-11-20"},
        "usage": usage,
        **kw,
    }
    r = client.post("/api/passes", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _use(client, pass_id, used, on):
    r = client.post(f"/api/passes/{pass_id}/usage", json={"used_sessions": used, "on": on})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- 02-02
def test_usage_pace_predicts_likely_unused_with_real_usage_log(client):
    _make_pass(client, "pace-slow", contract={"expires_on": "2027-01-10"})
    _use(client, "pace-slow", 2, "2026-12-01")
    _use(client, "pace-slow", 6, "2026-12-11")
    r = client.get("/api/passes/pace-slow/usage-pace?as_of=2026-12-22")
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["status"] == "likely_unused" and p["method"] == "usage_log_rate"
    assert p["sample"] == {"events": 2, "span_days": 10, "used_in_span": 4}
    assert p["rate_per_week"] == 2.8
    assert p["days_left"] == 19 and p["will_exhaust_before_expiry"] is False
    assert p["projected_unused_sessions"] == 6.4
    assert p["projected_unused_value"] == 300_000
    assert p["exhaust_on"] is None
    assert "6.4회" in p["message"] and p["confidence"] == "medium"


def test_usage_pace_predicts_exhaustion_before_expiry(client):
    _make_pass(client, "pace-fast", contract={"expires_on": "2027-01-30"})
    _use(client, "pace-fast", 3, "2026-12-01")
    _use(client, "pace-fast", 13, "2026-12-11")
    p = client.get("/api/passes/pace-fast/usage-pace?as_of=2026-12-22").json()
    assert p["status"] == "likely_exhaust" and p["will_exhaust_before_expiry"] is True
    assert p["rate_per_week"] == 7.0
    assert p["exhaust_on"] == "2026-12-29"
    assert p["projected_unused_sessions"] == 0.0 and p["projected_unused_value"] == 0


def test_usage_pace_stays_silent_when_history_is_insufficient_or_expiry_missing(client):
    _make_pass(
        client,
        "pace-insufficient",
        contract={"total_sessions": 10, "expires_on": "2027-02-01", "signed_on": "2026-12-01"},
    )
    p = client.get("/api/passes/pace-insufficient/usage-pace?as_of=2026-12-22").json()
    assert p["status"] == "insufficient_data" and p["method"] is None
    assert "projected_unused_sessions" not in p and "rate_per_week" not in p
    assert "예측하지 않아요" in p["message"]

    # 만료일이 없는 기존 이용권(pass-a)은 예측하지 않는다
    no_expiry = client.get("/api/passes/pass-a/usage-pace?as_of=2026-12-22").json()
    assert no_expiry["status"] == "unknown" and no_expiry["reason"] == "no_expiry_date"

    missing = client.get("/api/passes/nope/usage-pace?as_of=2026-12-22")
    assert missing.status_code == 404


def test_usage_pace_falls_back_to_contract_elapsed_rate(client):
    _make_pass(
        client,
        "pace-fallback",
        contract={
            "total_sessions": 40,
            "price": 2_000_000,
            "signed_on": "2026-11-20",
            "expires_on": "2027-01-31",
        },
        usage={"used_sessions": 10, "last_used_on": "2026-12-10"},
    )
    p = client.get("/api/passes/pace-fallback/usage-pace?as_of=2026-12-22").json()
    assert p["method"] == "contract_elapsed_rate"
    assert p["sample"]["span_days"] == 20 and p["sample"]["used_in_span"] == 10
    assert p["rate_per_week"] == 3.5 and p["status"] == "likely_unused"
    assert p["projected_unused_sessions"] == 10.0


# ---------------------------------------------------------------- 02-08
def test_prepay_checklist_adds_conditional_items_and_biz_status(client):
    r = client.get(
        "/api/prepay/checklist",
        params={
            "business_name": "A필라테스",
            "biz_reg_no": "000-00-00001",
            "price": 1_000_000,
            "months": 3,
        },
    )
    assert r.status_code == 200, r.text
    c = r.json()
    ids = [i["id"] for i in c["items"]]
    for always in ("refund_clause", "identity", "biz_status", "guarantee", "period", "receipt"):
        assert always in ids
    assert "installment" in ids and "large_amount" in ids
    assert (
        c["biz_status"]["ok"] is True
        and c["biz_status_label"] == "연습용 조회 · 계속사업(정상 영업)"
    )
    assert c["warning"] is None and c["count"] == len(c["items"])

    # 폐업으로 조회되는 가상 번호는 가장 앞에 경고 항목이 붙는다
    closed = client.get("/api/prepay/checklist", params={"biz_reg_no": "000-00-00002"}).json()
    assert closed["biz_status"]["status"] == "closed"
    assert closed["warning"] and "폐업" in closed["warning"]
    assert closed["items"][0]["id"] == "biz_status_warning"
    assert closed["items"][0]["risk"] == "closed"

    # 소액·할부 아님 → 조건부 항목이 붙지 않는다
    small = client.get(
        "/api/prepay/checklist", params={"price": 100_000, "months": 1, "method": "cash"}
    ).json()
    ids = [i["id"] for i in small["items"]]
    assert "installment" not in ids and "large_amount" not in ids
    assert small["biz_status"] is None and "warning" not in small


def test_time_cost_policy_table(client):
    r = client.get("/api/policies/time-cost")
    assert r.status_code == 200
    t = r.json()
    assert t["silent_threshold_krw"] == 10_000
    assert t["effort_minutes"]["business"] == 30 and t["effort_minutes"]["consumer_agency"] == 90
    assert t["user_choice_remains"] is True and len(t["rule"]) >= 3
