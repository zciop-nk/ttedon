import test from "node:test";
import assert from "node:assert/strict";
import { ApiError } from "./api.ts";
import { clock, formatFromMime, micErrorMessage, pickRecordingFormat, recognitionErrorMessage, recordingBlocker, speechOutcome, sttErrorMessage, transcriptOutcome } from "./voice.ts";

test("stub or fallback transcripts are never treated as recognised speech", () => {
  assert.deepEqual(transcriptOutcome({ transcript: "안녕하세요", provider: "stub" }), { kind: "no_key" });
  assert.deepEqual(transcriptOutcome({ transcript: "안녕하세요", provider: "stub", warning: "OpenAI STT 호출 실패(URLError) — 스텁으로 대체" }), { kind: "fallback" });
  assert.deepEqual(transcriptOutcome({ transcript: "내 이용권", provider: "openai", warning: "x" }), { kind: "fallback" });
  assert.deepEqual(transcriptOutcome({ transcript: "  ", provider: "openai" }), { kind: "empty" });
  assert.deepEqual(transcriptOutcome({ transcript: " 내 이용권 보여 줘 ", provider: "openai" }), { kind: "real", text: "내 이용권 보여 줘" });
});

test("stub silence is never played as speech", () => {
  assert.equal(speechOutcome({ provider: "stub", audio_base64: "UklGRg==" }).kind, "no_key");
  assert.equal(speechOutcome({ provider: "stub", warning: "OpenAI TTS 호출 실패", audio_base64: "UklGRg==" }).kind, "fallback");
  assert.equal(speechOutcome({ provider: "openai", audio_base64: null }).kind, "fallback");
  assert.equal(speechOutcome({ provider: "openai", audio_base64: "SUQz" }).kind, "real");
});

test("picks a recording format the server accepts", () => {
  assert.equal(pickRecordingFormat((m) => m.startsWith("audio/webm"))?.ext, "webm");
  assert.equal(pickRecordingFormat((m) => m === "audio/mp4")?.ext, "m4a"); // Safari
  assert.equal(pickRecordingFormat(() => false), null);
  assert.equal(pickRecordingFormat(() => { throw new Error("x"); }), null);
  const webm = pickRecordingFormat(() => true)!;
  assert.equal(formatFromMime("audio/mp4;codecs=mp4a.40.2", webm).ext, "m4a");
  assert.equal(formatFromMime("", webm).ext, "webm");
});

test("explains blocked microphones and failed uploads", () => {
  assert.match(recordingBlocker({ secure: false, hasMedia: true, hasRecorder: true })!, /https/);
  assert.match(recordingBlocker({ secure: true, hasMedia: true, hasRecorder: false })!, /지원하지/);
  assert.equal(recordingBlocker({ secure: true, hasMedia: true, hasRecorder: true }), null);
  assert.match(micErrorMessage({ name: "NotAllowedError" }), /권한/);
  assert.match(micErrorMessage({ name: "NotFoundError" }), /찾지/);
  assert.match(sttErrorMessage(new ApiError(413, { error: "file_too_large" })), /길어요/);
  assert.match(sttErrorMessage(new ApiError(502, { error: "stt_failed" })), /바꾸지/);
  assert.match(sttErrorMessage(new ApiError(503, { error: "voice_not_configured" })), /아직 설정되지/);
  assert.match(sttErrorMessage(new ApiError(429, { error: "voice_budget_exceeded" })), /한 시간에/);
  assert.match(sttErrorMessage(new TypeError("fetch")), /닿지/);
  assert.equal(clock(65.4), "1:05");
});

test("encodeWavPcm16 writes a mono 16bit RIFF/WAVE header and clips samples", async () => {
  const { encodeWavPcm16 } = await import("./voice.ts");
  const samples = new Float32Array([0, 0.5, -0.5, 2, -2]);
  const blob = encodeWavPcm16(samples, 16000);
  assert.equal(blob.type, "audio/wav");
  const dv = new DataView(await blob.arrayBuffer());
  const tag = (o: number) => String.fromCharCode(dv.getUint8(o), dv.getUint8(o + 1), dv.getUint8(o + 2), dv.getUint8(o + 3));
  assert.equal(tag(0), "RIFF"); assert.equal(tag(8), "WAVE"); assert.equal(tag(12), "fmt "); assert.equal(tag(36), "data");
  assert.equal(dv.getUint32(4, true), 36 + samples.length * 2);
  assert.equal(dv.getUint16(20, true), 1); assert.equal(dv.getUint16(22, true), 1);
  assert.equal(dv.getUint32(24, true), 16000); assert.equal(dv.getUint32(28, true), 32000);
  assert.equal(dv.getUint16(34, true), 16); assert.equal(dv.getUint32(40, true), samples.length * 2);
  assert.equal(dv.getInt16(44, true), 0);
  assert.equal(dv.getInt16(46, true), Math.round(0.5 * 0x7fff));
  assert.equal(dv.getInt16(48, true), Math.round(-0.5 * 0x8000));
  assert.equal(dv.getInt16(50, true), 0x7fff); // clipped +2
  assert.equal(dv.getInt16(52, true), -0x8000); // clipped -2
});

test("browser recognition errors tell the user what to do next", () => {
  assert.match(recognitionErrorMessage("not-allowed"), /권한/);
  assert.match(recognitionErrorMessage("audio-capture"), /마이크를 찾지/);
  assert.match(recognitionErrorMessage("network"), /다시 누르거나 글로/);
  assert.match(recognitionErrorMessage(""), /다시 누르거나 글로/);
});
