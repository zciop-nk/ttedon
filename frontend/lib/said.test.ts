import test from "node:test";
import assert from "node:assert/strict";
import { passesFor, timesIn, type UsePass } from "./said.ts";

const pass = (id: string, name: string, total: number | null, used: number | null) =>
  ({ pass_id: id, business: { name }, contract: { product_name: "이용권", total_sessions: total }, usage: { used_sessions: used } }) as unknown as UsePass;
const ALL = [pass("a", "가람 필라테스", 30, 3), pass("b", "나루 헬스", 20, 5), pass("c", "다온 요가", 10, 10), pass("d", "라온 헬스", null, null)];

test("말한 횟수만 읽고 '30회권'은 횟수로 세지 않는다", () => {
  assert.equal(timesIn("오늘 필라테스 다녀왔어"), 1);
  assert.equal(timesIn("헬스 두 번 갔어"), 2);
  assert.equal(timesIn("필라테스 30회권 오늘 썼어"), 1);
  assert.equal(timesIn("3회 사용했어"), 3);
});

test("이름이 맞는 이용권만, 모르면 고르게 한다", () => {
  assert.deepEqual(passesFor("필라테스 다녀왔어", ALL).map((p) => p.pass_id), ["a"]);
  assert.deepEqual(passesFor("오늘 다녀왔어", ALL).map((p) => p.pass_id), ["a", "b"]);
});

test("다 썼거나 횟수를 모르는 이용권에는 기록하지 않는다", () => {
  assert.ok(!passesFor("요가 다녀왔어", ALL).some((p) => p.pass_id === "c"));
  assert.ok(!passesFor("헬스 다녀왔어", ALL).some((p) => p.pass_id === "d"));
});
