import assert from "node:assert/strict";
import { test } from "node:test";
import { VISITOR_KEY, getVisitorId, newVisitorId } from "./visitor.ts";

function memoryStorage(initial: Record<string, string> = {}) {
  const data: Record<string, string> = { ...initial };
  return {
    data,
    getItem: (k: string) => (k in data ? data[k] : null),
    setItem: (k: string, v: string) => { data[k] = v; },
  };
}

test("방문자 식별자는 처음 한 번 만들고 다음에는 같은 값을 쓴다", () => {
  const storage = memoryStorage();
  const first = getVisitorId(storage, () => 0.5);
  assert.match(first, /^v-[a-z0-9]+-[a-z0-9]+$/);
  assert.equal(storage.data[VISITOR_KEY], first);
  assert.equal(getVisitorId(storage, () => 0.9), first);
});

test("저장된 값이 이상하면 새로 만들고, 저장소가 없으면 anonymous", () => {
  const broken = memoryStorage({ [VISITOR_KEY]: "한글 이름!" });
  const fresh = getVisitorId(broken, () => 0.1);
  assert.notEqual(fresh, "한글 이름!");
  assert.equal(getVisitorId(null), "anonymous");
  const throwing = { getItem: () => { throw new Error("blocked"); }, setItem: () => {} };
  assert.equal(getVisitorId(throwing), "anonymous");
  assert.match(newVisitorId(() => 0.25), /^v-/);
});
