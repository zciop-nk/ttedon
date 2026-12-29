// 계속 듣기(브라우저 음성 인식). 말이 끝날 때마다 버튼을 누르지 않아도 되고, 답을 읽는 중에도 듣는다.
// 위쪽은 브라우저 없이 시험하는 순수 함수, 아래 Listener가 실제 인식기를 돌린다.
// - 자기 목소리 거르기: 지금 읽는 문장과 겹치는 말은 떼돈 자신의 소리로 보고 버린다.
// - 말 끝 판단: 문장이 끝난 말투면 짧게, "그런데…"처럼 이어질 말투면 길게 기다린다.
import { recognitionCtor } from "./browser-voice.ts";

const bare = (s: string) => s.toLowerCase().replace(/[^0-9a-z가-힣]/g, "");
/** 멈추라는 말. 읽는 문장에 없는 말이면 한 마디만으로도 바로 멈춘다. */
const STOP = /^(그만|잠깐|잠깐만|멈춰|스톱|아니|아니야|됐어|조용|떼돈아)$/;

/** "그만", "잠깐만"처럼 멈추라는 말뿐이면 질문으로 보내지 않는다. */
export const isStopOnly = (text: string) => { const w = text.trim().split(/\s+/); return w.length <= 2 && w.every((x) => STOP.test(bare(x))); };

function pairs(s: string): string[] { const out: string[] = []; for (let i = 0; i < s.length - 1; i++) out.push(s.slice(i, i + 2)); return out; }
function isEcho(word: string, spoken: string): boolean {
  const w = bare(word);
  if (!w || spoken.includes(w)) return true;
  const p = pairs(w);
  return w.length >= 3 && p.filter((x) => spoken.includes(x)).length / p.length >= 0.6;
}

/** 들린 말에서 떼돈이 방금 읽은 말을 뺀다. barge=true면 사용자가 끼어든 것. */
export function separateEcho(heard: string, spokenLines: string[]): { barge: boolean; text: string } {
  const words = heard.trim().split(/\s+/).filter(Boolean);
  const spoken = bare(spokenLines.join(" "));
  if (!words.length) return { barge: false, text: "" };
  if (!spoken) return { barge: true, text: words.join(" ") };
  const own = words.map((w) => !isEcho(w, spoken));
  const mine = words.filter((_, i) => own[i]);
  const chars = bare(mine.join("")).length, all = bare(words.join("")).length;
  const barge = mine.some((w) => STOP.test(bare(w))) || (chars >= 4 && chars / all >= 0.5) || (mine.length >= 3 && chars >= 6);
  if (!barge) return { barge: false, text: "" };
  // 앞쪽에 붙은 메아리(두 낱말 이상 이어진 것)만 떼어 낸다. 하나뿐이면 사용자가 같은 낱말을 쓴 것일 수 있다
  const first = own.indexOf(true);
  return { barge: true, text: words.slice(first >= 2 ? first : 0).join(" ") };
}

/** 말이 멈춘 뒤 얼마나 더 기다릴지(ms). */
export function endDelay(text: string, final: boolean): number {
  const t = text.trim().replace(/[.?!]+$/, "");
  if (/(?:은데|는데|인데|하고|이고|그리고|그런데|근데|그래서|아니면|라서|해서|니까|면|음|어|그|저기|에서|한테|에게)$/.test(t)) return final ? 1300 : 1900;
  if (/(?:요|까|줘|지|야|니|다|어때|뭐야|있어|없어|했어|됐어|할래)$/.test(t)) return final ? 350 : 850;
  return final ? 650 : 1200;
}

/** 인식 결과 이어 붙이기. 안드로이드는 앞 결과를 통째로 다시 주기도 해서 겹치면 바꿔 끼운다. */
export function joinResults(parts: string[]): string {
  let out = "";
  for (const raw of parts) {
    const p = raw.trim();
    if (!p) continue;
    if (bare(p).startsWith(bare(out))) out = p;
    else out = `${out} ${p}`;
  }
  return out.trim();
}

/** 말하는 중에도 들을지 기본값. iOS는 인식기를 켜면 소리 출력이 작아지거나 끊길 수 있어 기본은 끈다. */
export const isIOS = (ua: string, touch: number) => /iP(hone|ad|od)/.test(ua) || (/Macintosh/.test(ua) && touch > 1);
export const TALK_OVER_KEY = "td.voice.talkover";
export function talkOverDefault(): boolean {
  if (typeof window === "undefined") return true;
  try { const v = window.localStorage.getItem(TALK_OVER_KEY); if (v) return v === "on"; } catch { /* 저장소 차단 */ }
  return !isIOS(navigator.userAgent, navigator.maxTouchPoints);
}
export function saveTalkOver(on: boolean) { try { window.localStorage.setItem(TALK_OVER_KEY, on ? "on" : "off"); } catch { /* 이번 화면에서만 */ } }

type Handlers = { onText: (text: string) => void; onUtterance: (text: string) => void; onFatal: (code: string) => void };

export class Listener {
  private rec: InstanceType<NonNullable<ReturnType<typeof recognitionCtor>>> | null = null;
  private on = false;
  private text = "";
  private timer: ReturnType<typeof setTimeout> | null = null;
  private fails = 0;
  private handlers: Handlers;
  private track: MediaStreamTrack | null;
  constructor(handlers: Handlers, track: MediaStreamTrack | null = null) { this.handlers = handlers; this.track = track; }

  get active() { return this.on; }
  start() { if (this.on) return; this.on = true; this.open(); }
  stop() { this.on = false; this.clear(); const r = this.rec; this.rec = null; try { r?.abort(); } catch { /* 이미 멈춤 */ } }
  /** 지금까지 들은 말을 버리고 새로 듣는다. */
  reset() { this.clear(); try { this.rec?.abort(); } catch { /* onend에서 다시 연다 */ } }
  private clear() { this.text = ""; if (this.timer) clearTimeout(this.timer); this.timer = null; }

  private open() {
    const Ctor = recognitionCtor();
    if (!Ctor) { this.on = false; this.handlers.onFatal("unsupported"); return; }
    const r = new Ctor(); this.rec = r;
    r.lang = "ko-KR"; r.interimResults = true; r.maxAlternatives = 1;
    r.continuous = !/Android/.test(navigator.userAgent); // 안드로이드의 계속 듣기는 같은 말을 되풀이해 준다
    let dead = false;
    r.onresult = (e) => {
      if (this.rec !== r) return;
      const parts: string[] = [];
      for (let i = 0; i < e.results.length; i++) parts.push(e.results[i][0].transcript);
      const text = joinResults(parts);
      if (!text || text === this.text && !e.results[e.results.length - 1].isFinal) return;
      this.text = text; this.fails = 0;
      this.handlers.onText(text);
      if (this.rec !== r || !this.text) return; // onText가 reset·stop을 불렀다
      this.schedule(endDelay(text, e.results[e.results.length - 1].isFinal));
    };
    r.onerror = (e) => {
      if (this.rec !== r) return;
      if (e.error === "no-speech" || e.error === "aborted") return;
      this.fails += 1;
      if (["not-allowed", "service-not-allowed", "audio-capture", "language-not-supported"].includes(e.error) || this.fails > 3) dead = true;
      if (dead) { this.on = false; this.clear(); this.handlers.onFatal(e.error); }
    };
    r.onend = () => {
      if (this.rec !== r) return;
      this.rec = null;
      if (this.on && !dead) setTimeout(() => { if (this.on && !this.rec) this.open(); }, this.fails ? 400 * this.fails : 60);
    };
    try {
      // 새 크롬은 메아리를 지운 마이크를 직접 받는다. 모르는 브라우저는 인자를 무시한다
      if (this.track?.readyState === "live") (r as unknown as { start(t: MediaStreamTrack): void }).start(this.track);
      else r.start();
    } catch { try { r.start(); } catch { this.rec = null; this.on = false; this.handlers.onFatal("start"); } }
  }

  private schedule(ms: number) {
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => { const t = this.text; this.reset(); if (t) this.handlers.onUtterance(t); }, ms);
  }
}
