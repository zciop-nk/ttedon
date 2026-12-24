import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import test from "node:test";
import { allClipUrls, CHARACTER_VOICES, clipUrls, knownLines } from "./voice-lines.ts";

test("정해 둔 말만 있으면 문장 순서대로 찾는다", () => {
  assert.deepEqual(knownLines("안녕! 나 떼돈이야.  앞으로 네 돈은 나랑 같이 챙기자."), ["안녕! 나 떼돈이야.", "앞으로 네 돈은 나랑 같이 챙기자."]);
});

test("모르는 문장이 하나라도 섞이면 쓰지 않는다", () => {
  for (const s of ["", "안녕! 남은 횟수는 12회예요.", "안녕!!", "좋아요!그래요"]) assert.equal(knownLines(s), null, s);
});

test("목록에 없는 목소리로는 찾지 않는다", () => {
  assert.equal(clipUrls("someone", "안녕!"), null);
  assert.equal(clipUrls(null, "안녕!"), null);
});

test("네 목소리 모두 파일이 있다", () => {
  const missing = CHARACTER_VOICES.flatMap(allClipUrls).filter((u) => !existsSync(new URL(`../public${u}`, import.meta.url)));
  assert.deepEqual(missing, []);
});
