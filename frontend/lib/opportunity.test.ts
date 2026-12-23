import assert from "node:assert/strict";
import { test } from "node:test";
import { opportunityAmount, opportunityHeadline, opportunityTone } from "./opportunity.ts";

test("기회 종류별 색과 머리말", () => {
  assert.equal(opportunityTone("refund"), "coral");
  assert.equal(opportunityTone("transfer"), "forest");
  assert.equal(opportunityTone("price"), "amber");
  assert.equal(opportunityHeadline({ refund: 1, transfer: 2, price: 0 }), "환불 1 · 양도 2");
  assert.equal(opportunityHeadline({ refund: 0, transfer: 0, price: 0 }), "");
});

test("금액을 모르는 기회는 금액을 지어내지 않는다", () => {
  assert.equal(opportunityAmount({ amount: 450000 }), "450,000원");
  assert.equal(opportunityAmount({ amount: null }), "");
});
