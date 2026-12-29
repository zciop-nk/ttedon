import assert from "node:assert/strict";
import test from "node:test";
import { destination, detail, type AgendaItem } from "./money-agenda.ts";

const item: AgendaItem = {
  id: "case/1", source: "case", kind: "check_refund", due_on: null, days_left: null,
};

test("refund links keep identifiers in one path segment", () => {
  assert.equal(destination(item), "/cases/case%2F1/refund");
  assert.equal(destination({ ...item, source: "goal" }), "/goals/case%2F1");
});

test("unknown, zero, and estimated amounts remain distinct", () => {
  assert.equal(detail(item), "");
  assert.equal(detail({ ...item, remaining_amount: 0 }), "0원");
  assert.equal(detail({ ...item, days_left: 0, unused_value: 3000, projected_unused_value: 500 }),
    "오늘 · 3,000원 · 예상 미사용 500원");
});
