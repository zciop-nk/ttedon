// V3 음성 대화 도우미. 마이크 녹음 → POST /api/voice/transcribe → 사용자가 글자를 확인·수정 → /api/agent/chat(channel voice)
// → 답변을 POST /api/voice/briefing(script)로 읽어 주기.
// 키가 없으면 서버는 stub으로 답해요. stub 글자("안녕하세요")나 짧은 무음을 실제 인식·재생 성공으로 보여 주면 안 돼요.
import { ApiError } from "./api.ts";

export const MAX_RECORD_S = 60;

/** 이 브라우저의 MediaRecorder가 만들 수 있는 형식 중 서버가 받는 것(webm·m4a·ogg)을 고른다. */
const CANDIDATES: { mime: string; type: string; ext: string }[] = [
  { mime: "audio/webm;codecs=opus", type: "audio/webm", ext: "webm" },
  { mime: "audio/webm", type: "audio/webm", ext: "webm" },
  { mime: "audio/mp4", type: "audio/mp4", ext: "m4a" },
  { mime: "audio/ogg;codecs=opus", type: "audio/ogg", ext: "ogg" },
];
export type RecordingFormat = { mime: string; type: string; ext: string };
export function pickRecordingFormat(isTypeSupported: (mime: string) => boolean): RecordingFormat | null {
  return CANDIDATES.find((c) => { try { return isTypeSupported(c.mime); } catch { return false; } }) ?? null;
}
/** MediaRecorder가 실제로 쓴 형식(mimeType)으로 파일 이름·형식을 다시 맞춘다. 모르면 고른 형식 그대로. */
export function formatFromMime(actual: string | undefined, fallback: RecordingFormat): RecordingFormat {
  const base = (actual || "").split(";")[0].trim().toLowerCase();
  return CANDIDATES.find((c) => c.type === base) ?? fallback;
}

/** 녹음 시작 전 확인: 브라우저 지원·https. 문제가 없으면 null. */
export function recordingBlocker(env: { secure: boolean; hasMedia: boolean; hasRecorder: boolean }): string | null {
  if (!env.secure) return "마이크는 https 주소에서만 쓸 수 있어요. 글로 입력해 주세요.";
  if (!env.hasMedia || !env.hasRecorder) return "이 브라우저는 녹음을 지원하지 않아요. 글로 입력해 주세요.";
  return null;
}

/** getUserMedia·MediaRecorder 오류를 사람 말로. */
export function micErrorMessage(e: unknown): string {
  const name = e && typeof e === "object" && "name" in e ? String((e as { name: unknown }).name) : "";
  if (name === "NotAllowedError" || name === "SecurityError") return "마이크 권한이 꺼져 있어요. 주소창 옆 자물쇠에서 마이크를 허용한 뒤 다시 눌러 주세요.";
  if (name === "NotFoundError" || name === "OverconstrainedError") return "마이크를 찾지 못했어요. 마이크를 연결하고 다시 눌러 주세요.";
  if (name === "NotReadableError" || name === "AbortError") return "다른 앱이 마이크를 쓰고 있어요. 그 앱을 닫고 다시 눌러 주세요.";
  return "녹음을 시작하지 못했어요. 글로 입력해 주세요.";
}

/** 음성 인식 API 오류를 사람 말로. */
export function sttErrorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    const code = e.data.error;
    if (code === "empty_file") return "녹음된 소리가 없어요. 다시 말해 주세요.";
    if (code === "file_too_large" || e.status === 413) return "녹음이 너무 길어요. 짧게 나눠 말해 주세요.";
    if (code === "unsupported_file_type" || code === "audio_format_mismatch" || e.status === 415) return "이 브라우저의 녹음 형식은 아직 못 읽어요. 글로 입력해 주세요.";
    if (code === "stt_failed" || e.status === 502) return "음성을 글자로 바꾸지 못했어요. 다시 말하거나 글로 입력해 주세요.";
    // #74: 운영에서 키가 없으면 503 voice_not_configured, 호출량 초과는 429 voice_budget_exceeded
    if (code === "voice_not_configured" || e.status === 503) return "음성 기능이 아직 설정되지 않았어요. 글로 입력해 주세요.";
    if (code === "voice_budget_exceeded" || e.status === 429) return "음성은 한 시간에 정해진 횟수까지만 쓸 수 있어요. 잠시 뒤 다시 해 주세요.";
  }
  return "음성 인식 서버에 닿지 못했어요. 글로 입력해 주세요.";
}

/** 브라우저 음성 인식(SpeechRecognition) 오류 코드를 사람 말로. */
export function recognitionErrorMessage(code: string): string {
  if (code === "not-allowed" || code === "service-not-allowed") return "마이크 권한이 꺼져 있어요. 주소창 옆 자물쇠에서 마이크를 허용한 뒤 다시 눌러 주세요.";
  if (code === "audio-capture") return "마이크를 찾지 못했어요. 마이크를 연결하고 다시 눌러 주세요.";
  if (code === "network") return "이 브라우저의 음성 인식에 연결하지 못했어요. 다시 누르거나 글로 적어 주세요.";
  return "음성 인식이 멈췄어요. 다시 누르거나 글로 적어 주세요.";
}
export const NO_EARS = "이 브라우저는 말을 알아듣지 못해요. 크롬으로 열거나 글로 적어 주세요.";
export const BROWSER_EARS = "듣고 있어요. 음성이 브라우저 회사 서버를 거칠 수 있어요.";
export const SWITCH_EARS = "서버 음성 인식을 쓸 수 없어요. 한 번 더 누르면 이 브라우저의 음성 인식으로 들을게요.";

export type Transcription = { transcript: string; provider: string; warning?: string | null };
/** 인식 결과 판정. 실제 서버(openai)가 글자를 준 경우만 real. stub·대체·빈 결과는 입력칸에 넣지 않는다. */
export type TranscriptOutcome =
  | { kind: "real"; text: string }
  | { kind: "no_key" }      // 키 미설정: 서버가 처음부터 stub
  | { kind: "fallback" }    // 키는 있으나 실제 호출 실패 → stub으로 대체됨
  | { kind: "empty" };      // 실제로 불렀지만 들린 말이 없음
export function transcriptOutcome(t: Transcription): TranscriptOutcome {
  if (t.provider === "stub") return t.warning ? { kind: "fallback" } : { kind: "no_key" };
  if (t.warning) return { kind: "fallback" };
  const text = (t.transcript || "").trim();
  return text ? { kind: "real", text: text.slice(0, 2000) } : { kind: "empty" };
}
export const TRANSCRIPT_NOTE: { [k in Exclude<TranscriptOutcome["kind"], "real">]: string } = {
  no_key: "지금 서버에서는 말을 알아들을 수 없어요. 하고 싶은 말을 글로 적어 주세요.",
  fallback: "음성 인식 서버가 응답하지 않아 알아듣지 못했어요. 다시 말하거나 글로 입력해 주세요.",
  empty: "말소리를 듣지 못했어요. 조금 더 가까이에서 다시 말해 주세요.",
};

/** 음성 합성 결과 판정. 실제 서버가 만든 소리일 때만 재생한다. stub 무음은 틀지 않는다. */
export type SpeechOutcome = { kind: "real" } | { kind: "no_key" } | { kind: "fallback" };
export function speechOutcome(b: { provider: string; warning?: string | null; audio_base64?: string | null }): SpeechOutcome {
  if (b.provider === "stub") return b.warning ? { kind: "fallback" } : { kind: "no_key" };
  if (b.warning || !b.audio_base64) return { kind: "fallback" };
  return { kind: "real" };
}
export const SPEECH_NOTE = {
  no_key: "지금 서버에서는 소리로 읽을 수 없어요. 글로 읽어 주세요.",
  fallback: "음성을 만들지 못했어요. 글로 읽어 주세요.",
} as const;

export function clock(s: number): string {
  const n = Math.max(0, Math.floor(s));
  return `${Math.floor(n / 60)}:${String(n % 60).padStart(2, "0")}`;
}

/** Float32 PCM(-1..1) → mono 16bit WAV Blob. 서버 부분 인식(로컬 faster-whisper) 업로드용. */
export function encodeWavPcm16(samples: Float32Array, sampleRate: number): Blob {
  const sr = Math.max(8000, Math.round(sampleRate || 16000));
  const n = samples.length;
  const buf = new ArrayBuffer(44 + n * 2);
  const dv = new DataView(buf);
  const str = (off: number, text: string) => { for (let i = 0; i < text.length; i++) dv.setUint8(off + i, text.charCodeAt(i)); };
  str(0, "RIFF"); dv.setUint32(4, 36 + n * 2, true); str(8, "WAVE");
  str(12, "fmt "); dv.setUint32(16, 16, true); dv.setUint16(20, 1, true); dv.setUint16(22, 1, true);
  dv.setUint32(24, sr, true); dv.setUint32(28, sr * 2, true); dv.setUint16(32, 2, true); dv.setUint16(34, 16, true);
  str(36, "data"); dv.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) {
    const v = Math.max(-1, Math.min(1, samples[i] || 0));
    dv.setInt16(44 + i * 2, v < 0 ? Math.round(v * 0x8000) : Math.round(v * 0x7fff), true);
  }
  return new Blob([buf], { type: "audio/wav" });
}
