"""본전 영수증 · 계약 생애주기 타임라인 API — 결정형 수치·확인/추정 분리·실제 기록만."""

from __future__ import annotations

from tests.test_flow import CLOSURE, client, drafts, notice  # noqa: F401

AS_OF = "2026-12-22"


def _receipt(c, pass_id: str = "pass-a", as_of: str = AS_OF) -> dict:
    r = c.get(f"/api/passes/{pass_id}/receipt", params={"as_of": as_of})
    assert r.status_code == 200, r.text
    return r.json()


def _lifecycle(c, pass_id: str, as_of: str | None = None) -> dict:
    params = {"as_of": as_of} if as_of else None
    r = c.get(f"/api/passes/{pass_id}/lifecycle", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _create_lc_pass(c) -> dict:
    body = {
        "pass_id": "pass-lc",
        "business": {"name": "A필라테스", "branch": "연남점"},
        "contract": {
            "product_name": "10회 이용권",
            "total_sessions": 10,
            "price": 1_000_000,
            "signed_on": "2026-12-01",
            "expires_on": "2026-12-31",
        },
        "payment": {
            "method": "card_lump_sum",
            "amount": 1_000_000,
            "paid_on": "2026-12-01",
            "card_label": "가상카드",
        },
        "usage": {"used_sessions": 2, "last_used_on": "2026-12-05"},
    }
    r = c.post("/api/passes", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_receipt_separates_confirmed_and_estimated_without_combining(client):  # noqa: F811
    body = _receipt(client)
    assert body["schema_version"] == "pass_receipt.v1"
    assert body["kind"] == "pass_breakeven_receipt" and body["title"] == "본전 영수증"
    assert body["document_no"] == f"RCPT-pass-a-{AS_OF.replace('-', '')}"
    assert body["as_of"] == AS_OF and body["pass_id"] == "pass-a"
    assert body["business_name"] == "A필라테스 연남점" and body["product_name"] == "40회 이용권"

    # --- 확인된 사실: 실제 결제·계약·사용
    confirmed = body["confirmed"]
    payment = confirmed["payment"]
    assert payment["amount_krw"] == 2_400_000 and payment["method"] == "card_installment"
    assert payment["method_label"] == "카드 할부" and payment["paid_on"] == "2026-09-20"
    assert payment["installment"] == {
        "months": 6,
        "paid_count": 2,
        "next_billing_on": "2026-12-25",
    }
    assert payment["verification"] == "confirmed" and payment["source"] == "pass.payment"
    contract = confirmed["contract"]
    assert (contract["total_sessions"], contract["price_krw"], contract["version"]) == (
        40,
        2_400_000,
        1,
    )
    assert contract["signed_on"] == "2026-09-20" and contract["expires_on"] is None
    usage = confirmed["usage"]
    assert (usage["used_sessions"], usage["remaining_sessions"]) == (8, 32)
    assert usage["last_used_on"] == "2026-12-10" and usage["usage_log_count"] == 0
    assert usage["verification"] == "confirmed"
    assert confirmed["refunds"]["items"] == [] and confirmed["resolutions"] == []

    # --- 회당 단가 (결정형): 240만÷40=6만 / 실제 사용 8회 기준 30만
    per = body["per_session"]
    assert per["payment_per_session_krw"] == 60_000
    assert per["contract_per_session_krw"] == 60_000
    assert per["realized_per_session_krw"] == 300_000
    assert per["verification"] == "confirmed"

    # --- 본전: 8/40 = 20%, 만료일이 없어 주당 필요 횟수는 지어내지 않는다
    be = body["break_even"]
    assert (be["target_sessions"], be["used_sessions"]) == (40, 8)
    assert be["remaining_sessions_to_break_even"] == 32
    assert be["progress_pct"] == 20 and be["achieved"] is False
    assert be["weekly_uses_required"] is None and be["possible_before_expiry"] is None
    assert "만료일이 없어" in be["basis"]

    # --- 절약(확인) 과 추정 가치 분리
    savings = body["savings"]
    assert savings["confirmed_savings_krw"] == 0 and savings["price_difference_krw"] == 0
    assert savings["estimated_used_value_krw"] == 480_000  # 60,000 × 8
    assert savings["estimated_remaining_value_krw"] == 1_920_000  # 60,000 × 32
    assert savings["mixed_total_allowed"] is False

    # --- 소멸 위험은 추정(estimated)이고 확인과 섞지 않는다. 만료일 없으면 만들지 않는다
    risk = body["expiry_risk"]
    assert risk["expires_on"] is None and risk["days_left"] is None and risk["expired"] is None
    assert risk["max_risk_if_unused_krw"] is None
    assert risk["horizon_30d"]["verification"] == "estimated"
    assert risk["horizon_30d"]["confirmed"] is False
    assert risk["horizon_30d"]["estimated_loss_krw"] is None
    assert risk["horizon_30d"]["expires_within_horizon"] is False
    assert risk["horizon_90d"]["estimated_loss_krw"] is None
    assert risk["verification"] == "estimated" and risk["confirmed"] is False
    assert risk["nonexpiring_note"] is not None

    # --- C안 장부 행: 확인 2 행 + 추정 2 행, 합산 금지
    ledger = body["ledger"]
    assert [r["id"] for r in ledger] == [
        "actual_payment",
        "contract_price",
        "used_value_estimate",
        "remaining_value_estimate",
    ]
    assert [r["verification"] for r in ledger] == [
        "confirmed",
        "confirmed",
        "estimated",
        "estimated",
    ]
    assert [r["amount_krw"] for r in ledger] == [2_400_000, 2_400_000, 480_000, 1_920_000]
    assert body["totals_policy"]["combined_total_allowed"] is False
    assert body["totals_policy"]["estimated_total_krw"] is None
    assert body["totals_policy"]["actual_payment_krw"] == 2_400_000
    assert "total_krw" not in body  # 합계 필드 자체를 만들지 않는다

    # --- 확인 근거 분리: 확인 3건 + 추정 1건
    evidence = {e["id"]: e for e in body["evidence"]}
    assert set(evidence) == {
        "pass.contract",
        "pass.payment",
        "pass.usage",
        "expiry_risk_estimate",
    }
    assert evidence["pass.payment"]["verification"] == "confirmed"
    assert evidence["pass.contract"]["verification"] == "confirmed"
    assert evidence["pass.usage"]["verification"] == "confirmed"
    assert evidence["expiry_risk_estimate"]["verification"] == "estimated"
    assert all(e["verification"] in ("confirmed", "estimated") for e in body["evidence"])

    # --- 같은 입력이면 같은 수치 (issued_at만 다르다)
    again = _receipt(client)
    for key in ("pass", "confirmed", "per_session", "break_even", "savings", "expiry_risk"):
        assert again[key] == body[key], key
    assert again["ledger"] == body["ledger"] and again["evidence"] == body["evidence"]

    # --- 없는 이용권은 404
    missing = client.get("/api/passes/pass-nope/receipt")
    assert missing.status_code == 404 and missing.json()["error"] == "pass_not_found"


def test_receipt_actual_payment_vs_contract_price_savings_and_expiry_risk(client):  # noqa: F811
    r = client.post(
        "/api/passes",
        json={
            "pass_id": "pass-r2",
            "business": {"name": "B요가", "branch": "역삼점"},
            "contract": {
                "product_name": "20회 이용권",
                "total_sessions": 20,
                "price": 1_200_000,
                "signed_on": "2026-12-01",
                "expires_on": "2026-12-31",
            },
            "payment": {
                "method": "card_lump_sum",
                "amount": 1_000_000,
                "paid_on": "2026-12-01",
                "card_label": "가상카드",
            },
            "usage": {"used_sessions": 5, "last_used_on": "2026-12-10"},
        },
    )
    assert r.status_code == 201, r.text
    body = _receipt(client, "pass-r2")
    pc = body["pass"]
    assert pc["total_sessions"] == 20 and pc["used_sessions"] == 5
    assert pc["remaining_sessions"] == 15 and pc["days_left"] == 9 and pc["expired"] is False

    # 실제 결제 1,000,000 과 계약서상 1,200,000 을 따로 — 차액 200,000 은 확인된 절약
    assert body["confirmed"]["payment"]["amount_krw"] == 1_000_000
    assert body["confirmed"]["contract"]["price_krw"] == 1_200_000
    per = body["per_session"]
    assert per["payment_per_session_krw"] == 50_000  # 1,000,000 ÷ 20
    assert per["contract_per_session_krw"] == 60_000  # 1,200,000 ÷ 20
    assert per["realized_per_session_krw"] == 200_000  # 1,000,000 ÷ 5
    savings = body["savings"]
    assert savings["confirmed_savings_krw"] == 200_000
    assert savings["price_difference_krw"] == 200_000
    assert savings["estimated_used_value_krw"] == 250_000  # 50,000 × 5
    assert savings["estimated_remaining_value_krw"] == 750_000  # 50,000 × 15

    # 본전: 남은 15회 ÷ 만료까지 9일(약 1.29주) → 주당 11.67회, 현재 속도(3.89회)로는 부족
    be = body["break_even"]
    assert be["progress_pct"] == 25 and be["achieved"] is False
    assert be["remaining_sessions_to_break_even"] == 15
    assert be["weekly_uses_required"] == 11.67
    assert be["possible_before_expiry"] is False
    assert "만료까지 9일" in be["basis"]

    # 소멸 위험(추정): 계약 경과 9일 동안 5회 사용(주 3.89회) → 만료까지 9일이면 5회 더 써서
    # 10회 소멸 예상
    risk = body["expiry_risk"]
    assert risk["expires_on"] == "2026-12-31" and risk["days_left"] == 9
    assert risk["expired"] is False and risk["pace_source"] == "contract_elapsed"
    assert risk["pace_weekly_uses"] == 3.89
    assert risk["max_risk_if_unused_krw"] == 750_000
    assert risk["horizon_30d"]["expires_within_horizon"] is True
    assert risk["horizon_30d"]["at_risk_sessions"] == 10.0
    assert risk["horizon_30d"]["estimated_loss_krw"] == 500_000
    assert risk["horizon_30d"]["verification"] == "estimated"
    assert risk["horizon_90d"]["estimated_loss_krw"] == 500_000
    assert risk["verification"] == "estimated" and risk["confirmed"] is False

    ledger = {row["id"]: row for row in body["ledger"]}
    assert set(ledger) == {
        "actual_payment",
        "contract_price",
        "used_value_estimate",
        "remaining_value_estimate",
        "expiry_risk_90d",
    }
    assert ledger["actual_payment"]["amount_krw"] == 1_000_000
    assert ledger["contract_price"]["amount_krw"] == 1_200_000
    assert "200,000원" in ledger["contract_price"]["basis"]
    assert ledger["expiry_risk_90d"]["amount_krw"] == 500_000
    assert ledger["expiry_risk_90d"]["verification"] == "estimated"
    # 등록 시 계약 스냅샷 v1 이 근거에 들어간다
    evidence = {e["id"]: e for e in body["evidence"]}
    assert evidence["contract_snapshot"]["versions"] == [1]

    # 만료일이 지난 기준일이면 남은 15회 전부가 소멸 위험(확정 아님, 추정)
    after = _receipt(client, "pass-r2", as_of="2027-01-05")
    assert after["pass"]["days_left"] == -5 and after["pass"]["expired"] is True
    r30 = after["expiry_risk"]["horizon_30d"]
    assert r30["at_risk_sessions"] == 15.0 and r30["estimated_loss_krw"] == 750_000
    assert "이미 5일 지나" in r30["basis"]
    assert after["break_even"]["possible_before_expiry"] is False


def test_receipt_pdf_reuses_renderer(client):  # noqa: F811
    receipt = _receipt(client)
    pdf = client.get("/api/passes/pass-a/receipt.pdf", params={"as_of": AS_OF})
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["cache-control"] == "no-store"
    assert pdf.headers["x-receipt-document"] == receipt["document_no"]
    assert "ttedon-receipt-pass-a.pdf" in pdf.headers["content-disposition"]
    assert pdf.content.startswith(b"%PDF") and len(pdf.content) > 2_000
    # 숫자가 들어간 PDF가 정상 생성(빈 렌더 아님)
    assert b"%%EOF" in pdf.content[-64:]

    missing = client.get("/api/passes/pass-nope/receipt.pdf")
    assert missing.status_code == 404 and missing.json()["error"] == "pass_not_found"


def test_receipt_does_not_fabricate_missing_values(client):  # noqa: F811
    # pass-x: 총 횟수를 모르는 이용권 (픽스처)
    body = _receipt(client, "pass-x")
    assert body["confirmed"]["contract"]["total_sessions"] is None
    assert body["pass"]["remaining_sessions"] is None
    per = body["per_session"]
    assert per["payment_per_session_krw"] is None
    assert per["contract_per_session_krw"] is None
    # 지금까지 사용 횟수(8)는 있어 실제 사용 기준 단가는 계산된다
    assert per["realized_per_session_krw"] == 300_000
    be = body["break_even"]
    assert be["progress_pct"] is None and be["achieved"] is None
    assert be["remaining_sessions_to_break_even"] is None
    assert "몰라" in be["basis"]
    savings = body["savings"]
    assert savings["estimated_used_value_krw"] is None
    assert savings["estimated_remaining_value_krw"] is None
    risk = body["expiry_risk"]
    assert risk["horizon_30d"]["estimated_loss_krw"] is None
    assert risk["max_risk_if_unused_krw"] is None
    # 계산할 수 없는 추정 행은 장부에 만들지 않는다
    assert [row["id"] for row in body["ledger"]] == ["actual_payment", "contract_price"]


def test_lifecycle_shows_only_real_records_no_fake_events(client):  # noqa: F811
    body = _lifecycle(client, "pass-a", AS_OF)
    assert body["schema_version"] == "pass_lifecycle.v1"
    assert body["document_no"] == f"LIFE-pass-a-{AS_OF.replace('-', '')}"
    assert body["as_of"] == AS_OF and body["pass_id"] == "pass-a"
    timeline = body["timeline"]
    assert body["event_count"] == len(timeline) == 3
    assert [e["type"] for e in timeline] == [
        "contract_signed",
        "payment_paid",
        "usage_recorded",
    ]
    assert [e["stage"] for e in timeline] == ["registered", "registered", "usage"]
    assert [e["at"] for e in timeline] == [
        "2026-09-20T00:00:00+09:00",
        "2026-09-20T00:00:00+09:00",
        "2026-12-10T00:00:00+09:00",
    ]
    assert body["counts_by_stage"]["registered"] == 2 and body["counts_by_stage"]["usage"] == 1
    # 기록이 없는 단계는 0으로 비워 둔다 (가짜 이벤트 0)
    for stage in ("pause_extend", "notice_change", "transfer", "refund", "payment", "expiry"):
        assert body["counts_by_stage"][stage] == 0
        assert stage in body["empty_stages"]
    assert body["sources_with_events"] == ["pass"]
    assert "usage_log" in body["sources_checked"] and "case" in body["sources_checked"]
    # 모든 항목이 실제 근거(출처)를 가진다
    for item in timeline:
        assert item["verification"] == "confirmed"
        assert item["source"]["kind"] == "pass"
        assert item["source"]["field"] in {
            "contract.signed_on",
            "payment.paid_on",
            "usage.last_used_on",
        }
    assert "notice" not in " ".join(e["type"] for e in timeline)
    assert "refund" not in " ".join(e["type"] for e in timeline)
    assert "transfer" not in " ".join(e["type"] for e in timeline)

    missing = client.get("/api/passes/pass-nope/lifecycle")
    assert missing.status_code == 404 and missing.json()["error"] == "pass_not_found"


def test_lifecycle_reflects_real_usage_extension_notice_transfer_refund_expiry(client):  # noqa: F811
    created = _create_lc_pass(client)
    assert created["contract"]["version"] == 1

    # 1) 실제 사용 기록 (usage_log + via=api)
    used = client.post("/api/passes/pass-lc/usage", json={"delta": 2, "on": "2026-12-15"})
    assert used.status_code == 200, used.text
    assert used.json()["usage"]["used_sessions"] == 4

    # 2) 유효기간 연장 (계약 v1 → v2 스냅샷 차이)
    ext = client.patch(
        "/api/passes/pass-lc",
        json={"expected_version": 1, "contract": {"expires_on": "2027-01-31"}},
    )
    assert ext.status_code == 200, ext.text
    assert ext.json()["contract"]["version"] == 2
    # 3) 금액 변경 (v2 → v3)
    price = client.patch(
        "/api/passes/pass-lc",
        json={"expected_version": 2, "contract": {"price": 1_100_000}},
    )
    assert price.status_code == 200 and price.json()["contract"]["version"] == 3

    # 4) 공지 수신 → 사건, 요청서 승인 기록
    acc = notice(client, CLOSURE, pass_id="pass-lc")
    case = acc["case"]
    cid = case["case_id"]
    ds = drafts(client, cid)
    assert "business" in ds
    approved = client.post(f"/api/drafts/{ds['business']['draft_id']}/approve")
    assert approved.status_code == 200, approved.text

    # 5) 양도·양수 검토 기록
    review = client.post("/api/transfer-reviews", json={"pass_id": "pass-lc", "role": "buyer"})
    assert review.status_code == 201, review.text

    # 6) 환불 예정일 → 일부 수령 → 전액 수령(해결 기록)
    plan = client.put(f"/api/cases/{cid}/refund-plan", json={"expected_refund_on": "2026-12-20"})
    assert plan.status_code == 200, plan.text
    assert plan.json()["expected_refund_amount"] == 660_000  # 1,100,000 ÷ 10 × 남은 6회
    tick = client.post("/api/passes/refund-checks", json={"as_of": "2026-12-21T09:00:00+09:00"})
    assert tick.status_code == 200, tick.text
    partial = client.post(
        f"/api/cases/{cid}/refund-check",
        json={
            "response": "partial",
            "received_amount": 100_000,
            "at": "2026-12-21T10:00:00+09:00",
        },
    )
    assert partial.status_code == 200, partial.text
    assert partial.json()["received_amount"] == 100_000
    final = client.post(
        f"/api/cases/{cid}/refund-check",
        json={
            "response": "received",
            "received_amount": 560_000,
            "at": "2026-12-21T11:00:00+09:00",
        },
    )
    assert final.status_code == 200, final.text
    assert final.json()["status"] == "resolved"

    # ---- 생애주기 (기준일 2026-12-22: 만료 전)
    body = _lifecycle(client, "pass-lc", AS_OF)
    timeline = body["timeline"]
    types = [e["type"] for e in timeline]
    by_type: dict[str, list[dict]] = {}
    for item in timeline:
        by_type.setdefault(item["type"], []).append(item)

    # 등록: 계약일·결제일·스냅샷 v1
    assert {"contract_signed", "payment_paid", "registered"} <= set(types)
    assert by_type["registered"][0]["contract_version"] == 1

    # 사용: 사용 로그 1건 (누적 4회, via=api)
    assert len(by_type["usage_logged"]) == 1
    usage_item = by_type["usage_logged"][0]
    assert usage_item["stage"] == "usage" and usage_item["via"] == "api"
    assert usage_item["used_sessions"] == 4 and usage_item["on"] == "2026-12-15"
    assert "누적 4회" in usage_item["detail"]

    # 연장: 만료일 2026-12-31 → 2027-01-31
    ext_item = by_type["expires_extended"][0]
    assert ext_item["stage"] == "pause_extend"
    assert ext_item["detail"] == "만료일 2026-12-31 → 2027-01-31"
    assert ext_item["source"]["kind"] == "contract_snapshot"
    assert ext_item["contract_version"] == 2

    # 변경: 금액 1,000,000원 → 1,100,000원
    change_item = by_type["contract_changed"][0]
    assert change_item["stage"] == "notice_change"
    assert change_item["detail"] == "계약 금액 1,000,000원 → 1,100,000원"
    assert change_item["changes"] == [{"field": "price", "before": 1000000, "after": 1100000}]

    # 공지 사건 1건 (실제 사건 ID·원문 발췌), 처리 기록(승인·모의 발송)은 공지 단계에
    assert len(by_type["notice_case"]) == 1
    case_item = by_type["notice_case"][0]
    assert case_item["case_id"] == cid and case_item["source"]["kind"] == "case"
    assert case_item["notice_excerpt"] and "운영을 종료" in case_item["notice_excerpt"]
    assert "record_approved" in by_type and "record_mock_sent" in by_type
    # notice_received/decided 중복 기록은 타임라인에 넣지 않는다
    assert "record_notice_received" not in by_type and "record_decided" not in by_type

    # 양도 검토 1건(읽기 전용·거래 미수행)
    tr = by_type["transfer_review"][0]
    assert tr["stage"] == "transfer" and tr["read_only"] is True
    assert tr["transaction_performed"] is False
    assert tr["source"]["kind"] == "transfer_review"

    # 환불: 예정일 1건 + 해결 기록 2건(일부 수령·전액 수령). history 중복은 넣지 않는다
    assert len(by_type["refund_plan"]) == 1
    assert "2026-12-20" in by_type["refund_plan"][0]["detail"]
    resolutions = by_type["resolution_refund_received"]
    assert len(resolutions) == 2
    assert [r["settles_all"] for r in resolutions] == [False, True]
    assert "refund_response_partial" not in by_type
    assert "refund_response_received" not in by_type
    assert all(r["stage"] == "refund" for r in resolutions)

    # 만료: 아직 지나지 않아 scheduled
    expires = by_type["expires"][0]
    assert expires["stage"] == "expiry" and expires["status"] == "scheduled"
    assert expires["date"] == "2027-01-31"
    assert expires["source"]["field"] == "contract.expires_on"

    # 정렬·집계·근거 일관성
    dated = [e["at"] for e in timeline if e["at"] is not None]
    assert dated == sorted(dated)
    assert body["event_count"] == len(timeline) == sum(body["counts_by_stage"].values())
    assert len({e["id"] for e in timeline}) == len(timeline)
    assert all(e["verification"] == "confirmed" for e in timeline)
    allowed_sources = {
        "pass",
        "contract_snapshot",
        "pass_intake",
        "usage_log",
        "case",
        "record",
        "transfer_review",
        "refund_check",
        "event_ledger",
    }
    assert all(e["source"]["kind"] in allowed_sources for e in timeline)
    # 모든 단계가 실제 기록으로 채워졌다 (payment 단계는 이 이용권에 기록 없음 → 0)
    for stage in (
        "registered",
        "usage",
        "pause_extend",
        "notice_change",
        "transfer",
        "refund",
        "expiry",
    ):
        assert body["counts_by_stage"][stage] >= 1, stage
    assert body["counts_by_stage"]["payment"] == 0 and "payment" in body["empty_stages"]

    # 기준일이 만료일을 지나면 같은 만료일 항목이 passed 로 바뀐다
    after = _lifecycle(client, "pass-lc", "2027-02-01")
    expires_after = [e for e in after["timeline"] if e["type"] == "expires"][0]
    assert expires_after["status"] == "passed"
    assert "만료일이 지나" in expires_after["detail"] and "남은 6회" in expires_after["detail"]

    # 같은 기록이 영수증에도 확인 근거·환불 수령액으로 반영된다
    receipt = _receipt(client, "pass-lc")
    assert receipt["confirmed"]["refunds"]["received_total_krw"] == 660_000
    assert receipt["confirmed"]["refunds"]["items"][0]["status"] == "received"
    assert [r["kind"] for r in receipt["confirmed"]["resolutions"]] == [
        "refund_received",
        "refund_received",
    ]
    assert receipt["savings"]["confirmed_savings_krw"] == 100_000  # 계약 110만 - 실결제 100만
    assert receipt["break_even"]["progress_pct"] == 40  # 4/10
    ev_ids = {e["id"] for e in receipt["evidence"]}
    assert {"usage_log", "contract_snapshot", "refund_check"} <= ev_ids
    assert receipt["confirmed"]["usage"]["usage_log_count"] == 1
    assert receipt["confirmed"]["usage"]["log_vias"] == ["api"]
