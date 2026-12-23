import assert from "node:assert/strict";
import { test } from "node:test";
import { formatCountdown, refundErrorCopy, refundRequestView } from "./refund-request.ts";
import type { RefundEligibility } from "./v2-api.ts";

function eligibility(over: Partial<RefundEligibility> = {}): RefundEligibility {
  return {
    payment_id: "pay-1",
    status: "paid",
    status_label: "결제 완료",
    allowed: true,
    decision: "full_refund_allowed",
    reason_code: null,
    reason: "아직 유료 결과를 열람하지 않았어요",
    amount_krw: 2900,
    refunded_krw: 0,
    refundable_krw: 2900,
    refund_amount_krw: 2900,
    paid_at: "2026-12-23T12:00:00+09:00",
    window_minutes: 5,
    window_closes_at: "2026-12-23T12:05:00+09:00",
    seconds_remaining: 240,
    content: { viewed: false, viewed_at: null, views: 0 },
    test_mode: false,
    real_payment: true,
    ...over,
  };
}

test("열람 전 5분 안이면 전액 환불 신청 버튼이 열린다", () => {
  const view = refundRequestView(eligibility());
  assert.equal(view.tone, "allowed");
  assert.equal(view.canSubmit, true);
  assert.equal(view.countdown, "4분 0초 남음");
  assert.match(view.title, /2,900원/);
  assert.match(view.submitLabel, /환불 신청/);
  assert.equal(view.policyLines.length, 3);
});

test("열람 뒤에는 사유와 열람 시각을 보여 주고 신청할 수 없다", () => {
  const view = refundRequestView(
    eligibility({
      allowed: false,
      decision: "blocked_after_view",
      reason_code: "refund_blocked_after_view",
      content: { viewed: true, viewed_at: "2026-12-23T12:01:00+09:00", views: 1 },
    }),
  );
  assert.equal(view.tone, "blocked");
  assert.equal(view.canSubmit, false);
  assert.match(view.title, /열람/);
  assert.match(view.detail, /청약철회/);
  assert.ok(view.viewedAtLabel);
  assert.equal(view.submitLabel, "환불할 수 없어요");
});

test("5분 창 마감·이미 환불·확인 전 상태를 구분한다", () => {
  const expired = refundRequestView(
    eligibility({ allowed: false, decision: "blocked_window_expired", seconds_remaining: 0 }),
  );
  assert.equal(expired.tone, "blocked");
  assert.match(expired.title, /5분/);

  const done = refundRequestView(eligibility({ allowed: false, decision: "already_refunded" }));
  assert.equal(done.tone, "done");
  assert.equal(done.canSubmit, false);

  const loading = refundRequestView(null);
  assert.equal(loading.canSubmit, false);
  assert.match(loading.title, /확인/);
});

test("남은 시간과 오류 코드 문구", () => {
  assert.equal(formatCountdown(300), "5분 0초 남음");
  assert.equal(formatCountdown(42), "42초 남음");
  assert.equal(formatCountdown(0), "환불 가능 시간이 지났어요");
  assert.match(refundErrorCopy("refund_blocked_after_view"), /열람/);
  assert.match(refundErrorCopy("refund_window_expired"), /5분/);
  assert.equal(refundErrorCopy("something_else", "잠시 뒤 다시 시도"), "잠시 뒤 다시 시도");
});
