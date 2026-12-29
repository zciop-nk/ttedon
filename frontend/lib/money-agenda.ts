export const labels = {
  check_expiry: "만료 전 이용 일정 확인",
  review_expired: "만료된 이용권 잔여분 확인",
  review_pause: "휴회와 만료일 확인",
  review_pace: "이용 속도 점검",
  verify_pass: "금액과 만료일 확인",
  verify_refunds: "겹치는 환불 기록 확인",
  check_refund: "환불 입금 확인",
  review_evidence: "환불 증빙 확인",
  verify_loan: "차용 약속 확인",
  check_receivable: "받을 돈 확인",
  check_payable: "갚을 돈 확인",
  review_approval: "승인 요청 검토",
  follow_up: "맡긴 일 진행 확인",
};

export type AgendaItem = {
  id: string;
  kind: keyof typeof labels;
  source: "pass" | "case" | "loan" | "goal";
  due_on: string | null;
  days_left: number | null;
  principal?: number;
  remaining_amount?: number | null;
  unused_value?: number | null;
  projected_unused_value?: number | null;
};

export type Dashboard = {
  as_of: string;
  agenda: { items: AgendaItem[] };
  summary: { projected_unused_value: number; projection_unknown_count: number };
};

export function destination(item: AgendaItem) {
  const base = { pass: "passes", case: "cases", loan: "loans", goal: "goals" }[item.source];
  return "/" + base + "/" + encodeURIComponent(item.id) + (item.source === "case" ? "/refund" : "");
}

export function detail(item: AgendaItem) {
  const when = item.days_left === 0 ? "오늘" : item.due_on;
  const amount = item.principal ?? item.remaining_amount ?? item.unused_value;
  const value = amount == null ? null : amount.toLocaleString("ko-KR") + "원";
  const forecast = item.projected_unused_value;
  return [when, value, forecast ? "예상 미사용 " + forecast.toLocaleString("ko-KR") + "원" : null]
    .filter(Boolean).join(" · ");
}
