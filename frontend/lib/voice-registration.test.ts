import assert from "node:assert/strict";
import { test } from "node:test";
import {
  formatBytes,
  formatDuration,
  registrationStatusNote,
  registrationSummary,
  voiceRegistrationStatusLabel,
  voiceSampleProblem,
  voiceSubmitProblem,
} from "./voice-registration.ts";

test("음성 샘플 파일 점검", () => {
  assert.equal(voiceSampleProblem(null), "내 목소리를 녹음한 오디오 파일을 골라 주세요.");
  assert.equal(voiceSampleProblem({ name: "note.txt", size: 100 }), "wav·mp3·m4a·webm·ogg 오디오만 올릴 수 있어요.");
  assert.equal(voiceSampleProblem({ name: "voice.wav", size: 0 }), "빈 파일이에요. 다른 녹음 파일을 골라 주세요.");
  assert.equal(voiceSampleProblem({ name: "voice.wav", size: 10 * 1024 * 1024 + 1 }), "10MB 이하 녹음 파일만 올릴 수 있어요.");
  assert.equal(voiceSampleProblem({ name: "voice.M4A", size: 2048 }), "");
});

test("동의 전에는 신청하지 못한다", () => {
  assert.equal(voiceSubmitProblem({ name: "voice.wav", size: 2048 }, false), "내가 직접 녹음한 목소리라는 동의에 체크해 주세요.");
  assert.equal(voiceSubmitProblem({ name: "voice.wav", size: 2048 }, true), "");
  assert.equal(voiceSubmitProblem(null, true), "내 목소리를 녹음한 오디오 파일을 골라 주세요.");
});

test("상태·요약 표시", () => {
  assert.equal(voiceRegistrationStatusLabel("external_pending"), "법무 확인 대기");
  assert.equal(voiceRegistrationStatusLabel("ready"), "ready");
  assert.equal(formatDuration(1.54), "1.5초");
  assert.equal(formatBytes(2048), "2KB");
  assert.equal(formatBytes(1.5 * 1024 * 1024), "1.5MB");
  const summary = registrationSummary({
    sample: { filename: "my-voice.wav", content_type: "audio/wav", format: "wav", size_bytes: 24000, duration_s: 1.5, sha256: "x", stored: false, note: "" },
  });
  assert.equal(summary, "my-voice.wav · wav · 1.5초 · 23KB");
  assert.match(registrationStatusNote({ status: "external_pending", note: "" }), /법무 확인 전/);
  assert.match(registrationStatusNote({ status: "external_pending", note: "" }), /실제 음성 복제·합성에는 아직 쓰지 않아요/);
});
