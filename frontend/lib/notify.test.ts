import test from "node:test";
import assert from "node:assert/strict";
import { targetHref, untilLabel } from "./notify.ts";

test("routes every notification target to its own screen", () => {
  assert.equal(targetHref({ type: "case", case_id: "c 1", pass_id: "p" }), "/cases/c%201");
  assert.equal(targetHref({ type: "loan", loan_id: "l1", case_id: "x" }), "/loans/l1");
  assert.equal(targetHref({ type: "refund", case_id: "c2", pass_id: "p" }), "/cases/c2/refund");
  assert.equal(targetHref({ type: "pass", pass_id: "pass-a" }), "/passes/pass-a");
  assert.equal(targetHref({ type: "market_deal", application_id: "apl-1" }), "/market/deals/apl-1");
  assert.equal(targetHref({ type: "market_chat", chat_id: "cht-1" }), "/market/chats/cht-1");
  assert.equal(targetHref({ type: "market_match", listing_id: "lst-1", wanted_id: "w" }), "/market/listings/lst-1/detail");
  assert.equal(targetHref({ type: "support_ticket", ticket_id: "t" }), "/settings/support");
  assert.equal(targetHref({ type: "weekly" }), null);
  assert.equal(untilLabel("2026-12-28T09:00:00+09:00"), "12월 28일까지");
  assert.equal(untilLabel("nope"), "");
});
