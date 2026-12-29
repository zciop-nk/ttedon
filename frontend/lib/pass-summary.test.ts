import test from "node:test";
import assert from "node:assert/strict";
import { passSummary } from "./pass-summary.ts";
const p = { pass_id:"p", contract:{price:1200000, total_sessions:30, expires_on:"2027-01-28"}, payment:{amount:1200000}, usage:{used_sessions:18} };
test("deduplicate; never invent visit frequency", () => {
  const s = passSummary([p,p],"2027-01-01",{});
  assert.equal(s.total,480000);
  assert.equal(s.rows[0].plan,null);
  assert.equal(passSummary([p],"2027-01-01",{p:"1"}).rows[0].plan?.atRisk,320000);
});
test("expiry inclusive, then review", () => {
  assert.equal(passSummary([p],"2027-01-28",{}).rows[0].days,1);
  assert.equal(passSummary([p],"2027-01-29",{}).total,0);
});
test("missing or conflicting data and closed passes", () => {
  const s = passSummary([{...p,usage:{used_sessions:null}},{...p,pass_id:"b",payment:{amount:9}},{...p,pass_id:"c",resolutions:[{settles_all:true}]}],"2027-01-01",{});
  assert.equal(s.total,0);
  assert.equal(s.review,2);
});
