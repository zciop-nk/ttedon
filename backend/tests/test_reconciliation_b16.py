"""B16 정산 대사 골격 — PG 정산 CSV 업로드·목록 ↔ 내부 결제 기록 결정형 대조.

외부 PG 호출 없음: CSV를 올리고 내부 결제 기록(테스트 모드 결제)과 비교만 한다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.billing import reconciliation as recon
from app.billing.store import BillingRegistry
from app.config import get_settings
from app.main import app
from app.session import SessionCreateLimiter, SessionRegistry

FIX = Path(__file__).parent / "fixtures"
ADMIN = {"x-admin-token": "test-admin-token"}


@pytest.fixture
def recon_env(monkeypatch):
    old = {
        key: getattr(app.state, key, None)
        for key in ("sessions", "session_limiter", "billing_registry")
    }
    app.state.sessions = SessionRegistry(FIX, ttl_s=3600, max_sessions=100, seed_fixtures=False)
    app.state.session_limiter = SessionCreateLimiter(limit=1000, window_s=600)
    app.state.billing_registry = BillingRegistry()
    monkeypatch.setattr(get_settings(), "usage_admin_token", "test-admin-token")
    monkeypatch.setattr(get_settings(), "payment_test_mode", True)
    try:
        yield app.state.billing_registry
    finally:
        for key, value in old.items():
            setattr(app.state, key, value)


def _guest() -> TestClient:
    c = TestClient(app)
    assert c.post("/api/session").status_code == 201
    return c


def _paid_payment(c: TestClient, key: str, plan_id: str = "report_single") -> dict:
    created = c.post("/api/billing/payments", json={"plan_id": plan_id, "idempotency_key": key})
    assert created.status_code == 201, created.text
    pid = created.json()["payment_id"]
    approved = c.post(f"/api/billing/payments/{pid}/approve")
    assert approved.status_code == 200, approved.text
    return approved.json()


def _upload(c: TestClient, text: str, headers: dict | None = None, name: str = "settlement.csv"):
    return c.post(
        "/api/admin/reconciliation/settlements",
        headers=ADMIN if headers is None else headers,
        files={"file": (name, text.encode("utf-8"), "text/csv")},
    )


def test_reconciliation_requires_admin_key_and_disables_cache(recon_env, monkeypatch):
    c = _guest()
    for headers in ({}, {"x-admin-token": "wrong"}):
        r = c.get("/api/admin/reconciliation", headers=headers)
        assert r.status_code == 403 and r.json()["error"] == "admin_required"
        up = _upload(c, "payment_id,amount_krw\np1,2900\n", headers=headers)
        assert up.status_code == 403 and up.json()["error"] == "admin_required"
        run = c.post("/api/admin/reconciliation/run", headers=headers)
        assert run.status_code == 403 and run.json()["error"] == "admin_required"

    ok = c.get("/api/admin/reconciliation", headers=ADMIN)
    assert ok.status_code == 200
    assert ok.headers["cache-control"] == "no-store"
    body = ok.json()
    assert body["payment_connected"] is False
    assert body["settlement_batch_count"] == 0
    assert body["latest_run"] is None
    assert body["pg_api_called"] is False
    assert body["hypothesis"] is True

    monkeypatch.setattr(get_settings(), "usage_admin_token", "")
    missing = c.get("/api/admin/reconciliation", headers={"x-admin-token": ""})
    assert missing.status_code == 503 and missing.json()["error"] == "admin_not_configured"


def test_run_without_any_settlement_batch_is_rejected(recon_env):
    c = _guest()
    r = c.post("/api/admin/reconciliation/run", headers=ADMIN)
    assert r.status_code == 409
    assert r.json()["error"] == "settlement_required"


def test_upload_validates_required_columns_rows_and_duplicates(recon_env):
    c = _guest()
    no_header = _upload(c, "p1,2900\n")
    assert no_header.status_code == 422
    assert no_header.json()["error"] == "invalid_settlement_csv"
    assert "amount_krw" in no_header.json()["missing_columns"]

    empty = _upload(c, "   \n")
    assert empty.status_code == 422 and empty.json()["error"] == "invalid_settlement_csv"

    header_only = _upload(c, "payment_id,amount_krw\n")
    assert header_only.status_code == 422

    bad_amount = _upload(c, "payment_id,amount_krw\npay-1,abc\n")
    assert bad_amount.status_code == 422
    assert bad_amount.json()["error"] == "invalid_settlement_row"
    assert bad_amount.json()["row"] == 2

    negative = _upload(c, "payment_id,amount_krw\npay-1,-10\n")
    assert negative.status_code == 422 and negative.json()["error"] == "invalid_settlement_row"

    duplicate = _upload(c, "payment_id,amount_krw\npay-1,2900\npay-1,2900\n")
    assert duplicate.status_code == 422
    assert duplicate.json()["error"] == "duplicate_settlement_row"

    blank_id = _upload(c, "payment_id,amount_krw\n,2900\n")
    assert blank_id.status_code == 422 and blank_id.json()["error"] == "invalid_settlement_row"

    # UTF-8이 아닌 파일
    bad_encoding = c.post(
        "/api/admin/reconciliation/settlements",
        headers=ADMIN,
        files={"file": ("bad.csv", b"\xff\xfe\x00\x01", "text/csv")},
    )
    assert bad_encoding.status_code == 422
    assert bad_encoding.json()["error"] == "invalid_settlement_csv"


def test_upload_accepts_korean_headers_and_commas_and_is_idempotent(recon_env):
    c = _guest()
    csv_text = (
        "\ufeff주문번호,정산금액,거래번호,정산일\n"
        'pay-a,"2,900",tx-a,2026-12-23\n'
        "pay-b,3900원,tx-b,2026-12-23\n"
    )
    first = _upload(c, csv_text, name="pg-settlement.csv")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["created"] is True and body["duplicate"] is False
    assert body["row_count"] == 2
    assert body["total_krw"] == 6800
    assert body["filename"] == "pg-settlement.csv"
    assert body["uploaded_by"] == "admin"
    assert body["rows"][0]["payment_id"] == "pay-a"
    assert body["rows"][0]["amount_krw"] == 2900
    assert body["rows"][0]["pg_tx_id"] == "tx-a"
    assert body["rows"][1]["amount_krw"] == 3900
    batch_id = body["batch_id"]
    assert batch_id.startswith("stl-")

    # 같은 내용을 다시 올리면 처음 배치를 돌려준다(멱등)
    again = _upload(c, csv_text)
    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["batch_id"] == batch_id

    listed = c.get("/api/admin/reconciliation/settlements", headers=ADMIN)
    assert listed.status_code == 200
    assert listed.headers["cache-control"] == "no-store"
    assert listed.json()["count"] == 1
    assert listed.json()["batches"][0]["batch_id"] == batch_id

    detail = c.get(f"/api/admin/reconciliation/settlements/{batch_id}", headers=ADMIN)
    assert detail.status_code == 200
    assert len(detail.json()["rows"]) == 2

    missing = c.get("/api/admin/reconciliation/settlements/stl-nope", headers=ADMIN)
    assert missing.status_code == 404
    assert missing.json()["error"] == "settlement_batch_not_found"


def test_reconcile_classifies_all_four_cases_deterministically(recon_env):
    c = _guest()
    p1 = _paid_payment(c, "recon-paid-1", "report_single")  # 2,900
    p2 = _paid_payment(c, "recon-paid-2", "seller_verified_link")  # 3,900
    p3 = _paid_payment(c, "recon-paid-3", "transfer_package")  # 4,900
    # 대조에서 빠져야 하는 상태: pending(승인 전), failed
    pending = c.post(
        "/api/billing/payments", json={"plan_id": "report_single", "idempotency_key": "recon-p"}
    )
    assert pending.status_code == 201
    failed_created = c.post(
        "/api/billing/payments", json={"plan_id": "report_single", "idempotency_key": "recon-f"}
    )
    assert failed_created.status_code == 201
    assert (
        c.post(f"/api/billing/payments/{failed_created.json()['payment_id']}/fail").status_code
        == 200
    )

    csv_text = "\n".join(
        [
            "payment_id,amount_krw,pg_tx_id,settled_at",
            f"{p1['payment_id']},2900,{p1['pg_tx_id']},2026-12-23",  # 일치
            f"{p2['payment_id']},3800,{p2['pg_tx_id']},2026-12-23",  # 금액불일치(100원 부족)
            "pay-ghost,4900,tx-ghost,2026-12-23",  # 내부누락
        ]
    )
    up = _upload(c, csv_text)
    assert up.status_code == 201, up.text
    batch_id = up.json()["batch_id"]

    run = c.post("/api/admin/reconciliation/run", headers=ADMIN)
    assert run.status_code == 200, run.text
    assert run.headers["cache-control"] == "no-store"
    result = run.json()
    assert result["batch_id"] == batch_id
    assert result["pg_api_called"] is False
    s = result["summary"]
    assert s["settlement_row_count"] == 3
    assert s["internal_paid_count"] == 3  # pending·failed 제외
    assert s["matched_count"] == 1
    assert s["amount_mismatch_count"] == 1
    assert s["internal_missing_count"] == 1
    assert s["pg_missing_count"] == 1  # p3
    assert s["needs_review_count"] == 3
    assert s["settlement_total_krw"] == 2900 + 3800 + 4900
    assert s["internal_total_krw"] == 2900 + 3900 + 4900
    assert s["difference_krw"] == s["settlement_total_krw"] - s["internal_total_krw"]
    assert s["matched_total_krw"] == 2900

    rows = {r["payment_id"]: r for r in result["rows"]}
    assert rows[p1["payment_id"]]["classification"] == "matched"
    assert rows[p1["payment_id"]]["difference_krw"] == 0
    assert rows[p2["payment_id"]]["classification"] == "amount_mismatch"
    assert rows[p2["payment_id"]]["difference_krw"] == 3800 - 3900
    assert rows[p2["payment_id"]]["internal_amount_krw"] == 3900
    assert rows["pay-ghost"]["classification"] == "internal_missing"
    assert rows["pay-ghost"]["internal_amount_krw"] is None
    assert rows[p3["payment_id"]]["classification"] == "pg_missing"
    assert rows[p3["payment_id"]]["settlement_amount_krw"] is None
    # pending·failed 결제는 pg_missing 으로도 나오지 않는다
    assert pending.json()["payment_id"] not in rows
    assert failed_created.json()["payment_id"] not in rows
    assert [r["classification"] for r in result["rows"]][:1] == ["matched"]

    # 같은 배치를 다시 대조해도 분류는 같다(결정형)
    again = c.post(
        "/api/admin/reconciliation/run", headers=ADMIN, json={"batch_id": batch_id}
    ).json()
    assert again["summary"] == result["summary"]
    assert [r["classification"] for r in again["rows"]] == [
        r["classification"] for r in result["rows"]
    ]

    # 화면용 요약에는 마지막 대조 결과가 들어 있다
    overview = c.get("/api/admin/reconciliation", headers=ADMIN).json()
    assert overview["settlement_batch_count"] == 1
    assert overview["internal_paid_count"] == 3
    assert overview["internal_test_mode_count"] == 3
    assert overview["latest_run"]["summary"]["matched_count"] == 1


def test_reconcile_can_match_by_pg_tx_id_when_payment_id_differs(recon_env):
    c = _guest()
    p = _paid_payment(c, "recon-tx-1", "report_single")
    csv_text = f"payment_id,amount_krw,pg_tx_id\npg-order-alias,2900,{p['pg_tx_id']}\n"
    assert _upload(c, csv_text).status_code == 201
    result = c.post("/api/admin/reconciliation/run", headers=ADMIN).json()
    assert result["summary"]["matched_count"] == 1
    assert result["summary"]["pg_missing_count"] == 0
    row = result["rows"][0]
    assert row["classification"] == "matched"
    assert row["matched_by"] == "pg_tx_id"
    assert row["internal_payment_id"] == p["payment_id"]


def test_reconcile_unknown_batch_is_404(recon_env):
    c = _guest()
    r = c.post("/api/admin/reconciliation/run", headers=ADMIN, json={"batch_id": "stl-missing"})
    assert r.status_code == 404
    assert r.json()["error"] == "settlement_batch_not_found"


def test_reconcile_all_matched_reports_zero_difference(recon_env):
    c = _guest()
    p = _paid_payment(c, "recon-all-1", "report_single")
    assert _upload(c, f"payment_id,amount_krw\n{p['payment_id']},2900\n").status_code == 201
    result = c.post("/api/admin/reconciliation/run", headers=ADMIN).json()
    s = result["summary"]
    assert s["matched_count"] == 1 and s["needs_review_count"] == 0
    assert s["difference_krw"] == 0
    assert result["rows"][0]["label"] == "일치"


def test_parse_settlement_csv_rejects_too_many_rows_and_oversized_file(monkeypatch):
    monkeypatch.setattr(recon, "MAX_CSV_BYTES", 20)
    with pytest.raises(recon.ReconciliationError) as big:
        recon.parse_settlement_csv(("payment_id,amount_krw\n" + "p1,2900\n" * 10).encode())
    assert big.value.status == 413 and big.value.code == "settlement_file_too_large"

    monkeypatch.setattr(recon, "MAX_CSV_BYTES", 1_000_000)
    monkeypatch.setattr(recon, "MAX_ROWS", 2)
    with pytest.raises(recon.ReconciliationError) as rows:
        recon.parse_settlement_csv("payment_id,amount_krw\np1,1\np2,2\np3,3\n")
    assert rows.value.status == 413 and rows.value.code == "settlement_file_too_large"
