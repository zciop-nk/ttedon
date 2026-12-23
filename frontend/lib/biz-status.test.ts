import assert from "node:assert/strict";
import { test } from "node:test";
import { bizSourceNote, bizTone, type PassBizStatus } from "./biz-status.ts";

const status = (over: Partial<PassBizStatus> = {}): PassBizStatus => ({
  pass_id: "pass-a",
  business_name: "A필라테스 연남점",
  biz_reg_no_masked: "000-**-***01",
  checked: true,
  lookup_ok: true,
  status: "active",
  label: "정상 영업",
  closed_on: null,
  source: "fake",
  live_lookup: false,
  verdict: { decision: "SILENT", reason: "no_impact", message: "정상 영업 중이에요." },
  message: "국세청 기준으로 정상 영업 중이에요.",
  as_of: "2026-12-23",
  ...over,
});

test("사업자 상태에 맞는 색을 고른다", () => {
  assert.equal(bizTone(status()), "forest");
  assert.equal(bizTone(status({ status: "closed" })), "coral");
  assert.equal(bizTone(status({ status: "suspended" })), "amber");
  assert.equal(bizTone(status({ status: "unregistered" })), "amber");
  assert.equal(bizTone(status({ lookup_ok: false })), "amber");
  assert.equal(bizTone(status({ checked: false })), "");
});

test("연습용 명부 조회를 국세청 조회처럼 말하지 않는다", () => {
  assert.match(bizSourceNote(status()), /연습용 자료/);
  assert.match(bizSourceNote(status({ live_lookup: true, source: "nts" })), /국세청 사업자등록 상태조회 \(000-\*\*-\*\*\*01\)/);
  assert.match(bizSourceNote(status({ checked: false })), /사업자등록번호를 적으면/);
  assert.match(bizSourceNote(status({ lookup_ok: false })), /확인하지 못했어요/);
});
