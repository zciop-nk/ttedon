import test from "node:test";
import assert from "node:assert/strict";
import { endDelay, isIOS, isStopOnly, joinResults, separateEcho } from "./voice-listen.ts";

const SAID = ["강남 헬스장 PT는 12회 남았어요. 6월 10일까지 쓰면 돼요.", "강남 헬스장 피티는 열두 번 남았어요. 유월 십일까지 쓰면 돼요."];

test("떼돈이 읽은 말이 다시 들려도 끼어든 것으로 보지 않는다", () => {
  for (const heard of ["강남 헬스장", "헬스장 PT는 열두 번 남았어요", "12회 남았어요 6월 10일까지", "유월 십일까지 쓰면 돼요", "헬스장 피티는"])
    assert.equal(separateEcho(heard, SAID).barge, false, heard);
});

test("다른 말을 하면 끼어든 것으로 본다", () => {
  assert.deepEqual(separateEcho("그럼 환불은 얼마나 받을 수 있어", SAID), { barge: true, text: "그럼 환불은 얼마나 받을 수 있어" });
  assert.equal(separateEcho("그만", SAID).barge, true);
  assert.equal(separateEcho("잠깐만", SAID).barge, true);
});

test("메아리 뒤에 붙은 사용자 말만 남긴다", () => {
  assert.equal(separateEcho("열두 번 남았어요 그럼 친구한테 빌려준 돈은", SAID).text, "그럼 친구한테 빌려준 돈은");
});

test("사용자가 같은 낱말로 시작해도 앞말을 잃지 않는다", () => {
  assert.equal(separateEcho("헬스장 환불하면 얼마야", SAID).text, "헬스장 환불하면 얼마야");
});

test("떼돈이 하던 말에 '잠깐만'이 있으면 그 메아리로 스스로 멈추지 않는다", () => {
  assert.equal(separateEcho("잠깐만 확인해 볼게", ["잠깐만, 확인해 볼게."]).barge, false);
});

test("이어질 말투면 더 기다리고 끝난 말투면 빨리 답한다", () => {
  assert.ok(endDelay("남은 횟수 알려 줘", true) < endDelay("남은 횟수", true));
  assert.ok(endDelay("헬스장 이용권이 있는데", true) >= 1300);
  assert.ok(endDelay("남은 횟수 알려 줘", false) < endDelay("그리고", false));
});

test("겹쳐 오는 인식 결과를 두 번 쓰지 않는다", () => {
  assert.equal(joinResults(["남은", "남은 이용권", "남은 이용권 알려 줘"]), "남은 이용권 알려 줘");
  assert.equal(joinResults(["이번 달에", "환불받을 거 있어"]), "이번 달에 환불받을 거 있어");
  assert.equal(joinResults([" ", ""]), "");
});

test("멈추라는 말뿐이면 질문으로 보내지 않는다", () => {
  assert.equal(isStopOnly("그만"), true);
  assert.equal(isStopOnly("아니 됐어"), true);
  assert.equal(isStopOnly("아니 환불 말이야"), false);
});

test("아이패드도 iOS로 본다", () => {
  assert.equal(isIOS("Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X)", 5), true);
  assert.equal(isIOS("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", 5), true);
  assert.equal(isIOS("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", 0), false);
});
