"""F12-05 중복 구매 경고 — 겹치는 이용권 구매 경고 (업종·기간·잔여 기준).

- 같은 업종 + 기간이 겹치고 남은 횟수가 있으면 warn
- 남은 횟수를 모르거나 만료일을 모르면 단정하지 않고 caution
- 같은 업체면 업종이 달라도 겹침을 알린다
- 기간이 지났거나 남은 횟수가 0인 이용권은 보지 않는다
- 저장·결제·알림 없음 (읽기 전용)
"""

from __future__ import annotations

from app.passes.duplicate import infer_industry, normalize_industry

AS_OF = "2027-01-01"


def _pass(
    client,
    pass_id: str,
    *,
    name: str = "C필라테스",
    branch: str = "망원점",
    product: str = "20회 이용권",
    total: int | None = 20,
    used: int | None = 5,
    expires_on: str | None = "2027-02-28",
) -> None:
    contract: dict = {
        "product_name": product,
        "total_sessions": total,
        "price": 600_000,
        "signed_on": "2026-12-01",
    }
    if expires_on is not None:
        contract["expires_on"] = expires_on
    body = {
        "pass_id": pass_id,
        "business": {"business_id": f"biz-{pass_id}", "name": name, "branch": branch},
        "contract": contract,
        "payment": {"method": "bank_transfer", "amount": 600_000, "paid_on": "2026-12-01"},
        "usage": {"used_sessions": used},
    }
    r = client.post("/api/passes", json=body)
    assert r.status_code == 201, r.text


def _check(client, **body):
    payload = {
        "industry": "필라테스",
        "start_on": AS_OF,
        "expires_on": "2027-03-31",
        "as_of": AS_OF,
        **body,
    }
    return client.post("/api/passes/duplicate-check", json=payload)


def test_same_industry_overlap_warns_with_remaining_and_days(client):
    _pass(client, "pass-dup-1")
    r = _check(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["level"] == "warn" and body["strong_warning"] is True
    hit = next(w for w in body["warnings"] if w["pass_id"] == "pass-dup-1")
    assert hit["severity"] == "warn" and hit["code"] == "same_industry_overlap"
    assert hit["remaining_sessions"] == 15
    assert hit["overlap_days"] == 59  # 1/1~2/28
    assert "15회" in hit["message"] and "59일" in hit["message"]
    # 안내 문구·근거가 함께 온다
    assert body["note"] and body["basis"]["remaining"]
    assert body["candidate"]["industry_normalized"] == "필라테스"
    assert "same_industry_or_business_overlap" in body["rules"]


def test_different_industry_does_not_warn(client):
    _pass(client, "pass-dup-1")
    r = _check(client, industry="요가")
    body = r.json()
    assert body["level"] == "ok" and body["warning"] is False
    assert all(w["pass_id"] != "pass-dup-1" for w in body["warnings"])
    assert body["rules"] == ["no_overlap"]


def test_same_business_warns_even_with_other_industry(client):
    _pass(client, "pass-dup-1", name="C필라테스", branch="망원점")
    r = _check(client, industry="요가", business_name="C필라테스")
    body = r.json()
    hit = next(w for w in body["warnings"] if w["pass_id"] == "pass-dup-1")
    assert hit["code"] == "same_business_overlap" and hit["severity"] == "warn"
    assert hit["business_match"] is True and hit["industry_match"] is False


def test_remaining_unknown_is_caution_not_warn(client):
    _pass(client, "pass-dup-unknown", name="D필라테스", total=None)
    body = _check(client).json()
    hit = next(w for w in body["warnings"] if w["pass_id"] == "pass-dup-unknown")
    assert hit["severity"] == "caution" and hit["code"] == "remaining_unknown"
    assert hit["remaining_known"] is False and hit["remaining_sessions"] is None
    assert "remaining_unknown" in body["rules"]


def test_expiry_unknown_is_caution_not_warn(client):
    _pass(client, "pass-dup-noexpiry", name="E필라테스", expires_on=None)
    body = _check(client).json()
    hit = next(w for w in body["warnings"] if w["pass_id"] == "pass-dup-noexpiry")
    assert hit["severity"] == "caution" and hit["code"] == "period_unknown"
    assert hit["overlap_days"] is None


def test_expired_and_used_up_passes_are_ignored(client):
    _pass(client, "pass-dup-expired", name="F필라테스", expires_on="2026-11-30")
    _pass(client, "pass-dup-done", name="G필라테스", used=20)
    body = _check(client).json()
    ids = {w["pass_id"] for w in body["warnings"]}
    assert "pass-dup-expired" not in ids and "pass-dup-done" not in ids


def test_period_not_overlapping_does_not_warn(client):
    _pass(client, "pass-dup-1", expires_on="2027-02-28")
    body = _check(client, start_on="2027-03-01", expires_on="2027-03-31").json()
    assert all(w["pass_id"] != "pass-dup-1" for w in body["warnings"])


def test_invalid_period_is_rejected(client):
    r = _check(client, start_on="2027-03-01", expires_on="2027-02-01")
    assert r.status_code == 422 and r.json()["error"] == "invalid_period"


def test_duplicate_check_is_read_only(client):
    _pass(client, "pass-dup-1")
    passes_before = len(client.get("/api/passes").json())
    notifications_before = len(client.get("/api/notifications").json()["items"])
    assert _check(client).status_code == 200
    assert len(client.get("/api/passes").json()) == passes_before
    assert len(client.get("/api/notifications").json()["items"]) == notifications_before


def test_industry_inference():
    assert infer_industry("A필라테스 연남점 40회 이용권") == "필라테스"
    assert infer_industry("Pilates Studio 10회") == "필라테스"
    assert infer_industry("헬스장 3개월권") == "헬스"
    assert infer_industry("요가 수업 20회") == "요가"
    assert infer_industry("알 수 없는 가게") is None
    assert normalize_industry("pilates") == "필라테스"
    assert normalize_industry("  바둑  ") == "바둑"
