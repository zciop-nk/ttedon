import assert from "node:assert/strict";
import { test } from "node:test";
import {
  analyticsPeriodLabel,
  dailyRowsNewestFirst,
  dayLabel,
  experimentRows,
  formatMetric,
  formatRate,
  partnerRows,
  shareFunnelSummary,
  summaryCards,
} from "./admin-analytics.ts";
import type { AdminAnalyticsDaily, AdminExperiments, AdminPartners, AdminShareFunnel } from "./v2-api.ts";

const daily: AdminAnalyticsDaily = {
  days: 3,
  from: "2026-12-21",
  to: "2026-12-23",
  timezone: "Asia/Seoul",
  metrics: [
    { key: "payments_paid_count", label: "결제 승인 건" },
    { key: "payments_paid_krw", label: "결제 승인액(원)" },
    { key: "funnel_click", label: "공유 유입 클릭" },
  ],
  daily: [
    { date: "2026-12-21", payments_paid_count: 1, payments_paid_krw: 2900, funnel_click: 0 },
    { date: "2026-12-22", payments_paid_count: 0, payments_paid_krw: 0, funnel_click: 2 },
    { date: "2026-12-23", payments_paid_count: 3, payments_paid_krw: 8700, funnel_click: 5 },
  ],
  totals: { payments_paid_count: 4, payments_paid_krw: 11600, funnel_click: 7 },
};

const funnel: AdminShareFunnel = {
  share_count: 3,
  active_share_count: 2,
  event_count: 6,
  counts: { click: 4, free: 2, paid: 1 },
  conversion: { click_to_free: 0.5, free_to_paid: 0.5, click_to_paid: 0.25 },
  shares: [],
  checks: [],
};

const experiments: AdminExperiments = {
  experiment_count: 1,
  experiments: [
    {
      experiment: "check_checkout",
      groups: [
        { variant: "A", assigned: 10, exposed: 8, converted: 2, conversion_rate: 0.2, exposed_conversion_rate: 0.25 },
        { variant: "B", assigned: 10, exposed: 9, converted: 3, conversion_rate: 0.3, exposed_conversion_rate: 0.3333 },
      ],
      total_assigned: 20,
      total_exposed: 17,
      total_converted: 5,
    },
  ],
};

const partners: AdminPartners = {
  event_count: 3,
  clicks: 2,
  unique_click_visitors: 2,
  bookings: 1,
  conversion_rate: 0.5,
  offers: [{ offer_id: "pof-1", vendor_name: "연남 필라테스", title: "체험권", clicks: 2, bookings: 1, conversion_rate: 0.5 }],
  days: [],
};

test("날짜 라벨과 비율·금액 표시", () => {
  assert.equal(dayLabel("2026-12-23"), "12-23 (수)");
  assert.equal(dayLabel("not-a-date"), "not-a-date");
  assert.equal(formatRate(0.256), "25.6%");
  assert.equal(formatRate(null), "—");
  assert.equal(formatMetric(8700, "payments_paid_krw"), "8,700원");
  assert.equal(formatMetric(undefined, "funnel_click"), "0");
});

test("일별 표는 최신 날짜가 위로 오고 요약 카드는 서버 지표 순서를 따른다", () => {
  const rows = dailyRowsNewestFirst(daily);
  assert.deepEqual(rows.map((r) => r.date), ["2026-12-23", "2026-12-22", "2026-12-21"]);
  assert.equal(rows[0].label, "12-23 (수)");
  const cards = summaryCards(daily);
  assert.deepEqual(cards.map((c) => c.key), ["payments_paid_count", "payments_paid_krw", "funnel_click"]);
  assert.equal(cards[1].value, "11,600원");
  assert.equal(analyticsPeriodLabel(daily), "2026-12-21 ~ 2026-12-23 · 최근 3일 (Asia/Seoul)");
});

test("공유 유입·실험·제휴 집계를 표 행으로 바꾼다", () => {
  const summary = shareFunnelSummary(funnel);
  assert.equal(summary[0].value, "3개 (열림 2)");
  assert.equal(summary.at(-1)?.value, "25.0%");
  const expRows = experimentRows(experiments);
  assert.equal(expRows.length, 2);
  assert.deepEqual([expRows[1].experiment, expRows[1].variant, expRows[1].converted, expRows[1].rate], ["check_checkout", "B", "3", "30.0%"]);
  const pRows = partnerRows(partners);
  assert.deepEqual(pRows[0], { offer: "연남 필라테스 · 체험권", clicks: "2", bookings: "1", rate: "50.0%" });
});
