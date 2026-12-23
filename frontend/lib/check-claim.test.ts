import assert from "node:assert/strict";
import { test } from "node:test";
import { checkHref, clearPendingClaim, PENDING_CLAIM_KEY, PENDING_CLAIM_TTL_MS, readPendingClaim, rememberPendingClaim } from "./check-claim.ts";

function memory() {
  const data = new Map<string, string>();
  return {
    data,
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  };
}

test("로그인 전에 적어 둔 점검을 로그인 뒤에 다시 찾고, 끝나면 지운다", () => {
  const s = memory();
  assert.equal(readPendingClaim(1000, s), null);
  assert.equal(rememberPendingClaim("chk-1", 1000, s), true);
  assert.equal(readPendingClaim(1000 + PENDING_CLAIM_TTL_MS - 1, s), "chk-1");
  clearPendingClaim(s);
  assert.equal(readPendingClaim(1001, s), null);
});

test("보관 시간이 지났거나 깨진 표시는 쓰지 않고 지운다", () => {
  const s = memory();
  rememberPendingClaim("chk-1", 1000, s);
  assert.equal(readPendingClaim(1000 + PENDING_CLAIM_TTL_MS, s), null);
  assert.equal(s.data.has(PENDING_CLAIM_KEY), false);
  for (const bad of ["{", "null", '{"check_id":3,"at":1}', '{"check_id":"chk-1"}']) {
    s.setItem(PENDING_CLAIM_KEY, bad);
    assert.equal(readPendingClaim(1000, s), null);
  }
});

test("저장소를 쓸 수 없으면 이어진다고 하지 않는다", () => {
  assert.equal(rememberPendingClaim("chk-1", 1, null), false);
  const full = { ...memory(), setItem: () => { throw new Error("quota"); } };
  assert.equal(rememberPendingClaim("chk-1", 1, full), false);
});

test("checkHref: 점검 번호를 안전하게 붙인다", () => {
  assert.equal(checkHref("chk-a&b"), "/check?check_id=chk-a%26b");
});
