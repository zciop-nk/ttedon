// 앱이 정해 둔 말은 원본 품질로 미리 만든 파일(public/voice)을 튼다. 짧은 말이 덜 뭉개지고, 서버 음성이 없어도 나온다.
// 사용자 이야기·금액·날짜가 든 말은 여기 없다. 하나라도 모르는 문장이 섞이면 통째로 서버에 맡긴다(목소리가 섞이지 않게).
import lines from "./voice-lines.json" with { type: "json" };

export const CHARACTER_VOICES = ["nova", "coral", "alloy", "sage"] as const;
const IDS = lines as Record<string, string>;
const BY_LENGTH = Object.keys(IDS).sort((a, b) => b.length - a.length);
const tidy = (s: string) => s.replace(/\s+/g, " ").trim();

/** 글 전체가 정해 둔 말로만 되어 있으면 그 문장들, 아니면 null. */
export function knownLines(script: string): string[] | null {
  let rest = tidy(script);
  const out: string[] = [];
  while (rest) {
    const hit = BY_LENGTH.find((l) => rest.startsWith(l) && (rest.length === l.length || rest[l.length] === " "));
    if (!hit) return null;
    out.push(hit); rest = rest.slice(hit.length).trim();
  }
  return out.length ? out : null;
}

export function clipUrls(voice: string | null | undefined, script: string): string[] | null {
  if (!(CHARACTER_VOICES as readonly string[]).includes(voice ?? "")) return null;
  return knownLines(script)?.map((l) => `/voice/${voice}/${IDS[l]}.mp3`) ?? null;
}

export const allClipUrls = (voice: string) => Object.values(IDS).map((id) => `/voice/${voice}/${id}.mp3`);
