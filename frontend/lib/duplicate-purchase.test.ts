import assert from "node:assert/strict";
import { test } from "node:test";
import { duplicateLevelLabel, duplicateTone } from "./duplicate-purchase.ts";

test("중복 구매 경고 단계를 색과 문장으로 바꾼다", () => {
  assert.equal(duplicateTone("warn"), "coral");
  assert.equal(duplicateTone("caution"), "amber");
  assert.equal(duplicateTone("ok"), "forest");
  assert.equal(duplicateLevelLabel("warn"), "겹치는 이용권이 있어요");
  assert.equal(duplicateLevelLabel("caution"), "확인해 볼 점이 있어요");
  assert.equal(duplicateLevelLabel("ok"), "겹치는 이용권이 없어요");
});
