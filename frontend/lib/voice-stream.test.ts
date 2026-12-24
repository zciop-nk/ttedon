import test from "node:test";
import assert from "node:assert/strict";
import { AudioChunkQueue, StreamError, cancelVoiceStream, consumeVoiceStream, parseSseBuffer, streamSupported,
  type PlaybackHandle, type StreamEvent } from "./voice-stream.ts";

const sse = (events: object[]) => events.map((e) => `event: ${(e as { event: string }).event}\ndata: ${JSON.stringify(e)}\n\n`).join("");
const encoder = new TextEncoder();

function responseFromChunks(chunks: string[], status = 200): Response {
  let i = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (i >= chunks.length) { controller.close(); return; }
      controller.enqueue(encoder.encode(chunks[i++]));
    },
  });
  return new Response(body, { status, headers: { "Content-Type": "text/event-stream" } });
}

function deferred() {
  let resolve!: () => void; let reject!: (e: unknown) => void;
  const promise = new Promise<void>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

test("parseSseBuffer splits events and keeps an incomplete tail across chunks", () => {
  const all = sse([{ event: "start", stream_id: "st-1", provider: "local", tts: true }, { event: "text", index: 0, text: "하나." }]);
  const cut = Math.floor(all.length / 2);
  const first = parseSseBuffer(all.slice(0, cut));
  assert.equal(first.events.length + first.rest.length > 0, true);
  const second = parseSseBuffer(first.rest + all.slice(cut));
  const events = [...first.events, ...second.events];
  assert.deepEqual(events.map((e) => e.event), ["start", "text"]);
  assert.equal((events[1] as { text: string }).text, "하나.");
  assert.deepEqual(parseSseBuffer(": keep-alive\n\n").events, []);
  assert.deepEqual(parseSseBuffer("data: {broken\n\n").events, []);
});

test("AudioChunkQueue plays chunks in index order and never twice", async () => {
  const gates: ReturnType<typeof deferred>[] = [];
  const order: string[] = [];
  const q = new AudioChunkQueue((src) => {
    const d = deferred(); gates.push(d); order.push(src);
    return { promise: d.promise, stop: () => d.resolve() } as PlaybackHandle;
  });
  assert.equal(q.enqueue(0, "a0"), true);
  assert.equal(q.enqueue(1, "a1"), true);
  assert.equal(q.enqueue(2, "a2"), true);
  assert.equal(q.enqueue(1, "dup"), false); // 같은 index 중복 무시
  assert.equal(q.enqueue(0, "dup0"), false);
  await Promise.resolve();
  assert.deepEqual(order, ["a0"]);
  gates[0].resolve();
  await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(order, ["a0", "a1"]);
  gates[1].resolve();
  await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(order, ["a0", "a1", "a2"]);
  gates[2].resolve();
  await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(q.playedIndices, [0, 1, 2]);
  assert.equal(q.idle, true);
});

test("AudioChunkQueue interrupt stops current playback and discards queued chunks", async () => {
  const gates: ReturnType<typeof deferred>[] = [];
  const stopped: string[] = [];
  const q = new AudioChunkQueue((src) => {
    const d = deferred(); gates.push(d);
    return { promise: d.promise, stop: () => { stopped.push(src); d.resolve(); } };
  });
  q.enqueue(0, "a0"); q.enqueue(1, "a1"); q.enqueue(2, "a2");
  await Promise.resolve();
  gates[0].resolve();
  await new Promise((r) => setTimeout(r, 5));
  assert.equal(q.playing, true); // 1 재생 중
  q.interrupt(); // Barge-in
  await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(stopped, ["a1"]); // 지금 재생 중이던 1 정지
  assert.deepEqual(q.playedIndices, [0]);
  assert.deepEqual(q.discardedIndices, [1, 2]); // 대기 중이던 2 폐기
  assert.equal(q.idle, true);
  // 중단 뒤 늦게 도착한 resolve는 무시된다
  gates[1].resolve();
  await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(q.playedIndices, [0]);
  // 중단 뒤 새 index는 다시 재생된다
  q.enqueue(3, "a3");
  await Promise.resolve();
  gates[2].resolve(); // 새로 재생한 a3
  await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(q.playedIndices, [0, 3]);
});

test("consumeVoiceStream forwards text and audio events in order and finishes on done", async () => {
  const body = responseFromChunks([
    sse([{ event: "start", stream_id: "st-1", provider: "local", tts: true }, { event: "text", index: 0, text: "하나." }]),
    sse([{ event: "audio", index: 0, content_type: "audio/wav", provider: "local", audio_base64: "AA==" }, { event: "done", reply: "하나.", tts: true }]),
  ]);
  const calls: { url: string; init?: RequestInit }[] = [];
  const fetchImpl = async (url: string, init?: RequestInit) => { calls.push({ url, init }); return body; };
  const seen: StreamEvent[] = [];
  const res = await consumeVoiceStream({ baseUrl: "http://api", message: "안녕", fetchImpl, onEvent: (e) => seen.push(e), reconnectDelayMs: 1 });
  assert.equal(res.done, true);
  assert.equal(res.streamId, "st-1");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://api/api/agent/chat/stream");
  assert.equal(calls[0].init?.method, "POST");
  assert.equal(JSON.parse(String(calls[0].init?.body)).message, "안녕");
  assert.deepEqual(seen.map((e) => e.event), ["start", "text", "audio", "done"]);
});

test("consumeVoiceStream resumes after disconnection with after=N and dedupes replayed indices", async () => {
  const first = responseFromChunks([
    sse([{ event: "start", stream_id: "st-9", provider: "local", tts: true }, { event: "text", index: 0, text: "하나." }]),
  ]); // done 없이 닫힘
  const resumed = responseFromChunks([
    // 재연결 응답이 text:0을 다시 보내도 한 번만 전달한다
    sse([{ event: "text", index: 0, text: "하나." }, { event: "audio", index: 0, content_type: "audio/wav", provider: "local", audio_base64: "AA==" },
      { event: "done", reply: "하나.", tts: true }]),
  ]);
  const urls: string[] = [];
  const fetchImpl = async (url: string) => { urls.push(url); return urls.length === 1 ? first : resumed; };
  const seen: StreamEvent[] = [];
  const res = await consumeVoiceStream({ baseUrl: "http://api", message: "안녕", fetchImpl, onEvent: (e) => seen.push(e), reconnectDelayMs: 1 });
  assert.equal(res.done, true);
  assert.equal(res.reconnects, 1);
  assert.equal(urls[1].includes("/api/agent/chat/stream/st-9?after=2"), true);
  assert.deepEqual(seen.map((e) => e.event), ["start", "text", "audio", "done"]); // text:0 중복 없음
  assert.equal(res.events.filter((e) => e.event === "text").length, 1);
});

test("consumeVoiceStream surfaces HTTP errors and server error events", async () => {
  const fetch429 = async () => new Response(JSON.stringify({ error: "voice_budget_exceeded", detail: "한도 초과", retry_after_s: 30 }), { status: 429, headers: { "Content-Type": "application/json" } });
  await assert.rejects(
    () => consumeVoiceStream({ baseUrl: "http://api", message: "안녕", fetchImpl: fetch429, onEvent: () => {} }),
    (e: unknown) => e instanceof StreamError && e.status === 429 && e.code === "voice_budget_exceeded",
  );
  const errBody = responseFromChunks([sse([{ event: "start", stream_id: "st-2", provider: "stub", tts: false }, { event: "error", code: "request_budget_exceeded", detail: "한도", retryable: true, retry_after_s: 10 }])]);
  const seen: StreamEvent[] = [];
  const res = await consumeVoiceStream({ baseUrl: "http://api", message: "안녕", fetchImpl: async () => errBody, onEvent: (e) => seen.push(e), reconnectDelayMs: 1 });
  assert.equal(res.done, false);
  assert.equal(res.errorEvent?.code, "request_budget_exceeded");
  assert.equal(res.reconnects, 0); // 서버 오류 이벤트는 재연결하지 않는다
});

test("consumeVoiceStream stops silently on abort and does not reconnect", async () => {
  const ac = new AbortController();
  const fetchImpl = async () => {
    ac.abort();
    const err = new Error("aborted"); err.name = "AbortError"; throw err;
  };
  const res = await consumeVoiceStream({ baseUrl: "http://api", message: "안녕", signal: ac.signal, fetchImpl, onEvent: () => {}, reconnectDelayMs: 1 });
  assert.equal(res.aborted, true);
  assert.equal(res.reconnects, 0);
});

test("consumeVoiceStream emits an error when the connection closes without done and reconnect fails", async () => {
  let n = 0;
  const fetchImpl = async () => {
    n += 1;
    if (n === 1) return responseFromChunks([sse([{ event: "start", stream_id: "st-3", provider: "stub", tts: false }, { event: "text", index: 0, text: "하나." }])]);
    throw new Error("network down");
  };
  const seen: StreamEvent[] = [];
  const res = await consumeVoiceStream({ baseUrl: "http://api", message: "안녕", fetchImpl, onEvent: (e) => seen.push(e), reconnectDelayMs: 1, maxReconnects: 1 });
  assert.equal(res.done, false);
  assert.equal(res.reconnects, 1);
  assert.equal(seen[seen.length - 1].event, "error");
  assert.equal((seen[seen.length - 1] as { code: string }).code, "stream_reconnect_failed");
});

test("cancelVoiceStream posts cancel and tolerates failure", async () => {
  let called = "";
  const ok = await cancelVoiceStream("http://api", "st-1", async (url: string) => { called = url; return new Response("{}", { status: 200 }); });
  assert.equal(ok, true);
  assert.equal(called, "http://api/api/agent/chat/stream/st-1/cancel");
  assert.equal(await cancelVoiceStream("http://api", null), false);
  assert.equal(await cancelVoiceStream("http://api", "st-1", async () => { throw new Error("down"); }), false);
  assert.equal(streamSupported(), true);
});

test("재생이 시작된 때를 알리고, 막힌 소리는 재생한 것으로 세지 않는다", async () => {
  const log: string[] = [];
  const q = new AudioChunkQueue((src) => {
    const bad = src === "bad";
    return { promise: bad ? Promise.reject(new Error("blocked")) : new Promise<void>((r) => setTimeout(r, 5)), started: bad ? Promise.reject(new Error("blocked")) : Promise.resolve(), stop: () => {} };
  }, { onStart: (i) => log.push(`start${i}`), onFailed: (i) => log.push(`fail${i}`), onPlayed: (i) => log.push(`played${i}`) });
  q.enqueue(-1, "ok"); q.enqueue(0, "bad"); q.enqueue(1, "ok");
  await new Promise((r) => setTimeout(r, 60));
  assert.deepEqual(log, ["start-1", "played-1", "fail0", "start1", "played1"]);
  assert.deepEqual(q.playedIndices, [-1, 1]);
});
