// 떼돈 아바타 규칙(순수 함수). 상태·감정 → 표정, 소리 크기 → 입 모양.
// 화면 컴포넌트는 components/voice-avatar.tsx. 다른 화면·2.0에서도 이 둘만 가져다 쓰면 된다.
import type { AgentVoiceState } from "./voice-agent.ts";

/** 말할 때 바탕 표정. 입 모양 그림이 있는 세 가지 중에서 고른다. */
export type TalkFace = "E04" | "E13" | "E03";
export function talkFace(emotion?: string | null): TalkFace {
  if (["joy", "welcome", "playful", "achievement", "surprise"].includes(emotion ?? "")) return "E03";
  if (["worry", "comfort", "caution", "retry"].includes(emotion ?? "")) return "E13";
  return "E04";
}
export const mouthSrc = (face: TalkFace, open: 0 | 1 | 2) => `/characters/mouth/${face}-${open}.webp`;

/** 소리 크기 → 입(0 다묾 · 1 반 · 2 크게). 경계에서 떨리지 않게 닫을 때 문턱을 조금 낮춘다. */
export function mouthFor(level: number, prev: 0 | 1 | 2): 0 | 1 | 2 {
  const slack = 0.75;
  if (level >= (prev === 2 ? 0.1 * slack : 0.1)) return 2;
  if (level >= (prev >= 1 ? 0.025 * slack : 0.025)) return 1;
  return 0;
}

/** 답을 다 읽은 뒤 잠깐 보여 줄 얼굴. 없으면 바로 듣기로 돌아간다. */
export function afterReply(reply: { intent?: string; pending_confirmation?: unknown; blocked?: unknown }, emotion?: string | null): AgentVoiceState | null {
  if (reply.pending_confirmation) return "check";
  if (reply.blocked) return "caution";
  if (emotion === "achievement") return "success";
  if (reply.intent === "goals") return "progress";
  return null;
}
