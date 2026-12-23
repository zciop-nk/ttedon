/**
 * 기회 탐색(F12-03 · E09) — GET /api/opportunities 응답 타입과 문구.
 * 응답 모양은 backend/app/opportunity/service.py scan_opportunities() 그대로다.
 */
export type OpportunityItem = {
  opportunity_id: string;
  kind: "refund" | "transfer" | "price";
  label: string;
  notification_code: string;
  key: string;
  title: string;
  message: string;
  amount: number | null;
  href: string;
  priority: number;
  score: number;
  pass_id: string | null;
  listing_id: string | null;
  alert_id: string | null;
  case_id: string | null;
  basis: Record<string, unknown>;
};

export type OpportunityResult = {
  as_of: string;
  count: number;
  counts: { refund: number; transfer: number; price: number };
  items: OpportunityItem[];
  notified: number;
  notifications_existing: number;
  rules: Record<string, string>;
  note: string;
};

export type OpportunityTone = "forest" | "amber" | "coral";

export function opportunityTone(kind: string): OpportunityTone {
  if (kind === "refund") return "coral";
  if (kind === "price") return "amber";
  return "forest";
}

/** 머리말 한 줄. 기회가 없으면 빈 문자열. */
export function opportunityHeadline(counts: OpportunityResult["counts"]): string {
  const parts: string[] = [];
  if (counts.refund) parts.push(`환불 ${counts.refund}`);
  if (counts.transfer) parts.push(`양도 ${counts.transfer}`);
  if (counts.price) parts.push(`가격 ${counts.price}`);
  return parts.length ? parts.join(" · ") : "";
}

/** 기회 금액 표시. 금액을 모르는 기회는 빈 문자열(지어내지 않는다). */
export function opportunityAmount(item: Pick<OpportunityItem, "amount">): string {
  return item.amount == null ? "" : `${item.amount.toLocaleString("ko-KR")}원`;
}
