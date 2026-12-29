import test from "node:test";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { afterReply, mouthFor, mouthSrc, talkFace } from "./voice-avatar.ts";
import { VOICE_FACE, VOICE_STATE_LABEL } from "./voice-agent.ts";

test("입은 소리가 날 때만 열리고 조용하면 바로 닫힌다", () => {
  assert.equal(mouthFor(0, 0), 0);
  assert.equal(mouthFor(0, 2), 0);
  assert.equal(mouthFor(0.05, 0), 1);
  assert.equal(mouthFor(0.12, 0), 2);
});

test("경계에서 입이 떨리지 않는다", () => {
  assert.equal(mouthFor(0.09, 2), 2);
  assert.equal(mouthFor(0.09, 1), 1);
  assert.equal(mouthFor(0.02, 1), 1);
  assert.equal(mouthFor(0.02, 0), 0);
});

test("감정에 맞는 얼굴로 말하고 그림이 모두 있다", () => {
  assert.equal(talkFace("comfort"), "E13");
  assert.equal(talkFace("joy"), "E03");
  assert.equal(talkFace(null), "E04");
  for (const f of ["E04", "E13", "E03"] as const) for (const n of [0, 1, 2] as const)
    assert.ok(existsSync(new URL(`../public${mouthSrc(f, n)}`, import.meta.url)), `${f}-${n}`);
});

test("모든 상태에 얼굴 그림과 안내가 있다", () => {
  for (const [state, face] of Object.entries(VOICE_FACE)) {
    assert.ok(existsSync(new URL(`../public/characters/${face}.webp`, import.meta.url)), state);
    assert.ok(VOICE_STATE_LABEL[state as keyof typeof VOICE_STATE_LABEL]);
  }
});

test("답을 다 읽은 뒤 얼굴은 결과를 따른다", () => {
  assert.equal(afterReply({ pending_confirmation: { confirmation_id: "c" } }, "achievement"), "check");
  assert.equal(afterReply({ blocked: { reason: "payment_blocked" } }), "caution");
  assert.equal(afterReply({ intent: "goals" }), "progress");
  assert.equal(afterReply({ intent: "passes" }, "neutral"), null);
});
