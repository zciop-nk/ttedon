import assert from "node:assert/strict";
import { test } from "node:test";
import { createV2Api, describeV2Error, V2ApiError } from "./v2-api.ts";

type Call = { url: string; method: string; headers: Record<string, string>; body: unknown };

function apiWith(reply: unknown, status = 200) {
  const calls: Call[] = [];
  const api = createV2Api({
    baseUrl: "http://backend.test",
    ensureSession: async () => {},
    fetch: async (url, init) => {
      calls.push({
        url: String(url),
        method: init?.method ?? "GET",
        headers: (init?.headers ?? {}) as Record<string, string>,
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
      });
      return new Response(JSON.stringify(reply), { status, headers: { "Content-Type": "application/json" } });
    },
  });
  return { api, calls };
}

test("B05 환불 가능 여부·환불 신청은 세션과 함께 보내고 규칙 판정을 그대로 읽는다", async () => {
  const eligibility = {
    payment_id: "pay-1",
    status: "paid",
    allowed: false,
    decision: "blocked_after_view",
    reason_code: "refund_blocked_after_view",
    reason: "유료 결과를 이미 열람해서 환불할 수 없어요",
    amount_krw: 2900,
    refunded_krw: 0,
    refundable_krw: 2900,
    refund_amount_krw: 0,
    window_minutes: 5,
    seconds_remaining: 0,
    content: { kind: "check_report", content_id: "chk-1", viewed: true, viewed_at: "2026-12-23T12:01:00+09:00", views: 1 },
    test_mode: false,
    real_payment: true,
  };
  const { api, calls } = apiWith(eligibility);
  const e = await api.getRefundEligibility("pay 1");
  assert.equal(calls[0].url, "http://backend.test/api/billing/payments/pay%201/refund-eligibility");
  assert.equal(e.allowed, false);
  assert.equal(e.content.viewed, true);
  assert.equal(e.content.viewed_at, "2026-12-23T12:01:00+09:00");

  const { api: api2, calls: calls2 } = apiWith({ payment_id: "pay-1", status: "refunded", refunded_krw: 2900, refund_request: { allowed: true, amount_krw: 2900, real_refund: true } });
  const out = await api2.requestRefund("pay-1", { reason: "실수" });
  assert.equal(calls2[0].method, "POST");
  assert.deepEqual(calls2[0].body, { reason: "실수" });
  assert.equal(out.status, "refunded");
  assert.equal(out.refund_request?.real_refund, true);
});

test("B09·B10 공유 유입 이벤트와 실험 배정·노출·전환을 보낸다", async () => {
  const { api, calls } = apiWith({ event_id: "fun-1", stage: "click", created: true, duplicate: false });
  await api.recordShareEvent("tok", { stage: "click", visitor_id: "v-1" });
  assert.equal(calls[0].url, "http://backend.test/api/r/tok/events");
  assert.deepEqual(calls[0].body, { stage: "click", visitor_id: "v-1" });

  const { api: api2, calls: calls2 } = apiWith({ experiment: "check_checkout", subject_id: "s", variant: "B", exposures: 0, converted: false, sticky: true });
  const a = await api2.getExperimentAssignment("check_checkout");
  assert.equal(calls2[0].url, "http://backend.test/api/experiments/check_checkout/assignment");
  assert.equal(a.variant, "B");

  const { api: api3, calls: calls3 } = apiWith({ experiment: "check_checkout", variant: "B", exposure_count: 1, created: true });
  await api3.recordExperimentExposure("check_checkout", { context: "checkout_panel" });
  assert.equal(calls3[0].method, "POST");
  assert.deepEqual(calls3[0].body, { context: "checkout_panel" });

  const { api: api4, calls: calls4 } = apiWith({ experiment: "check_checkout", variant: "B", converted: true, created: true });
  await api4.recordExperimentConversion("check_checkout");
  assert.equal(calls4[0].url, "http://backend.test/api/experiments/check_checkout/conversions");
});

test("B14·B15 제휴 목록·클릭·예약·통계를 부른다", async () => {
  const offer = { offer_id: "pof-1", vendor_name: "연남", title: "체험권", price: 500000, is_affiliate: true, affiliate_label: "제휴" };
  const { api, calls } = apiWith({ count: 1, items: [offer], disclosure: "제휴 고지" });
  const list = await api.listPartnerOffers();
  assert.equal(calls[0].url, "http://backend.test/api/market/partner-offers");
  assert.equal(list.items[0].affiliate_label, "제휴");
  assert.equal(list.disclosure, "제휴 고지");

  const { api: api2, calls: calls2 } = apiWith({ event_id: "pev-1", event_type: "click", created: true });
  await api2.recordPartnerClick("pof-1", { visitor_id: "v-1", source: "market_partners" });
  assert.equal(calls2[0].url, "http://backend.test/api/market/partner-offers/pof-1/clicks");
  assert.deepEqual(calls2[0].body, { visitor_id: "v-1", source: "market_partners" });

  const { api: api3, calls: calls3 } = apiWith({ event_id: "pev-2", event_type: "booking", created: true });
  await api3.recordPartnerBooking("pof-1", { visitor_id: "v-1", idempotency_key: "bk-1" });
  assert.equal(calls3[0].url, "http://backend.test/api/market/partner-offers/pof-1/bookings");

  const { api: api4 } = apiWith({ offer_id: "pof-1", clicks: 2, unique_click_visitors: 1, bookings: 1, conversion_rate: 0.5 });
  const stats = await api4.getPartnerStats("pof-1");
  assert.equal(stats.conversion_rate, 0.5);
});

test("B18 관리자 운영 분석은 관리자 키를 헤더로만 보내고 한글 키는 거부한다", async () => {
  const overview = {
    generated_at: "2026-12-23T18:00:00+09:00",
    daily: { days: 7, from: "2026-12-17", to: "2026-12-23", timezone: "Asia/Seoul", metrics: [], daily: [], totals: {} },
    share_funnel: { share_count: 0, active_share_count: 0, event_count: 0, counts: {}, conversion: {}, shares: [], checks: [] },
    experiments: { experiment_count: 0, experiments: [] },
    partners: { event_count: 0, clicks: 0, unique_click_visitors: 0, bookings: 0, conversion_rate: null, offers: [], days: [] },
  };
  const { api, calls } = apiWith(overview);
  const out = await api.adminAnalyticsOverview("test-admin-token", 7);
  assert.equal(calls[0].url, "http://backend.test/api/admin/analytics/overview?days=7");
  assert.equal(calls[0].headers["X-Admin-Token"], "test-admin-token");
  assert.equal(out.daily.days, 7);
  await assert.rejects(api.adminAnalyticsDaily("관리자키"), (e) => describeV2Error(e).title === "관리자 키가 맞지 않아요");
});

test("F11-06 확인 카드 저장은 세션과 함께 POST한다", async () => {
  const { api, calls } = apiWith({ confirmation_id: "conf-1", status: "saved", saved: true, duplicate: false, task: { task_id: "task-1", title: "환불 조건 확인" } });
  const out = await api.confirmDelegation("conf 1");
  assert.equal(calls[0].url, "http://backend.test/api/agent/confirmations/conf%201/confirm");
  assert.equal(calls[0].method, "POST");
  assert.equal(out.saved, true);
  assert.equal(out.task?.task_id, "task-1");

  const bad = apiWith({ error: "confirmation_expired", detail: "확인 카드 유효 시간이 지났어요" }, 410);
  await assert.rejects(bad.api.confirmDelegation("conf-1"), (e) => e instanceof V2ApiError && e.status === 410 && e.code === "confirmation_expired");
});
