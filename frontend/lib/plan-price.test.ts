import assert from "node:assert/strict";
import { test } from "node:test";
import { ApiError } from "./api.ts";
import { alertCondition, alertStatus, failText, leftover, reportStatus, sessionsText, skipReason } from "./plan-price.ts";

test("가격 알림 조건과 상태를 문장으로 보여 준다", () => {
  assert.equal(alertCondition({ direction: "below", unit: "price_per_session", target_price: 15000 }), "1회 가격이 15,000원 이하일 때");
  assert.equal(alertCondition({ direction: "above", unit: "asking_price", target_price: 300000 }), "전체 가격이 300,000원 이상일 때");
  const base = { status: "watching", last_observed_price: null, triggered_price: null, last_checked_at: null };
  assert.equal(alertStatus(base), "지켜보는 중");
  assert.match(alertStatus({ ...base, last_checked_at: "2026-12-23T00:00:00+09:00" }), /비교할 가격이 아직 없어요/);
  assert.match(alertStatus({ ...base, last_observed_price: 0 }), /지금 0원/);
  assert.match(alertStatus({ ...base, status: "triggered", triggered_price: 14000 }), /원하는 가격이 됐어요 · 14,000원/);
});

test("증빙 없는 제보를 확인된 가격처럼 말하지 않는다", () => {
  assert.match(reportStatus("pending_review"), /확인 대기/);
  assert.match(reportStatus("처음 보는 값"), /미포함/);
  assert.match(reportStatus("flagged"), /제외/);
});

test("서버 오류의 내부 문구를 그대로 보여 주지 않는다", () => {
  assert.equal(failText(new ApiError(409, { error: "duplicate_report", detail: "report_id=prp-1" })), "같은 업체와 가격을 오늘 이미 남겼어요.");
  assert.doesNotMatch(failText(new ApiError(422, { error: "invalid_price_sample", detail: "validation error for PriceSampleIn" })), /PriceSampleIn/);
});

test("일정대로 가도 남는 횟수는 기간 안에 끝나는 이용권만 말한다", () => {
  const b = { remaining_sessions: 25, scheduled: 5, expires_on: "2027-01-12" };
  assert.equal(leftover(b, 30, "2026-12-23"), 20);
  assert.equal(leftover(b, 14, "2026-12-23"), 0);
  assert.equal(leftover({ ...b, expires_on: null }, 30, "2026-12-23"), 0);
  assert.equal(leftover({ ...b, scheduled: 0 }, 30, "2026-12-23"), 0);
  assert.equal(sessionsText(6.32), "약 6.3회");
  assert.equal(sessionsText(null), "횟수 모름");
});

test("일정에서 빠진 이유를 알려 준다", () => {
  assert.equal(skipReason("expired"), "이미 끝난 이용권이에요");
  assert.equal(skipReason(null), "넣을 일정이 없어요");
});
