// F11-06 음성 위임 — 확인 카드(pending_confirmation)에서 바로 맡긴 일로 저장하는 버튼 문구·상태.
import type { DelegationConfirmResult } from "./v2-api.ts";

export type DelegationCard = {
  confirmation_id?: string;
  action?: string;
  summary?: string;
  status?: string;
  expires_at?: string;
};

export const DELEGATE_ACTION = "delegate_task";

export type DelegationCardView = {
  canSave: boolean;
  label: string;
  note: string;
};

/** 확인 카드가 '맡긴 일 저장'으로 바로 저장할 수 있는 카드인지 판단한다. */
export function delegationCardView(card: DelegationCard | null | undefined, nowMs: number = Date.now()): DelegationCardView {
  if (!card || card.action !== DELEGATE_ACTION || !card.confirmation_id) {
    return { canSave: false, label: "", note: "" };
  }
  if (card.status && card.status !== "pending") {
    return { canSave: false, label: "이미 저장됨", note: "이 카드는 이미 처리됐어요." };
  }
  const expires = card.expires_at ? Date.parse(card.expires_at) : NaN;
  if (Number.isFinite(expires) && expires <= nowMs) {
    return { canSave: false, label: "시간 지남", note: "확인 카드 유효 시간이 지났어요. 다시 말씀해 주세요." };
  }
  return {
    canSave: true,
    label: "맡긴 일로 저장",
    note: "저장만 해요. 실제 전화·발송 같은 외부 실행은 사람 승인 뒤에만 진행해요.",
  };
}

/** 저장 응답을 화면 문구로. */
export function delegationSavedMessage(result: Pick<DelegationConfirmResult, "duplicate" | "task"> | null | undefined): string {
  if (!result) return "맡긴 일로 저장했어요";
  if (result.duplicate) return "이미 맡긴 일에 저장돼 있어요";
  const title = result.task?.title?.trim();
  return title ? `맡긴 일로 저장했어요 · ${title}` : "맡긴 일로 저장했어요";
}
