// 소리 내보내기 한 곳. AudioContext 하나를 앱 전체가 같이 쓴다.
// - iOS Safari는 사용자가 누른 순간에만 소리를 열어 준다 → 버튼 처리 함수 맨 앞에서 unlockAudio()를 부른다.
//   한 번 열린 뒤에는 서버 답을 기다렸다가 틀어도 막히지 않는다(new Audio()는 매번 막힐 수 있다).
// - 재생되는 소리의 크기를 그대로 읽어 입 모양에 쓴다(outputLevel).
import type { PlaybackHandle } from "./voice-stream.ts";

let ctx: AudioContext | null = null;
let gain: GainNode | null = null;
let meter: AnalyserNode | null = null;
let samples: Float32Array<ArrayBuffer> | null = null;
let deviceTalking = false;

type SessionType = "auto" | "playback" | "play-and-record";
/** iOS 16.4+: 재생만 할 때와 마이크를 같이 쓸 때를 알려 준다. 없는 브라우저는 그냥 지나간다. */
export function setAudioSession(type: SessionType) {
  if (typeof navigator === "undefined") return;
  const s = (navigator as unknown as { audioSession?: { type: string } }).audioSession;
  if (s) { try { s.type = type; } catch { /* 지원하지 않는 값 */ } }
}

/** 버튼을 누른 순간 바로(await 전에) 부른다. */
export function unlockAudio(): void {
  if (typeof window === "undefined") return;
  if (!ctx || ctx.state === "closed") {
    const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) return;
    ctx = new Ctx();
    gain = ctx.createGain(); meter = ctx.createAnalyser(); meter.fftSize = 1024;
    samples = new Float32Array(new ArrayBuffer(meter.fftSize * 4));
    gain.connect(meter); meter.connect(ctx.destination);
  }
  if (ctx.state !== "running") void ctx.resume().catch(() => {});
  // iOS는 눌린 순간에 실제로 무언가를 틀어야 열린다. 한 칸짜리 빈 소리.
  const s = ctx.createBufferSource(); s.buffer = ctx.createBuffer(1, 1, 22050); s.connect(ctx.destination); s.start(0);
}

/** 화면으로 돌아왔을 때 멈춘 소리 장치를 다시 켠다. 켜졌으면 true. */
export async function resumeAudio(waitMs = 800): Promise<boolean> {
  const c = ctx;
  if (!c) return false;
  if (c.state !== "running") await Promise.race([c.resume().catch(() => {}), new Promise((r) => setTimeout(r, waitMs))]);
  return (c.state as string) === "running";
}

/** 지금 나가는 소리 크기(RMS). 기기 목소리(speechSynthesis)는 소리에 접근할 수 없어 말하는 동안만 어림값을 준다. */
export function outputLevel(): number {
  if (deviceTalking) { const t = performance.now() / 1000; return 0.05 + 0.05 * Math.sin(t * 17) * Math.sin(t * 5.3); }
  if (!meter || !samples || ctx?.state !== "running") return 0;
  meter.getFloatTimeDomainData(samples);
  let sum = 0;
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
  return Math.sqrt(sum / samples.length);
}
export const setDeviceTalking = (on: boolean) => { deviceTalking = on; };

/** 끼어드는 것 같을 때 먼저 소리를 줄인다. 아니었으면 되돌린다. */
export function duck(on: boolean) {
  if (ctx && gain) gain.gain.setTargetAtTime(on ? 0.15 : 1, ctx.currentTime, 0.02);
}

function toBytes(dataUrl: string): ArrayBuffer {
  const raw = atob(dataUrl.slice(dataUrl.indexOf(",") + 1));
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out.buffer;
}

const files = new Map<string, ArrayBuffer>();
async function bytesOf(src: string): Promise<ArrayBuffer> {
  if (src.startsWith("data:")) return toBytes(src);
  let hit = files.get(src);
  if (!hit) {
    const r = await fetch(src);
    if (!r.ok) throw new Error(`clip_${r.status}`);
    hit = await r.arrayBuffer(); files.set(src, hit);
  }
  return hit.slice(0); // decodeAudioData가 원본을 비워 버린다
}
/** 미리 받아 둔 파일인지. 대화 중에는 받아 둔 것만 써서 기다리거나 빠지는 말이 없게 한다. */
export const clipReady = (src: string) => files.has(src);
/** 대화를 시작할 때 조용히 받아 둔다. 실패한 것은 서버 소리를 쓰면 되므로 넘어간다. */
export async function preloadClips(srcs: string[]): Promise<void> {
  const left = srcs.filter((s) => !files.has(s));
  await Promise.all(Array.from({ length: 4 }, async () => { while (left.length) await bytesOf(left.shift()!).catch(() => {}); }));
}

/** 여러 소리를 숨 쉴 틈만 두고 이어 튼다. */
export function playAll(srcs: string[], gapMs = 180): PlaybackHandle & { started: Promise<void> } {
  let now: ReturnType<typeof playClip> | null = playClip(srcs[0]), halted = false;
  const { started } = now;
  const promise = (async () => {
    for (let i = 0; i < srcs.length && !halted; i++) {
      if (i) { await new Promise((r) => setTimeout(r, gapMs)); if (halted) return; now = playClip(srcs[i]); }
      await now!.promise;
    }
  })();
  return { promise, started, stop: () => { halted = true; now?.stop(); now = null; } };
}

/** 소리 하나(data: 주소나 앱에 든 파일)를 튼다. started는 실제로 소리가 나기 시작한 때, promise는 끝났거나 멈춘 때. */
export function playClip(src: string): PlaybackHandle & { started: Promise<void> } {
  let stop = () => {};
  let begin: () => void = () => {}, blocked: (e: unknown) => void = () => {};
  const started = new Promise<void>((ok, no) => { begin = ok; blocked = no; });
  started.catch(() => {}); // 기다리지 않는 쪽에서 경고가 뜨지 않게
  let halted = false;
  const promise = (async () => {
    try {
      if (!ctx) unlockAudio();
      const c = ctx, out = gain;
      if (!c || !out) throw new Error("no_audio_context");
      const [clip, running] = await Promise.all([bytesOf(src).then((b) => c.decodeAudioData(b)), resumeAudio()]);
      if (halted) return;
      if (!running) throw new DOMException("audio locked", "NotAllowedError");
      await new Promise<void>((resolve) => {
        const node = c.createBufferSource(), fade = c.createGain();
        node.buffer = clip; node.connect(fade); fade.connect(out);
        node.onended = () => { fade.disconnect(); resolve(); };
        // 뚝 끊기는 잡음이 안 나게 12ms만 줄이고 멈춘다
        stop = () => { halted = true; try { fade.gain.setTargetAtTime(0, c.currentTime, 0.004); node.stop(c.currentTime + 0.012); } catch { /* 이미 끝남 */ } resolve(); };
        out.gain.cancelScheduledValues(c.currentTime); out.gain.setValueAtTime(1, c.currentTime);
        node.start(); begin();
      });
    } catch (e) { blocked(e); throw e; }
  })();
  return { promise, started, stop: () => { halted = true; stop(); } };
}
