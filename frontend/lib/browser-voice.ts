// 무료 브라우저 음성 (음성 3·4·5단계 대체 경로). 학교 OpenAI 키에서 음성 모델이 404라 서버 STT·TTS가 없을 때 씀.
// - TTS: speechSynthesis — 운영체제·브라우저에 설치된 한국어 목소리만 고를 수 있어요(없는 목소리를 강제하지 않음)
// - STT: SpeechRecognition(webkitSpeechRecognition) — 크롬 등은 음성을 브라우저 제조사 서버로 보내 인식해요.
//   완전한 오프라인이 아니에요. 지원하지 않는 브라우저(파이어폭스 등)는 글 입력으로 돌아가요.

export type VoiceEngine = "server" | "browser" | "text";
export type EnginePref = "auto" | "server" | "browser";

export type VoiceEnv = { hasSynthesis: boolean; hasRecognition: boolean; serverSpeech: boolean; serverStt: boolean };

/** 말하기(TTS)·듣기(STT) 각각 어떤 엔진을 쓸지. 서버가 실제로 못 하면 고르지 않는다. */
export function pickEngines(env: VoiceEnv, pref: EnginePref = "auto"): { speak: VoiceEngine; listen: VoiceEngine } {
  const speak: VoiceEngine = pref === "browser" ? (env.hasSynthesis ? "browser" : env.serverSpeech ? "server" : "text")
    : env.serverSpeech ? "server" : env.hasSynthesis ? "browser" : "text";
  const listen: VoiceEngine = pref === "browser" ? (env.hasRecognition ? "browser" : env.serverStt ? "server" : "text")
    : env.serverStt ? "server" : env.hasRecognition ? "browser" : "text";
  return { speak, listen };
}

export type VoiceLike = { name: string; lang: string; localService?: boolean; default?: boolean };
/** 한국어 목소리만, 기기 안 목소리 먼저. */
export function koreanVoices(voices: readonly VoiceLike[]): VoiceLike[] {
  return voices.filter((v) => /^ko(-|_|$)/i.test(v.lang)).sort((a, b) => Number(!!b.localService) - Number(!!a.localService) || a.name.localeCompare(b.name));
}
/** 저장한 목소리가 이 기기에 없으면 첫 한국어 목소리, 그것도 없으면 null(브라우저 기본). */
export function resolveVoice(voices: readonly VoiceLike[], saved: string | null): VoiceLike | null {
  const ko = koreanVoices(voices);
  return ko.find((v) => v.name === saved) ?? ko[0] ?? null;
}

// 서버 말하기 방식 → 브라우저 속도·높이 (과장 없이 작은 폭)
export const STYLE_PROSODY: Record<string, { rate: number; pitch: number }> = {
  calm: { rate: 0.95, pitch: 1 }, bright: { rate: 1.05, pitch: 1.08 }, careful: { rate: 0.88, pitch: 0.97 }, relief: { rate: 0.95, pitch: 1.03 },
};
export const prosody = (style?: string) => STYLE_PROSODY[style ?? "calm"] ?? STYLE_PROSODY.calm;

/** 숫자·금액을 읽기 좋게 (1920000원 → 192만 원). 기록은 바꾸지 않고 소리로만. */
export function speakable(text: string): string {
  return text.replace(/(\d{1,3}(?:,\d{3})+|\d{5,})\s*원/g, (_, n: string) => {
    const v = Number(n.replace(/,/g, ""));
    if (!Number.isFinite(v)) return `${n}원`;
    const man = Math.floor(v / 10000), rest = v % 10000;
    return man ? `${man.toLocaleString("ko-KR")}만${rest ? ` ${rest.toLocaleString("ko-KR")}` : ""} 원` : `${v.toLocaleString("ko-KR")}원`;
  });
}

export const VOICE_KEY = "td.voice.browser";
export function savedBrowserVoice(): { name: string | null; pref: EnginePref } {
  try { const raw = JSON.parse(window.localStorage.getItem(VOICE_KEY) ?? "{}"); return { name: raw.name ?? null, pref: raw.pref ?? "auto" }; }
  catch { return { name: null, pref: "auto" }; }
}
export function saveBrowserVoice(v: { name: string | null; pref: EnginePref }) {
  try { window.localStorage.setItem(VOICE_KEY, JSON.stringify(v)); } catch { /* 저장 못 해도 이번 화면에서는 적용 */ }
}

// ── 브라우저 실행부 (테스트 밖) ─────────────────────────────────────
type SR = { lang: string; interimResults: boolean; continuous: boolean; maxAlternatives: number; start(): void; stop(): void; abort(): void;
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null; onend: (() => void) | null };
export function recognitionCtor(): (new () => SR) | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: new () => SR; webkitSpeechRecognition?: new () => SR };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}
export function browserEnv(serverSpeech = false, serverStt = false): VoiceEnv {
  return { hasSynthesis: typeof window !== "undefined" && "speechSynthesis" in window, hasRecognition: !!recognitionCtor(), serverSpeech, serverStt };
}

/** 한 번 듣기. 최종 결과 문자열, 말이 없으면 "", 거절·오류는 예외(코드).
 *  signal은 버리고 끝내기(취소), done은 지금까지 들은 말로 끝내기('다 말했어요'). */
export function listenOnce(opts: { onInterim?: (t: string) => void; signal?: AbortSignal; done?: AbortSignal } = {}): Promise<string> {
  const Ctor = recognitionCtor();
  if (!Ctor) return Promise.reject(new Error("unsupported"));
  return new Promise((resolve, reject) => {
    const r = new Ctor();
    r.lang = "ko-KR"; r.interimResults = true; r.continuous = false; r.maxAlternatives = 1;
    let final = "", partial = "";
    r.onresult = (e) => {
      let interim = "";
      final = ""; // results에는 처음부터 지금까지가 모두 들어 있어요. 이어 붙이면 같은 말이 두 번 들어가요
      for (let i = 0; i < e.results.length; i++) { const res = e.results[i]; if (res.isFinal) final += res[0].transcript; else interim += res[0].transcript; }
      partial = interim;
      if (final || interim) opts.onInterim?.(final + interim);
    };
    r.onerror = (e) => { if (e.error === "no-speech" || e.error === "aborted") resolve(""); else reject(new Error(e.error)); };
    r.onend = () => resolve(opts.signal?.aborted ? "" : (final + partial).trim());
    opts.signal?.addEventListener("abort", () => r.abort(), { once: true });
    // 멈추라고 했는데 브라우저가 끝을 알려 주지 않으면 들은 데까지로 마쳐요
    opts.done?.addEventListener("abort", () => { r.stop(); setTimeout(() => resolve((final + partial).trim()), 3000); }, { once: true });
    r.start();
  });
}

/** 브라우저로 말하기. 끝나면 resolve, 중단(cancel)도 resolve. */
export function speakBrowser(text: string, opts: { voiceName?: string | null; style?: string } = {}): Promise<void> {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return Promise.reject(new Error("unsupported"));
  const synth = window.speechSynthesis;
  synth.cancel(); // 한 번에 하나만
  return new Promise((resolve, reject) => {
    const u = new SpeechSynthesisUtterance(speakable(text));
    u.lang = "ko-KR";
    const v = resolveVoice(synth.getVoices(), opts.voiceName ?? null);
    if (v) u.voice = synth.getVoices().find((x) => x.name === v.name) ?? null;
    const p = prosody(opts.style); u.rate = p.rate; u.pitch = p.pitch;
    u.onend = () => resolve();
    u.onerror = (e) => (e.error === "interrupted" || e.error === "canceled" ? resolve() : reject(new Error(e.error)));
    synth.speak(u);
  });
}
export function stopBrowserSpeech() { if (typeof window !== "undefined" && "speechSynthesis" in window) window.speechSynthesis.cancel(); }
