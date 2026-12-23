// B09 공유 유입 분석 — 공유 확인서(/r/[token])를 연 사람이 어느 단계까지 봤는지 서버에 보낸다.
// 서버(POST /api/r/{token}/events)가 같은 토큰·단계·방문자를 1건으로 합치므로 실패해도 화면은 그대로 동작한다.
import type { SharedReport, ShareEventStage } from "./v2-api.ts";

export const SHARE_STAGE_LABEL: Record<ShareEventStage, string> = {
  click: "공유 링크 유입",
  free: "무료 미리보기 확인",
  paid: "유료 잠금해제",
};

export type ShareFunnelApi = {
  recordShareEvent: (token: string, input: { stage: ShareEventStage; visitor_id?: string }) => Promise<unknown>;
};

/** 열려 있는 공유본이 유료 전체면 click → free → paid, 미리보기면 click → free를 보낸다. */
export function stagesForSharedReport(report: Pick<SharedReport, "paid" | "locked_count" | "items">): ShareEventStage[] {
  const fullPaid = report.paid === true || (report.items.length > 0 && report.locked_count === 0);
  return fullPaid ? ["click", "free", "paid"] : ["click", "free"];
}

/** 단계별로 유입 기록을 보낸다. 한 단계가 실패해도 나머지는 보내고 오류는 삼킨다(화면을 막지 않는다). */
export async function recordSharedView(
  api: ShareFunnelApi,
  token: string,
  report: Pick<SharedReport, "paid" | "locked_count" | "items">,
  visitorId?: string,
): Promise<ShareEventStage[]> {
  const sent: ShareEventStage[] = [];
  for (const stage of stagesForSharedReport(report)) {
    try {
      await api.recordShareEvent(token, visitorId ? { stage, visitor_id: visitorId } : { stage });
      sent.push(stage);
    } catch {
      // 유입 기록 실패는 확인서 열람을 막지 않는다
    }
  }
  return sent;
}
