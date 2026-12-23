import assert from "node:assert/strict";
import test from "node:test";
import { guessRelation } from "./relation.ts";

const pick = (t: string) => { const g = guessRelation(t); return g ? [g.word, ...g.choices] : null; };
test("언니·오빠·형·누나·동생은 가족인지 지인인지 묻는다", () => {
  assert.deepEqual(pick("언니 나 30만원만 빌려줘"), ["언니", "family", "acquaintance"]);
  assert.deepEqual(pick("[민서 언니] [오후 3:12] 1월 말에 갚을게"), ["언니", "family", "acquaintance"]);
  assert.deepEqual(pick("형한테 50만 원 빌려줬어"), ["형", "family", "acquaintance"]);
  assert.deepEqual(pick("오빠!! 고마워"), ["오빠", "family", "acquaintance"]);
});
test("엄마·아빠·친언니는 가족으로 추천한다", () => {
  assert.deepEqual(pick("엄마, 다음 달에 갚을게"), ["엄마", "family"]);
  assert.deepEqual(pick("아빠한테 빌려줬어"), ["아빠", "family"]);
  assert.deepEqual(pick("친언니한테 빌려줬어"), ["친언니", "family"]);
});
test("섞여 있으면 단정하지 않고 묻는다", () => assert.deepEqual(pick("언니 나야\n엄마 생신 때 갚을게"), ["언니", "family", "acquaintance"]));
test("다른 사람 얘기나 다른 낱말은 추천하지 않는다", () => {
  for (const t of ["엄마가 아파서 늦게 갚을게", "형편이 어려워", "인형 샀어", "동생이랑 놀았어", "1월 25일에 갚을게", ""]) assert.equal(pick(t), null, t);
});
