import test from "node:test";
import assert from "node:assert/strict";
import { koreanVoices, listenOnce, pickEngines, prosody, resolveVoice, speakable } from "./browser-voice.ts";

const env = (o: Partial<{ hasSynthesis: boolean; hasRecognition: boolean; serverSpeech: boolean; serverStt: boolean }>) =>
  ({ hasSynthesis: false, hasRecognition: false, serverSpeech: false, serverStt: false, ...o });

test("without server speech the browser engine is used, never a fake server success", () => {
  assert.deepEqual(pickEngines(env({ hasSynthesis: true, hasRecognition: true })), { speak: "browser", listen: "browser" });
  assert.deepEqual(pickEngines(env({ serverSpeech: true, serverStt: true, hasSynthesis: true })), { speak: "server", listen: "server" });
  assert.deepEqual(pickEngines(env({})), { speak: "text", listen: "text" });
  assert.deepEqual(pickEngines(env({ serverSpeech: true, hasSynthesis: true, hasRecognition: true }), "browser"), { speak: "browser", listen: "browser" });
});

test("only installed Korean voices are offered and a missing saved voice is not forced", () => {
  const vs = [{ name: "Samantha", lang: "en-US" }, { name: "Yuna", lang: "ko-KR", localService: true }, { name: "Google 한국의", lang: "ko-KR" }];
  assert.deepEqual(koreanVoices(vs).map((v) => v.name), ["Yuna", "Google 한국의"]);
  assert.equal(resolveVoice(vs, "Google 한국의")?.name, "Google 한국의");
  assert.equal(resolveVoice(vs, "없는 목소리")?.name, "Yuna");
  assert.equal(resolveVoice([{ name: "Samantha", lang: "en-US" }], null), null);
});

test("amounts are read naturally without changing the stored value", () => {
  assert.equal(speakable("남은 금액 1,620,000원이에요"), "남은 금액 162만 원이에요");
  assert.equal(speakable("192만 원"), "192만 원");
  assert.equal(speakable("30000원"), "3만 원");
  assert.equal(speakable("12,500원"), "1만 2,500 원");
});

test("style prosody stays within a small range", () => {
  for (const s of ["calm", "bright", "careful", "relief", "unknown"]) { const p = prosody(s); assert.ok(p.rate >= 0.85 && p.rate <= 1.1 && p.pitch >= 0.95 && p.pitch <= 1.1); }
});

// 브라우저 인식 흉내. results에는 실제처럼 처음부터 지금까지의 결과가 모두 들어 있다.
class FakeSR {
  static last: FakeSR; onresult: ((e: unknown) => void) | null = null; onerror: ((e: { error: string }) => void) | null = null; onend: (() => void) | null = null;
  constructor() { FakeSR.last = this; }
  start() {} stop() { this.onend?.(); } abort() { this.onerror?.({ error: "aborted" }); this.onend?.(); }
  hear(...parts: [string, boolean][]) { this.onresult?.({ results: parts.map(([transcript, isFinal]) => Object.assign([{ transcript }], { isFinal })) }); }
}
const withSR = async (run: () => Promise<void>) => {
  const g = globalThis as unknown as { window?: unknown }; const old = g.window; g.window = { webkitSpeechRecognition: FakeSR };
  try { await run(); } finally { g.window = old; }
};

test("browser listening keeps each phrase once and reports what it hears so far", () => withSR(async () => {
  const seen: string[] = [], p = listenOnce({ onInterim: (t) => seen.push(t) });
  FakeSR.last.hear(["받을 돈", false]);
  FakeSR.last.hear(["받을 돈 ", true]);
  FakeSR.last.hear(["받을 돈 ", true], ["얼마야", true]);
  FakeSR.last.onend?.();
  assert.equal(await p, "받을 돈 얼마야");
  assert.deepEqual(seen, ["받을 돈", "받을 돈 ", "받을 돈 얼마야"]);
}));

test("pressing done keeps the words heard so far, cancel throws them away", () => withSR(async () => {
  const done = new AbortController(), p = listenOnce({ done: done.signal });
  FakeSR.last.hear(["새 알림 있어", false]); done.abort();
  assert.equal(await p, "새 알림 있어");
  const cancel = new AbortController(), q = listenOnce({ signal: cancel.signal });
  FakeSR.last.hear(["새 알림 있어", false]); cancel.abort();
  assert.equal(await q, "");
}));

test("a refused microphone is an error, silence is not", () => withSR(async () => {
  const p = listenOnce(); FakeSR.last.onerror?.({ error: "not-allowed" }); await assert.rejects(p, /not-allowed/);
  const q = listenOnce(); FakeSR.last.onerror?.({ error: "no-speech" }); assert.equal(await q, "");
}));
