// 음성 스트리밍 클라이언트 (F04 · V5-08) — 문장 델타(text) + 문장별 TTS 청크(audio) 재생 큐.
// - EventSource는 POST 본문·헤더를 못 보내서 fetch 스트림으로 SSE를 읽는다.
// - AudioChunkQueue: 청크를 index 순서대로 하나씩 재생. 중단(Barge-in)하면 지금 소리를 멈추고
//   대기·도착 중인 청크를 모두 버린다. 같은 index는 두 번 재생하지 않는다.
// - 연결이 끊기면 GET /api/agent/chat/stream/{stream_id}?after=N 으로 이어받는다.
// - ReadableStream을 못 쓰는 환경이면 호출자가 기존 /api/agent/chat(비스트리밍)으로 내려간다.

export type StreamStartEvent = { event: "start"; stream_id: string; provider: string; tts: boolean; max_chunks?: number; channel?: string };
export type StreamTextEvent = { event: "text"; index: number; text: string; final?: boolean; emotion?: string; spoken?: string };
export type StreamAudioEvent = { event: "audio"; index: number; content_type: string; provider: string; audio_base64: string; duration_s?: number; emotion?: string; filler?: boolean; spoken?: string };
export type StreamDoneEvent = { event: "done"; stream_id?: string; reply: string; intent?: string; channel?: string; provider?: string;
  tool_calls?: unknown[]; data?: Record<string, unknown>; goals?: unknown[]; briefing?: unknown;
  pending_confirmation?: { confirmation_id?: string; [k: string]: unknown } | null; blocked?: { reason?: string; detail?: string } | null;
  budget?: unknown; privacy?: string; privacy_applied?: boolean; chunks?: number; audio_chunks?: number; tts_failed?: boolean; tts?: boolean;
  truncated?: boolean; cancelled?: boolean; generated_at?: string };
export type StreamErrorEvent = { event: "error"; code: string; detail?: string; status?: number; retryable?: boolean; retry_after_s?: number; budget?: unknown };
export type StreamEvent = StreamStartEvent | StreamTextEvent | StreamAudioEvent | StreamDoneEvent | StreamErrorEvent;

export class StreamError extends Error {
  status: number;
  code: string;
  data: Record<string, unknown>;
  constructor(status: number, data: Record<string, unknown> = {}) {
    super(typeof data.detail === "string" ? data.detail : `stream ${status}`);
    this.status = status;
    this.code = typeof data.error === "string" ? data.error : "";
    this.data = data;
  }
}

/** SSE 버퍼를 이벤트로 자른다. 줄 경계가 잘려 와도 rest에 남겨 다음 조각과 이어 붙인다. */
export function parseSseBuffer(buffer: string): { events: StreamEvent[]; rest: string } {
  const events: StreamEvent[] = [];
  const parts = buffer.split("\n\n");
  const rest = parts.pop() ?? "";
  for (const block of parts) {
    const dataLines: string[] = [];
    for (const raw of block.split("\n")) {
      const line = raw.replace(/\r$/, "");
      if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
    }
    if (!dataLines.length) continue;
    try {
      const ev = JSON.parse(dataLines.join("\n")) as StreamEvent;
      if (ev && typeof ev.event === "string") events.push(ev);
    } catch { /* 깨진 이벤트 한 줄은 건너뛴다 */ }
  }
  return { events, rest };
}

/** started는 실제로 소리가 나기 시작한 때(알 수 있을 때만). */
export type PlaybackHandle = { promise: Promise<void>; stop: () => void; started?: Promise<void> };
type QueueHooks = { onStart?: (index: number) => void; onPlayed?: (index: number) => void; onFailed?: (index: number, error: unknown) => void; onIdle?: () => void };
export type PlaybackFn = (src: string) => PlaybackHandle;

/** 문장별 오디오 청크 재생 큐. 순서 유지 · 중복 재생 방지 · 중단 시 남은 청크 폐기. */
export class AudioChunkQueue {
  private pending: { index: number; src: string }[] = [];
  private current: { index: number; handle: PlaybackHandle } | null = null;
  private running = false;
  private generation = 0;
  private seen = new Set<number>();
  private playedSet = new Set<number>();
  private discardedSet = new Set<number>();
  played: number[] = [];
  discarded: number[] = [];
  private play: PlaybackFn;
  private hooks: QueueHooks;
  constructor(play: PlaybackFn, hooks: QueueHooks = {}) {
    this.play = play; this.hooks = hooks;
  }

  enqueue(index: number, src: string): boolean {
    if (this.seen.has(index) || typeof src !== "string" || !src) return false;
    this.seen.add(index);
    this.pending.push({ index, src });
    void this.pump();
    return true;
  }

  /** 지금 재생을 멈추고, 대기 중인 청크는 모두 버린다. 이미 재생한 index는 유지한다. */
  interrupt(): void {
    this.generation += 1;
    if (this.current) {
      const cur = this.current; this.current = null;
      this.discardedSet.add(cur.index); this.discarded.push(cur.index);
      try { cur.handle.stop(); } catch { /* 이미 멈춤 */ }
    }
    for (const item of this.pending.splice(0)) { this.discardedSet.add(item.index); this.discarded.push(item.index); }
  }

  private async pump(): Promise<void> {
    if (this.running) return;
    this.running = true;
    const gen = this.generation;
    try {
      while (this.pending.length) {
        if (gen !== this.generation) break;
        const item = this.pending.shift()!;
        const handle = this.play(item.src);
        this.current = { index: item.index, handle };
        const live = () => this.current?.handle === handle;
        if (handle.started) handle.started.then(() => { if (live()) this.hooks.onStart?.(item.index); }, () => {});
        else this.hooks.onStart?.(item.index);
        let failed = false;
        try { await handle.promise; } catch (e) { failed = true; if (live()) this.hooks.onFailed?.(item.index, e); } // 재생 실패한 청크는 건너뛴다
        if (this.current && this.current.handle === handle) this.current = null;
        if (gen !== this.generation || this.discardedSet.has(item.index) || failed) continue;
        this.played.push(item.index); this.playedSet.add(item.index);
        this.hooks.onPlayed?.(item.index);
      }
    } finally {
      this.running = false;
      if (this.pending.length && gen === this.generation) void this.pump();
      else if (this.generation === gen) this.hooks.onIdle?.();
    }
  }

  get queued(): number { return this.pending.length; }
  get playing(): boolean { return this.current !== null; }
  get idle(): boolean { return !this.running && !this.playing && this.pending.length === 0; }
  get playedIndices(): number[] { return [...this.played]; }
  get discardedIndices(): number[] { return [...this.discarded]; }
  dispose(): void { this.interrupt(); }
}

export function streamSupported(): boolean {
  return typeof ReadableStream !== "undefined" && typeof TextDecoder !== "undefined";
}

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;
export type StreamResult = { streamId: string | null; done: boolean; aborted: boolean; reconnects: number; errorEvent: StreamErrorEvent | null; events: StreamEvent[] };

export type ConsumeOptions = {
  baseUrl: string;
  message: string;
  channel?: "voice" | "text";
  signal?: AbortSignal;
  fetchImpl?: FetchLike;
  maxReconnects?: number;
  reconnectDelayMs?: number;
  onEvent: (ev: StreamEvent) => void;
  onReconnect?: (attempt: number) => void;
};

async function readEvents(res: Response, emit: (ev: StreamEvent) => boolean): Promise<void> {
  if (!res.body) throw new StreamError(502, { error: "empty_stream" });
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const { events, rest } = parseSseBuffer(buffer);
    buffer = rest;
    for (const ev of events) { if (!emit(ev)) { try { await reader.cancel(); } catch { /* ignore */ } return; } }
  }
  buffer += decoder.decode();
  if (buffer.trim()) {
    const { events } = parseSseBuffer(buffer + "\n\n");
    for (const ev of events) emit(ev);
  }
}

/** 스트림 1건을 소비한다. 끊기면 after=N으로 이어받고, 이미 받은 text/audio index는 중복 전달하지 않는다. */
export async function consumeVoiceStream(opts: ConsumeOptions): Promise<StreamResult> {
  const fetchImpl = opts.fetchImpl ?? ((input: string, init?: RequestInit) => fetch(input, init));
  const base = opts.baseUrl.replace(/\/$/, "");
  const maxReconnects = opts.maxReconnects ?? 2;
  const delay = opts.reconnectDelayMs ?? 250;
  const events: StreamEvent[] = [];
  const seenKeys = new Set<string>();
  let streamId: string | null = null;
  let received = 0;
  let done = false;
  let aborted = false;
  let reconnects = 0;
  let errorEvent: StreamErrorEvent | null = null;

  const emit = (ev: StreamEvent): boolean => {
    if (ev.event === "start" && ev.stream_id) streamId = ev.stream_id;
    if (ev.event === "text" || ev.event === "audio") {
      const key = `${ev.event}:${ev.index}`;
      if (seenKeys.has(key)) return true; // 재연결 뒤 중복 이벤트는 버린다
      seenKeys.add(key);
    }
    received += 1;
    events.push(ev);
    opts.onEvent(ev);
    if (ev.event === "done") { done = true; return false; }
    if (ev.event === "error") { errorEvent = ev; return false; }
    return true;
  };

  const request = async (url: string, init: RequestInit) => {
    let res: Response;
    try { res = await fetchImpl(url, init); }
    catch (e) {
      if (opts.signal?.aborted || (e instanceof Error && e.name === "AbortError")) { aborted = true; return null; }
      throw e;
    }
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new StreamError(res.status, data as Record<string, unknown>);
    }
    await readEvents(res, emit);
    return res;
  };

  await request(`${base}/api/agent/chat/stream`, {
    method: "POST",
    credentials: "include",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message: opts.message, channel: opts.channel ?? "voice" }),
    signal: opts.signal,
  });
  if (aborted) return { streamId, done, aborted, reconnects, errorEvent, events };

  while (!done && !errorEvent && streamId && reconnects < maxReconnects) {
    reconnects += 1;
    opts.onReconnect?.(reconnects);
    await new Promise((r) => setTimeout(r, delay * reconnects));
    if (opts.signal?.aborted) { aborted = true; break; }
    try {
      await request(`${base}/api/agent/chat/stream/${encodeURIComponent(streamId)}?after=${received}`, {
        method: "GET", credentials: "include", cache: "no-store", signal: opts.signal,
      });
    } catch (e) {
      if (e instanceof StreamError && e.status === 404) {
        emit({ event: "error", code: "stream_not_found", detail: "끊긴 응답을 이어받지 못했어요", status: 404 });
        break;
      }
      if (opts.signal?.aborted || (e instanceof Error && e.name === "AbortError")) { aborted = true; break; }
      if (reconnects >= maxReconnects) {
        emit({ event: "error", code: "stream_reconnect_failed", detail: "연결이 끊겨 응답을 끝까지 받지 못했어요", retryable: true });
      }
    }
    if (aborted) break;
  }
  if (!done && !errorEvent && !aborted) {
    emit({ event: "error", code: "stream_incomplete", detail: "응답이 중간에 끊겼어요", retryable: true });
  }
  return { streamId, done, aborted, reconnects, errorEvent, events };
}

/** 서버에 중단을 알린다(남은 문장의 TTS 합성을 멈춰 호출을 아낀다). 실패해도 화면 정리는 계속한다. */
export async function cancelVoiceStream(baseUrl: string, streamId: string | null, fetchImpl?: FetchLike): Promise<boolean> {
  if (!streamId) return false;
  const f = fetchImpl ?? ((input: string, init?: RequestInit) => fetch(input, init));
  try {
    const res = await f(`${baseUrl.replace(/\/$/, "")}/api/agent/chat/stream/${encodeURIComponent(streamId)}/cancel`, {
      method: "POST", credentials: "include", cache: "no-store",
    });
    return res.ok;
  } catch { return false; }
}
