// G3 알림함 도우미: 알림이 가리키는 화면 주소. 서버 target.type은 case · loan · refund(H9) · pass(N09·N10) 등이에요.
import type { NotificationTarget } from "./api.ts";

export function targetHref(t: NotificationTarget): string | null {
  const id = (k: string) => { const v = (t as { [key: string]: unknown })[k]; return typeof v === "string" && v ? encodeURIComponent(v) : null; };
  if (t.type === "refund") return id("case_id") && `/cases/${id("case_id")}/refund`;
  if (t.type === "case") return id("case_id") && `/cases/${id("case_id")}`;
  if (t.type === "loan") return id("loan_id") && `/loans/${id("loan_id")}`;
  if (t.type === "pass" || t.type === "draft") return id("pass_id") && `/passes/${id("pass_id")}`;
  if (t.type === "market_deal") return id("application_id") && `/market/deals/${id("application_id")}`;
  if (t.type === "market_chat") return id("chat_id") && `/market/chats/${id("chat_id")}`;
  if (t.type === "market_match") return id("listing_id") && `/market/listings/${id("listing_id")}/detail`;
  if (t.type === "support_ticket") return "/settings/support";
  if (t.type === "support_report") return "/market/report";
  if (id("case_id")) return `/cases/${id("case_id")}`;
  if (id("pass_id")) return `/passes/${id("pass_id")}`;
  return null;
}

/** "12월 28일 아침까지" 같은 미룬 끝 시각 (KST) */
export function untilLabel(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.toLocaleDateString("ko-KR", { timeZone: "Asia/Seoul", month: "long", day: "numeric" })}까지`;
}
