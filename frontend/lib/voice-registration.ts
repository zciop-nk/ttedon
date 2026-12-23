/**
 * 설정 화면의 내 목소리 등록(F11-05) 도우미 — 샘플 파일 점검과 상태 표시.
 * 실제 음성 복제·합성은 법무 확인 전이라 등록은 '법무 확인 대기'(external_pending)로만 남는다.
 */
import type { VoiceRegistration } from "./api.ts";

export const VOICE_SAMPLE_ACCEPT = "audio/wav,audio/mpeg,audio/mp4,audio/webm,audio/ogg,.wav,.mp3,.m4a,.webm,.ogg";
export const MAX_VOICE_SAMPLE_BYTES = 10 * 1024 * 1024;
export const VOICE_SAMPLE_EXT = /\.(wav|mp3|m4a|webm|ogg)$/i;

/** 보내기 전에 걸러 낼 문제. 없으면 빈 문자열. 마지막 판단은 서버가 한다. */
export function voiceSampleProblem(file: { name: string; size: number } | null): string {
  if (!file) return "내 목소리를 녹음한 오디오 파일을 골라 주세요.";
  if (!VOICE_SAMPLE_EXT.test(file.name)) return "wav·mp3·m4a·webm·ogg 오디오만 올릴 수 있어요.";
  if (file.size === 0) return "빈 파일이에요. 다른 녹음 파일을 골라 주세요.";
  if (file.size > MAX_VOICE_SAMPLE_BYTES) return "10MB 이하 녹음 파일만 올릴 수 있어요.";
  return "";
}

/** 등록 신청을 보낼 수 있는지와 막힌 이유. */
export function voiceSubmitProblem(file: { name: string; size: number } | null, consent: boolean): string {
  const fileProblem = voiceSampleProblem(file);
  if (fileProblem) return fileProblem;
  if (!consent) return "내가 직접 녹음한 목소리라는 동의에 체크해 주세요.";
  return "";
}

export function voiceRegistrationStatusLabel(status: string): string {
  if (status === "external_pending") return "법무 확인 대기";
  return status || "상태 확인 중";
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return "";
  return `${Number(seconds).toFixed(1)}초`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return "";
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
  return `${Math.max(0, Math.round(bytes / 1024))}KB`;
}

/** 목록에 보여 줄 한 줄 요약: 파일명 · 형식 · 길이 · 크기. */
export function registrationSummary(reg: Pick<VoiceRegistration, "sample">): string {
  const s = reg.sample;
  return [s.filename, s.format, formatDuration(s.duration_s), formatBytes(s.size_bytes)].filter(Boolean).join(" · ");
}

/** 법무 확인 전 상태를 화면에 정직하게 드러내는 말. */
export function registrationStatusNote(reg: Pick<VoiceRegistration, "status" | "note">): string {
  if (reg.status === "external_pending") {
    return "법무 확인 전이라 실제 음성 복제·합성에는 아직 쓰지 않아요. 동의와 샘플 정보만 보관 중이에요.";
  }
  return reg.note || "등록 상태를 확인했어요.";
}
