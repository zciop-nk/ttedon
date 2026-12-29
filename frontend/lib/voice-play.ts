// 말하기 한 곳: 서버 TTS가 실제 소리를 주면 그걸, 아니면(키 없음·음성 모델 404·502·503) 브라우저 한국어 목소리로.
// 둘 다 안 되면 글로만 보여 주고 '소리 없음'을 알려요. 소리는 한 번에 하나만.
import { ApiError, wave } from "./api";
import { audioSrc } from "./agent";
import { savedBrowserVoice, speakBrowser, stopBrowserSpeech } from "./browser-voice";
import { speechOutcome } from "./voice";
import { clipReady, playAll, playClip, preloadClips, setDeviceTalking, unlockAudio } from "./voice-output";
import { clipUrls, knownLines } from "./voice-lines";
import type { PlaybackHandle } from "./voice-stream";

export type PlayResult = { engine: "server" | "browser" | "none"; note?: string };
let voice: Promise<string | null> | null = null;
/** 고른 떼돈 목소리. 한 번만 묻고, 설정에서 바꾸면 rememberVoice로 바로 맞춘다. */
export function characterVoice(): Promise<string | null> {
  voice ??= wave.voicePrefs().then((p) => p.voice, () => { voice = null; return null; });
  return voice;
}
export const rememberVoice = (id: string) => { voice = Promise.resolve(id); };

let current: PlaybackHandle | null = null;
let seq = 0; // 연타·다른 재생이 끼어들 때 이전 요청이 뒤늦게 소리를 내지 않게 하는 세대 번호
function halt() { current?.stop(); current = null; setDeviceTalking(false); stopBrowserSpeech(); }

export function stopSpeech() { seq += 1; halt(); }

export async function playSpeech(script: string, style?: string, onStart?: (engine: "server" | "browser") => void): Promise<PlayResult> {
  const my = ++seq; halt(); unlockAudio(); // 버튼에서 바로 불렸다면 여기서 iOS 소리가 열린다
  const stale = () => my !== seq;
  const pref = savedBrowserVoice();
  if (pref.pref !== "browser") {
    try { // 정해 둔 말이면 미리 만든 소리로. 서버를 부르지 않는다
      const srcs = knownLines(script) && clipUrls(await characterVoice(), script);
      if (stale()) return { engine: "none" };
      if (srcs) await preloadClips(srcs); // 다 받아야 튼다. 중간에 빠져 처음부터 다시 말하는 일이 없게
      if (stale()) return { engine: "none" };
      if (srcs?.every(clipReady)) {
        const a = playAll(srcs); current = a;
        void a.started.then(() => { if (!stale()) onStart?.("server"); }, () => {});
        await a.promise;
        if (current === a) current = null;
        return { engine: stale() ? "none" : "server" };
      }
    } catch (e) {
      if (stale()) return { engine: "none" };
      if (e instanceof DOMException) return { engine: "none", note: "브라우저가 재생을 막았어요. 다시 눌러 주세요." };
    }
    try {
      const b = await wave.speakAs(script, style);
      if (stale()) return { engine: "none" };
      const src = speechOutcome(b).kind === "real" ? audioSrc(b.audio_content_type, b.audio_base64) : null;
      if (src) {
        const a = playClip(src); current = a;
        void a.started.then(() => { if (!stale()) onStart?.("server"); }, () => {});
        await a.promise;
        if (current === a) current = null;
        if (stale()) return { engine: "none" };
        return { engine: "server" };
      }
    } catch (e) {
      if (stale()) return { engine: "none" };
      if (e instanceof ApiError && e.status === 429) return { engine: "none", note: "오늘 음성 사용 한도에 도달했어요. 글로 읽어 주세요." };
      if (e instanceof DOMException) return { engine: "none", note: "브라우저가 재생을 막았어요. 다시 눌러 주세요." };
      // 그 밖의 서버 음성 실패(503 키 없음·502 모델 없음)는 브라우저로 넘어가요
    }
  }
  if (stale()) return { engine: "none" };
  try {
    onStart?.("browser"); setDeviceTalking(true);
    await speakBrowser(script, { voiceName: pref.name, style }).finally(() => { if (!stale()) setDeviceTalking(false); });
    return stale() ? { engine: "none" } : { engine: "browser" };
  } catch {
    return { engine: "none", note: "이 기기에서 소리를 낼 수 없어요. 글로 읽어 주세요." };
  }
}
