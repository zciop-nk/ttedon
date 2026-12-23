import assert from "node:assert/strict";
import test from "node:test";
import { dateIn, readChat, readTalk, wonIn } from "./talk.ts";
import { firstIntent, pickName } from "./first-meet.ts";
import { packTurns, unpackTurns } from "./chat-log.ts";

const T = "2026-12-22";
test("금액: 숫자·한글·억을 원으로 읽고, 없으면 null", () => {
  assert.equal(wonIn("240만 원"), 2_400_000); assert.equal(wonIn("1,500,000원"), 1_500_000); assert.equal(wonIn("백만원"), 1_000_000);
  assert.equal(wonIn("삼십만원"), 300_000); assert.equal(wonIn("1억 2천만 원"), 120_000_000); assert.equal(wonIn("3개월"), null); assert.equal(wonIn("친구가 빌려 갔어"), null);
});
test("날짜: 연도가 없으면 앞으로 올 날, 지난 일은 지난 날, 없는 날은 null", () => {
  assert.equal(dateIn("1월 25일까지", T), "2027-01-25"); assert.equal(dateIn("12월 20일에 결제", T, false), "2026-12-20");
  assert.equal(dateIn("2027년 3월 2일", T), "2027-03-02"); assert.equal(dateIn("어제", T, false), "2026-12-21"); assert.equal(dateIn("2월 30일", T), null);
});
test("차용 문장", () => {
  const r = readTalk("친구 B한테 100만 원 1월 25일까지 무이자로 빌려줬어", T);
  assert.equal(r.kind, "loan"); if (r.kind !== "loan") return;
  assert.deepEqual(r.loan, { who: "친구 B", amount: "1000000", due: "2027-01-25", interest: "none_explicit", basis: "" });
});
test("차용: 말하지 않은 값은 비워 둔다", () => {
  const r = readTalk("동생에게 돈 빌려줬어", T);
  assert.ok(r.kind === "loan" && r.loan.amount === "" && r.loan.due === "" && r.loan.interest === "unknown");
});
test("이용권 문장", () => {
  const r = readTalk("온유필라테스 망원점 30회권 150만 원 6개월 할부로 어제 끊었어", T);
  assert.equal(r.kind, "pass"); if (r.kind !== "pass") return;
  assert.equal(r.pass.name, "온유필라테스"); assert.equal(r.pass.branch, "망원점"); assert.equal(r.pass.sessions, "30"); assert.equal(r.pass.amount, "1500000");
  assert.equal(r.pass.method, "card_installment"); assert.equal(r.pass.months, "6"); assert.equal(r.pass.paidOn, "2026-12-21"); assert.equal(r.pass.expiresOn, "");
});
test("개월권은 횟수를 지어내지 않고, 무슨 말인지 모르면 unknown", () => {
  const r = readTalk("헬스장 3개월권 등록해 줘", T);
  assert.ok(r.kind === "pass" && r.pass.product === "3개월 이용권" && r.pass.sessions === "" && r.pass.amount === "");
  assert.equal(readTalk("오늘 날씨 어때", T).kind, "unknown"); assert.equal(readTalk("", T).kind, "unknown");
});
test("첫 만남: 이름과 관심사", () => {
  assert.equal(pickName("민지라고 불러 줘."), "민지"); assert.equal(pickName("제 이름은 민지예요"), "민지"); assert.equal(pickName("안녕, 나는 민지야"), "민지"); assert.equal(pickName("민지"), "민지"); assert.equal(pickName("  "), null); assert.equal(pickName("가".repeat(21)), null);
  assert.equal(firstIntent("헬스장이 문 닫는대"), "notice"); assert.equal(firstIntent("헬스장이 문을 닫는대"), "notice"); assert.equal(firstIntent("이용권 만료일 알려 줘"), "ask"); assert.equal(firstIntent("빌려준 돈 언제 받아?"), "ask"); assert.equal(firstIntent("친구가 돈을 안 갚아"), "loan"); assert.equal(firstIntent("필라테스 끊었어"), "pass"); assert.equal(firstIntent("그냥 둘러볼게"), "look"); assert.equal(firstIntent("만료일 알려 줘"), "ask");
});
test("대화 기록: 끝난 대화만 남기고 확인 카드·재생 상태는 버린다", () => {
  const reply = { reply: "네", intent: "x", pending_confirmation: { action: "a" } as never, blocked: null, budget: { requests_used: 1, requests_limit: 2 } };
  const p = packTurns([{ id: 1, me: "a", reply, speech: "playing" }, { id: 2, me: "b" }]);
  assert.equal(p.length, 1); assert.equal(p[0].reply?.pending_confirmation, null); assert.equal(p[0].speech, undefined);
  assert.deepEqual(unpackTurns("깨진 값"), []); assert.equal(unpackTurns(JSON.stringify(p)).length, 1);
});
test("카톡 글: 하나뿐인 금액·날짜만 채운다", () => {
  assert.deepEqual(readChat("[민서] [오후 3:12] 언니 나 30만 원만 빌려줘\n[민서] [오후 3:13] 1월 25일까지 갚을게", T), { amount: "300000", due: "2027-01-25" });
  assert.deepEqual(readChat("30만 원 빌려줘\n아니 50만 원\n1월 5일에 만나자", T), { amount: "", due: "" });
});
