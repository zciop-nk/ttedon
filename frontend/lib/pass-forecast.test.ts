import test from "node:test";
import assert from "node:assert/strict";
import { forecast, type PassInput } from "./pass-forecast.ts";

const check = (patch: Partial<PassInput>) => forecast({ amount: "1,200,000", total: "30", used: "8", days: "", weekly: "", ...patch });
test("optional pace and unrounded unit cost", () => {
  assert.deepEqual(check({}), { remaining: 22, value: 880000, plan: null });
  assert.equal(check({amount:"100", total:"3", used:"1"}).value, 67);
});
test("28 days, 12 remaining, once per week", () => {
  assert.deepEqual(check({used:"18", days:"28", weekly:"1"}).plan, {unused:8, atRisk:320000, required:3});
});
test("no days or visits, sufficient pace and fully used", () => {
  assert.deepEqual(check({days:"0",weekly:"2"}).plan,{unused:22,atRisk:880000,required:null});
  assert.equal(check({days:"7",weekly:"0"}).plan?.unused,22);
  assert.equal(check({days:"28",weekly:"6"}).plan?.unused,0);
  assert.equal(check({used:"30"}).value,0);
});
for (const patch of [{amount:"1,00"}, {amount:"1e3"}, {total:"0"}, {used:"31"}, {used:"-1"}, {used:""}, {days:"7"}, {weekly:"2"}, {days:"1.5",weekly:"2"}]) {
  test("reject " + JSON.stringify(patch), () => assert.ok(check(patch).error));
}
