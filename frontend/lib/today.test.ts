import assert from "node:assert/strict";
import { test } from "node:test";
import { josa, nextCheck, todayItems } from "./today.ts";

const today = "2026-12-22";
const base = { active: [], passes: [{ pass_id: "p1", business: { name: "A필라테스", branch: "연남점" } }], loans: [], refunds: [], goals: [], priorities: [], today } as unknown as Parameters<typeof todayItems>[0];
const act = (id: string, decision = "ACTION") => ({ case_id: id, pass_id: "p1", decision, summary: "요약", classification: { notice_type: "closure" } });
const refund = (x: object) => ({ case_id: "c1", pass_id: "p1", status: "waiting", expected_refund_on: "2026-12-20", checked_event_id: "e", snooze_until: null, ...x });
const loan = (due_on: string, status = "active") => ({ loan: { loan_id: `l-${due_on}`, role: "lender", counterparty_ref: "친구 B", due_on, status } });
const run = (x: object) => todayItems({ ...base, ...x } as Parameters<typeof todayItems>[0]);

test("기한 지남 → 승인 → 보류 → 다가오는 기한 순서", () => {
  const got = run({ active: [act("h", "HOLD"), act("a")], refunds: [refund({})], loans: [loan("2026-12-24")] });
  assert.deepEqual(got.map((x) => x.bucket), [0, 1, 2, 3]);
  assert.equal(got[0].action, "받은 돈 확인하기");
});
test("같은 단계 안에서는 서버 순번을 따름", () => {
  const got = run({ active: [act("a"), act("b")], priorities: [{ kind: "case", id: "b", rank: 1, why: [] }, { kind: "case", id: "a", rank: 2, why: [] }] });
  assert.deepEqual(got.map((x) => x.key), ["case-b", "case-a"]);
});
test("먼 기한·끝난 약속·아직 안 지난 환불은 오늘 할 일이 아님", () => {
  assert.equal(run({ loans: [loan("2027-01-25"), loan("2026-12-01", "completed")], refunds: [refund({ expected_refund_on: "2027-01-25", checked_event_id: null }), refund({ status: "partial", expected_refund_on: "2027-01-25" })] }).length, 0);
});
test("이번 기한을 거절한 차용 카드는 홈 활성 카드에서 빠짐 (UI-01)", () => {
  const near = loan("2026-12-24");
  assert.equal(run({ loans: [near] }).length, 1);
  assert.equal(run({ loans: [{ ...near, deadline_declined: true }] }).length, 0);
  // 다른 약속은 그대로 남는다
  const other = loan("2026-12-23");
  assert.equal(run({ loans: [{ ...near, deadline_declined: true }, other] }).length, 1);
});
test("미룬 확인은 그날이 되면 다시 나옴", () => {
  assert.equal(run({ refunds: [refund({ status: "later", snooze_until: "2026-12-25" })] }).length, 0);
  assert.equal(run({ refunds: [refund({ status: "later", snooze_until: today })] }).length, 1);
});
test("다음 확인은 오늘 이후 가장 가까운 날짜", () => {
  assert.deepEqual(nextCheck({ loans: [loan("2027-01-25")] as never, refunds: [], week: [{ title: "할부", date: "2026-12-25" }, { title: "지난 일", date: "2026-12-01" }], today }), { date: "2026-12-25", what: "할부" });
});
test("조사", () => { assert.equal(josa("연남점", "이", "가"), "연남점이"); assert.equal(josa("요가", "이", "가"), "요가가"); assert.equal(josa("GYM", "이", "가"), "GYM이(가)"); });
test("금액은 서버가 준 값만 붙고, 모르거나 0이면 비움", () => {
  const near = loan("2026-12-24"), late = loan("2026-12-20");
  assert.equal(run({ loans: [{ ...near, balance: 120000 }] })[0].amount, 120000);
  assert.equal(run({ loans: [{ ...late, balance: 300000 }] })[0].amount, 300000);
  assert.equal(run({ loans: [{ ...near, balance: null }] })[0].amount, undefined);
  assert.equal(run({ refunds: [refund({ remaining_amount: 80000, expected_refund_amount: 200000 })] })[0].amount, 80000);
  assert.equal(run({ refunds: [refund({ remaining_amount: null, expected_refund_amount: 200000 })] })[0].amount, 200000);
  assert.equal(run({ refunds: [refund({ remaining_amount: 0, expected_refund_amount: 200000 })] })[0].amount, undefined);
});
