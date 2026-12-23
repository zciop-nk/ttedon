import assert from "node:assert/strict";
import { test } from "node:test";
import { loanProgress, progressText, ratioOf, refundProgress } from "./money-progress.ts";
import type { LoanView, RefundCheck } from "./api.ts";

const refund = (x: Partial<RefundCheck>) => ({ status: "waiting", expected_refund_on: "2027-01-25", expected_refund_amount: 1920000, received_amount: null, remaining_amount: null, snooze_until: null, history: [], ...x }) as RefundCheck;
const loan = (x: Partial<LoanView["loan"]>, balance: number | null) => ({ loan: { principal: 1000000, due_on: "2027-01-25", status: "active", repayments: [], ...x }, balance, repayment_snapshot: { version: 2, hash: "h" } }) as unknown as LoanView;

test("부분 환불: 서버 값 그대로, 비율은 확인된 금액끼리만", () => {
  const p = refundProgress(refund({ status: "partial", received_amount: 300000, remaining_amount: 1620000 }));
  assert.deepEqual([p.total, p.confirmed_received, p.remaining, p.state], [1920000, 300000, 1620000, "partial"]);
  assert.equal(ratioOf(p), 300000 / 1920000);
});
test("기준 금액을 모르거나 0이면 비율 대신 확인 필요", () => {
  for (const total of [null, 0]) { const p = refundProgress(refund({ expected_refund_amount: total })); assert.equal(ratioOf(p), null); assert.match(progressText(p), /확인 필요/); }
  assert.equal(refundProgress(null).state, "unknown");
});
test("받은 돈이 기준보다 크면 오류로 알리고 비율을 만들지 않음", () => {
  const p = refundProgress(refund({ status: "partial", received_amount: 2000000, remaining_amount: 0 }));
  assert.equal(p.state, "error"); assert.equal(ratioOf(p), null);
});
test("예정일이 지나도 받은 돈을 채우지 않음", () => {
  assert.deepEqual([refundProgress(refund({})).confirmed_received, refundProgress(refund({})).state], [null, "waiting"]);
});
test("차용: 다 갚아도 완료 확인 전이면 완료가 아님", () => {
  assert.equal(loanProgress(loan({}, 700000)).confirmed_received, 300000);
  assert.equal(loanProgress(loan({}, 0)).state, "checking");
  const done = loanProgress(loan({ status: "completed" }, 0));
  assert.deepEqual([done.state, done.evidence_status, done.next_check_at], ["done", "both_confirmed", null]);
});
test("차용: 원금을 모르면 확인 필요", () => { assert.equal(ratioOf(loanProgress(loan({ principal: null }, null))), null); });

test("서버가 준 progress_pct를 그대로 쓰고, 없으면 0%로 채우지 않는다 (UI API 계약 V15)", () => {
  assert.equal(ratioOf(refundProgress(refund({ received_amount: 300000, remaining_amount: 1620000, status: "partial", progress_pct: 15 }))), 0.15);
  const none = refundProgress(refund({ progress_pct: null }));
  assert.equal(ratioOf(none), null); assert.match(progressText(none), /아직 받은 기록이 없어요/);
});
test("차용: 원금을 다 받아도 이자가 남았거나 모르면 양쪽 확인 단계가 아님", () => {
  const agreed = (interest_remaining?: number | null) => ({ ...loan({ interest: { kind: "agreed", annual_rate_pct: 5, basis_ref: "차용증" } }, 0), interest_remaining }) as LoanView;
  for (const left of [undefined, null, 5000]) assert.equal(loanProgress(agreed(left)).state, "partial");
  assert.equal(loanProgress(agreed(0)).state, "checking");
});
