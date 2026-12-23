/** 담당자 화면(/admin/support)의 이름표와 처리 선택지. 상태 값은 backend/app/support/service.py와 같다. */

export const ADMIN_STATUS: Record<string, string> = {
  received: "접수됨",
  in_progress: "확인 중",
  answered: "답변 완료",
  resolved: "해결됨",
  closed: "종료",
  dispute_received: "분쟁 접수됨",
  reviewing: "확인 중",
  rejected: "반려됨",
};

export const CATEGORY_LABEL: Record<string, string> = {
  inquiry: "이용 문의",
  bug: "오류 제보",
  payment: "결제·환불",
  account: "계정",
  abuse: "부적절한 행동",
  dispute: "분쟁",
  fraud: "허위·사기 의심",
  spam: "스팸",
  other: "기타",
};

export const TARGET_LABEL: Record<string, string> = { listing: "매물", user: "이용자", chat: "대화", transaction: "거래" };

export type AdminAction = { status: string; label: string; needsText: boolean };

/** 답변·결론을 내는 상태는 이유 없이 저장하지 못하게 한다. */
export const ADMIN_ACTIONS: Record<"ticket" | "report", AdminAction[]> = {
  ticket: [
    { status: "answered", label: "답변 완료", needsText: true },
    { status: "in_progress", label: "확인 중", needsText: false },
    { status: "resolved", label: "해결됨", needsText: false },
    { status: "closed", label: "종료", needsText: false },
  ],
  report: [
    { status: "reviewing", label: "확인 중", needsText: false },
    { status: "resolved", label: "처리 완료", needsText: true },
    { status: "rejected", label: "반려", needsText: true },
  ],
};

export function isOverdue(item: { open: boolean; sla_due_at: string | null }, now = Date.now()): boolean {
  const due = item.sla_due_at ? Date.parse(item.sla_due_at) : NaN;
  return item.open && due < now;
}

export function formatDateTimeKo(iso: string | null): string {
  const at = iso ? new Date(iso) : null;
  if (!at || Number.isNaN(at.getTime())) return "";
  return new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", month: "long", day: "numeric", hour: "numeric", minute: "2-digit" }).format(at);
}
