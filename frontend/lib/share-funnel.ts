// B09 공유 유입 분석 — 공유 확인서(/r/[token])를 연 사람이 어느 단계까지 갔는지 서버에 보낸다.
// 서버(POST /api/r/{token}/events)가 같은 토큰·단계·방문자를 1건으로 합치므로 실패해도 화면은 그대로 동작한다.
// '유료 잠금해제'는 이 방문자가 자기 점검을 결제로 열었을 때 서버가 센다(링크의 유료 전체를 본 것은 결제가 아니다).
import type { ShareEventStage } from "./v2-api.ts";

export const SHARE_STAGE_LABEL: Record<ShareEventStage, string> = {
  click: "공유 링크 유입",
  free: "무료 미리보기 확인",
  paid: "유료 잠금해제",
};

export type ShareFunnelApi = {
  recordShareEvent: (token: string, input: { stage: ShareEventStage; visitor_id?: string }) => Promise<unknown>;
};

const VIEW_STAGES: ShareEventStage[] = ["click", "free"];

/** 단계별로 유입 기록을 보낸다. 한 단계가 실패해도 나머지는 보내고 오류는 삼킨다(화면을 막지 않는다). */
export async function recordSharedView(api: ShareFunnelApi, token: string, visitorId?: string): Promise<ShareEventStage[]> {
  const sent: ShareEventStage[] = [];
  for (const stage of VIEW_STAGES) {
    try {
      await api.recordShareEvent(token, visitorId ? { stage, visitor_id: visitorId } : { stage });
      sent.push(stage);
    } catch {
      // 유입 기록 실패는 확인서 열람을 막지 않는다
    }
  }
  return sent;
}

// 어느 공유 링크를 보고 왔는지. 이 탭에서만 기억하고, 결제로 점검을 열 때 서버에 알려 준다.
export type ReferralStorage = Pick<Storage, "getItem" | "setItem">;
export const SHARE_REF_KEY = "ttedon.share_ref";

export function rememberShareRef(token: string, storage: ReferralStorage | null | undefined = tabStorage()) {
  try { storage?.setItem(SHARE_REF_KEY, token); } catch { /* 저장소를 못 쓰면 유입만 못 센다 */ }
}

/** 잠금 해제 요청에 덧붙일 값. 공유 링크를 거치지 않았으면 빈 값이다. */
export function shareRefInput(visitorId: string, storage: ReferralStorage | null | undefined = tabStorage()): { share_token?: string; visitor_id?: string } {
  try {
    const token = storage?.getItem(SHARE_REF_KEY);
    return token && token.length <= 120 && visitorId !== "anonymous" ? { share_token: token, visitor_id: visitorId } : {};
  } catch { return {}; }
}

function tabStorage(): ReferralStorage | null {
  try { return typeof window === "undefined" ? null : window.sessionStorage; } catch { return null; }
}
