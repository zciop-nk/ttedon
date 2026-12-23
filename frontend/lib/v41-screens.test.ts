import assert from "node:assert/strict";
import { test } from "node:test";
import {
  FAMILY_DEFAULT_SCOPES,
  FAMILY_NEVER_SHARED,
  FAMILY_SCOPE_OPTIONS,
  SAVED_LISTING_KEY,
  addDaysToDate,
  canShare,
  goalReceiptNumbers,
  isValidIsoDate,
  parseSavedIds,
  pausedExpiry,
  paymentStatusLabel,
  pickCurrentSubscription,
  scopeLabel,
  serializeSavedIds,
  subscriptionStatusLabel,
  toggleSavedId,
  toggleScope,
} from "./v41-screens.ts";

test("가족 공유 기본값은 만료일·남은 횟수 같은 동의 항목만 켜져 있다", () => {
  assert.deepEqual(FAMILY_DEFAULT_SCOPES, ["expires_on", "remaining_sessions", "product_name", "business_name"]);
  assert.equal(FAMILY_SCOPE_OPTIONS.some((o) => o.defaultOn && (o.scope === "used_sessions" || o.scope === "last_used_on")), false);
  assert.equal(FAMILY_NEVER_SHARED.includes("결제 금액"), true);
  assert.equal(FAMILY_NEVER_SHARED.includes("카드·계좌"), true);
  assert.equal(canShare(FAMILY_DEFAULT_SCOPES), true);
  assert.equal(canShare([]), false);
});

test("공유 항목 토글은 순서를 고정하고, 마지막 항목도 끌 수는 있지만 공유는 막힌다", () => {
  const on = toggleScope(["remaining_sessions"], "expires_on");
  assert.deepEqual(on, ["expires_on", "remaining_sessions"]);
  const off = toggleScope(["expires_on"], "expires_on");
  assert.deepEqual(off, []);
  assert.equal(canShare(off), false);
  assert.equal(scopeLabel("last_used_on"), "마지막 이용일");
});

test("만료일 더하기: 날짜 계산은 UTC로 정확히 하고, 잘못된 날짜·기간은 null", () => {
  assert.equal(addDaysToDate("2027-01-31", 28), "2027-02-28");
  assert.equal(addDaysToDate("2028-01-31", 28), "2028-02-28");
  assert.equal(addDaysToDate("2026-12-31", 1), "2027-01-01");
  assert.equal(addDaysToDate("2026-02-29", 1), null); // 2026은 윤년 아님
  assert.equal(addDaysToDate(null, 28), null);
  assert.equal(isValidIsoDate("2026-12-23"), true);
  assert.equal(pausedExpiry("2027-01-31", 28), "2027-02-28");
  assert.equal(pausedExpiry("2027-01-31", 0), null);
  assert.equal(pausedExpiry("2027-01-31", 999), null);
});

test("찜 목록 저장: 깨진 값·이상한 id는 버리고, 토글은 중복 없이 하나만 바꾼다", () => {
  assert.equal(SAVED_LISTING_KEY, "ttedon.market.saved.v1");
  assert.deepEqual(parseSavedIds(null), []);
  assert.deepEqual(parseSavedIds("not json"), []);
  assert.deepEqual(parseSavedIds(JSON.stringify(["lst-1", "lst-1", 3, "../secret", "lst-2"])), ["lst-1", "lst-2"]);
  assert.deepEqual(toggleSavedId(["lst-1"], "lst-2"), ["lst-1", "lst-2"]);
  assert.deepEqual(toggleSavedId(["lst-1", "lst-2"], "lst-1"), ["lst-2"]);
  assert.deepEqual(toggleSavedId(["lst-1"], "../x"), ["lst-1"]);
  assert.deepEqual(parseSavedIds(serializeSavedIds(["a_b:c.d-1"])), ["a_b:c.d-1"]);
});

test("구독 고르기: 진행 중(active) 구독만 지금 쓰는 구독으로 보여 준다", () => {
  const base = { subscription_id: "sub-1", plan_id: "subscription_personal", plan_name: "구독 — 개인", monthly_price_krw: 4900 };
  assert.equal(pickCurrentSubscription([]), null);
  assert.equal(pickCurrentSubscription([{ ...base, status: "cancelled" }]), null);
  const active = pickCurrentSubscription([{ ...base, status: "cancelled" }, { ...base, subscription_id: "sub-2", status: "active" }]);
  assert.equal(active?.subscription_id, "sub-2");
  assert.equal(subscriptionStatusLabel("active"), "이용 중");
  assert.equal(subscriptionStatusLabel("cancelled"), "해지됨(기간까지 이용)");
  assert.equal(paymentStatusLabel({ status: "paid" }), "결제 완료");
  assert.equal(paymentStatusLabel({ status: "paid", status_label: "결제 완료(테스트)" }), "결제 완료(테스트)");
});

test("성과 영수증 숫자: 저장된 단계·도구·요청서 기록만 센다", () => {
  const n = goalReceiptNumbers({
    status: "completed",
    title: "카드사에 보낼 요청서",
    approval: { draft_ids: ["d1", "d2"], approved_draft_ids: ["d1"] },
    history: [{ at: "x", message: "m1" }, { at: "y", message: "m2" }],
    replan_reasons: [{ version: 2, reason: "r" }],
    steps: [
      { status: "done", tools: ["get_contract"], evidence: [{ tool: "get_contract", ok: true }] },
      { status: "done", tools: ["get_payments"], evidence: [{ tool: "get_payments", ok: true }, { tool: "get_usage", ok: false }] },
      { status: "skipped", tools: [] },
    ],
  });
  assert.deepEqual(n, {
    stepsDone: 2,
    stepsTotal: 3,
    toolsUsed: 3,
    toolsOk: 2,
    toolsFailed: 1,
    draftsPrepared: 2,
    draftsApproved: 1,
    historyCount: 2,
    replans: 1,
    finished: true,
  });
  const empty = goalReceiptNumbers({ status: "running", title: "빈 기록" });
  assert.equal(empty.finished, false);
  assert.equal(empty.stepsTotal, 0);
  assert.equal(empty.toolsUsed, 0);
});
