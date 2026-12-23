import assert from "node:assert/strict";
import { test } from "node:test";
import {
  batchLabel,
  canRunReconciliation,
  classificationLabel,
  classificationTone,
  formatKrwOrDash,
  formatSignedKrw,
  internalSourceNote,
  reconciliationRowViews,
  reconciliationRunHeadline,
  reconciliationStatusNote,
  reconciliationSummaryCards,
} from "./admin-reconciliation.ts";
import type { ReconciliationOverview, ReconciliationRun } from "./v2-api.ts";

const run: ReconciliationRun = {
  run_id: "rec-1",
  batch_id: "stl-1",
  executed_at: "2026-12-23T20:00:00+09:00",
  summary: {
    settlement_row_count: 3,
    internal_paid_count: 3,
    matched_count: 1,
    amount_mismatch_count: 1,
    internal_missing_count: 1,
    pg_missing_count: 1,
    needs_review_count: 3,
    settlement_total_krw: 11600,
    internal_total_krw: 11700,
    matched_total_krw: 2900,
    difference_krw: -100,
    unmatched_amount_difference_krw: -100,
  },
  counts: { matched: 1, amount_mismatch: 1, internal_missing: 1, pg_missing: 1 },
  rows: [
    {
      payment_id: "pay-2",
      pg_tx_id: "tx-2",
      classification: "amount_mismatch",
      label: "금액불일치",
      settlement_amount_krw: 3800,
      internal_amount_krw: 3900,
      difference_krw: -100,
      internal_payment_id: "pay-2",
      internal_status: "paid",
      internal_refunded_krw: 0,
      internal_test_mode: true,
      matched_by: "payment_id",
      settled_at: "2026-12-23",
      note: "금액이 다르게 정산됐어요. 차액을 확인해 주세요",
    },
    {
      payment_id: "pay-ghost",
      pg_tx_id: null,
      classification: "internal_missing",
      label: "내부누락",
      settlement_amount_krw: 4900,
      internal_amount_krw: null,
      difference_krw: 4900,
      internal_payment_id: null,
      internal_status: null,
      internal_refunded_krw: 0,
      internal_test_mode: false,
      matched_by: null,
      settled_at: null,
      note: null,
    },
  ],
  notes: ["PG 정산 API는 호출하지 않았어요"],
  pg_api_called: false,
  hypothesis: true,
};

const overview: ReconciliationOverview = {
  generated_at: "2026-12-23T20:00:00+09:00",
  billing_provider: "none",
  payment_connected: false,
  internal_paid_count: 3,
  internal_test_mode_count: 3,
  settlement_batch_count: 1,
  batches: [{ batch_id: "stl-1", filename: "settlement.csv", row_count: 3, total_krw: 11600, uploaded_at: "2026-12-23T19:59:00+09:00", uploaded_by: "admin" }],
  latest_run: run,
  hypothesis: true,
  pg_api_called: false,
  note: "결정형 대조",
};

test("분류 라벨과 색은 네 가지 대조 결과를 구분한다", () => {
  assert.equal(classificationLabel("matched"), "일치");
  assert.equal(classificationLabel("amount_mismatch"), "금액불일치");
  assert.equal(classificationLabel("internal_missing"), "내부누락");
  assert.equal(classificationLabel("pg_missing"), "PG누락");
  assert.equal(classificationTone("matched"), "forest");
  assert.equal(classificationTone("amount_mismatch"), "coral");
  assert.equal(classificationTone("internal_missing"), "amber");
  assert.equal(classificationTone("pg_missing"), "line");
});

test("금액 표기는 없는 값과 차액 부호를 구분한다", () => {
  assert.equal(formatKrwOrDash(2900), "2,900원");
  assert.equal(formatKrwOrDash(null), "—");
  assert.equal(formatSignedKrw(0), "0원");
  assert.equal(formatSignedKrw(-100), "-100원");
  assert.equal(formatSignedKrw(4900), "+4,900원");
  assert.equal(formatSignedKrw(null), "—");
});

test("요약 카드는 일치·금액불일치·내부누락·PG누락·검토 필요 5개를 만든다", () => {
  const cards = reconciliationSummaryCards(run);
  assert.deepEqual(cards.map((c) => c.key), ["matched", "amount_mismatch", "internal_missing", "pg_missing", "needs_review"]);
  assert.equal(cards[0].value, "1건");
  assert.equal(cards[0].amount, "2,900원");
  assert.equal(cards[4].value, "3건");
  assert.equal(cards[4].tone, "coral");
  assert.match(cards[4].amount, /-100원/);
});

test("대조 행은 서버 순서를 유지하고 null 금액을 —로 보여 준다", () => {
  const rows = reconciliationRowViews(run);
  assert.equal(rows.length, 2);
  assert.equal(rows[0].label, "금액불일치");
  assert.equal(rows[0].settlementAmount, "3,800원");
  assert.equal(rows[0].internalAmount, "3,900원");
  assert.equal(rows[0].difference, "-100원");
  assert.equal(rows[0].testMode, true);
  assert.equal(rows[1].label, "내부누락");
  assert.equal(rows[1].internalAmount, "—");
  assert.equal(rows[1].difference, "+4,900원");
});

test("대조 요약 문구는 검토 필요 건수에 따라 달라진다", () => {
  assert.match(reconciliationRunHeadline(run), /검토 필요 3건/);
  const clean: ReconciliationRun = {
    ...run,
    summary: { ...run.summary, matched_count: 3, needs_review_count: 0, difference_krw: 0 },
  };
  assert.match(reconciliationRunHeadline(clean), /모두 일치해요 · 3건/);
});

test("PG 미연결 안내와 배치·내부 기록 안내 문구", () => {
  assert.match(reconciliationStatusNote(overview), /실제 PG는 아직 연결되지 않았어요/);
  assert.equal(reconciliationStatusNote({ ...overview, payment_connected: true, billing_provider: "toss" }).includes("toss PG가 설정돼 있어요"), true);
  assert.equal(canRunReconciliation(overview), true);
  assert.equal(canRunReconciliation({ ...overview, batches: [] }), false);
  assert.equal(batchLabel(overview.batches[0]), "settlement.csv · 3건 · 11,600원");
  assert.match(internalSourceNote(overview), /모두 테스트 결제/);
  assert.match(internalSourceNote({ ...overview, internal_test_mode_count: 1 }), /대조 대상 내부 결제 3건\(그중 테스트 1건\)/);
  assert.match(internalSourceNote({ ...overview, internal_paid_count: 0, internal_test_mode_count: 0 }), /대조할 내부 결제 기록/);
});
