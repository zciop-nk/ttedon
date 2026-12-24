// 떼돈과 나눈 대화를 이 탭에만 잠깐 남겨요. 서버에는 대화를 저장하지 않아요.
// sessionStorage라 탭을 닫으면 사라지고, 로그아웃·데이터 지우기 때 바로 지워요.
import type { AgentReply } from "./api.ts";

export type ChatTurn = { id: number; me: string; voice?: boolean; reply?: AgentReply; error?: string; dismissed?: boolean; saved?: boolean;
  speech?: "loading" | "playing"; speechNote?: string };
export const CHAT_KEY = "td.chat.v1";
export const CHAT_KEEP = 30;

/** 저장할 모양: 끝난 대화만, 최근 30개. 재생 상태와 유효 시간이 있는 확인 카드는 남기지 않아요. */
export function packTurns(turns: ChatTurn[]): ChatTurn[] {
  return turns.filter((t) => t.reply || t.error).slice(-CHAT_KEEP)
    .map(({ id, me, voice, reply, error }) => ({ id, me, ...(voice ? { voice } : {}), ...(error ? { error } : {}),
      ...(reply ? { reply: { ...reply, pending_confirmation: null } } : {}) }));
}
export function unpackTurns(raw: string | null): ChatTurn[] {
  try {
    const list: unknown = JSON.parse(raw ?? "[]");
    if (!Array.isArray(list)) return [];
    return list.filter((t): t is ChatTurn => !!t && typeof t.id === "number" && typeof t.me === "string" && (typeof t.error === "string" || typeof t.reply?.reply === "string"));
  } catch { return []; }
}
export function loadChat(): ChatTurn[] { try { return unpackTurns(window.sessionStorage.getItem(CHAT_KEY)); } catch { return []; } }
export function saveChat(turns: ChatTurn[]) { try { window.sessionStorage.setItem(CHAT_KEY, JSON.stringify(packTurns(turns))); } catch { /* 저장소가 막혀도 대화는 이어져요 */ } }
export function clearChat() { try { window.sessionStorage.removeItem(CHAT_KEY); } catch { /* 없으면 그대로 */ } }
