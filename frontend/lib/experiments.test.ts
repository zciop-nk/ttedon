import assert from "node:assert/strict";
import { test } from "node:test";
import { CHECKOUT_EXPERIMENT, SHARE_CTA_EXPERIMENT, checkoutCopy, pickVariant, shareCtaCopy, variantFromAssignment } from "./experiments.ts";

test("점검 결제 문구는 A·B안이 서로 다르고 가격·잠긴 수를 그대로 보여 준다", () => {
  const a = checkoutCopy("A", 2900, 4);
  const b = checkoutCopy("B", 2900, 4);
  assert.equal(a.variant, "A");
  assert.notEqual(a.heading, b.heading);
  assert.match(a.heading, /4건/);
  assert.match(b.heading, /2,900원/);
  assert.equal(b.highlight, "price");
  assert.match(a.ctaNote, /전액 환불/);
  assert.ok(CHECKOUT_EXPERIMENT.length > 0);
});

test("공유 확인서 CTA 문구와 안전한 기본값", () => {
  assert.notEqual(shareCtaCopy("A").label, shareCtaCopy("B").label);
  assert.match(shareCtaCopy("B").label, /무료/);
  assert.ok(SHARE_CTA_EXPERIMENT.length > 0);
  assert.equal(pickVariant("B"), "B");
  assert.equal(pickVariant("Z"), "A");
  assert.equal(pickVariant(undefined), "A");
  assert.equal(variantFromAssignment(null), "A");
  assert.equal(variantFromAssignment({ variant: "B" }), "B");
});
