// 환불·빌려준 돈·완료 화면이 함께 쓰는 진행 금액 (UX 지시서 6쪽 MoneyProgress).
// 금액은 서버 값만 골라 담고, 화면에서 새로 계산하지 않아요. 진행률도 서버 progress_pct를 먼저 써요(옛 서버면 확인된 수령액 ÷ 기준액).
import type { Loan, LoanView, RefundCheck } from "./api.ts";

export type AmountKind = "expected_refund" | "loan_principal";
export type ProgressState = "unknown" | "waiting" | "partial" | "checking" | "done" | "error";
export type MoneyProgress = {
  total: number | null; confirmed_received: number | null; remaining: number | null;
  amount_kind: AmountKind; currency: "KRW"; evidence_status: "self_reported" | "both_confirmed" | "none";
  next_check_at: string | null; version: number | null; state: ProgressState;
  /** 서버가 계산한 진행률(progress_pct). 모르면 null이고, 화면이 0%로 채우지 않아요. */
  pct?: number | null;
};

const int = (n: unknown): number | null => (typeof n === "number" && Number.isInteger(n) && n >= 0 ? n : null);

/** 기준액을 모르거나 0이거나 숫자가 서로 안 맞으면 비율 대신 null('확인 필요'). */
export function ratioOf(p: Pick<MoneyProgress, "total" | "confirmed_received" | "pct">): number | null {
  if (!p.total || p.confirmed_received == null || p.confirmed_received > p.total) return null;
  return p.pct != null ? p.pct / 100 : p.confirmed_received / p.total;
}

function stateOf(total: number | null, got: number | null, finished: boolean): ProgressState {
  if (total != null && got != null && got > total) return "error";
  if (finished) return "done";
  if (!total) return "unknown";
  if (got === total) return "checking"; // 금액은 다 찼지만 완료 확인 전
  return got ? "partial" : "waiting";
}

export function refundProgress(c: RefundCheck | null): MoneyProgress {
  const total = int(c?.expected_refund_amount), got = int(c?.received_amount);
  const done = c?.status === "received";
  return { total, confirmed_received: got, remaining: done ? 0 : int(c?.remaining_amount) ?? (got ? null : total),
    amount_kind: "expected_refund", currency: "KRW", evidence_status: got ? "self_reported" : "none",
    next_check_at: done ? null : (c?.next_check_on ?? c?.snooze_until ?? c?.expected_refund_on ?? null), version: null, pct: int(c?.progress_pct), state: stateOf(total, got, done) };
}

const active = (r: Loan["repayments"][number]) => r.status !== "reversed";

/** 받은 금액은 서버 잔액(balance)과 원금의 차이. 기록 줄을 화면에서 다시 더하지 않아요. */
export function loanProgress(v: LoanView): MoneyProgress {
  const total = int(v.loan.principal), remaining = int(v.balance);
  const rp = v.repayment_progress;
  const got = int(rp?.confirmed_principal_paid) ?? (total != null && remaining != null && remaining <= total ? total - remaining : null);
  const done = v.loan.status === "completed";
  // 원금을 다 받아도 이자가 남았거나 얼마인지 모르면 아직 양쪽 확인 단계가 아니에요.
  const raw = stateOf(total, got, done), owesInterest = v.loan.interest?.kind === "agreed" && v.interest_remaining !== 0;
  return { total, confirmed_received: got, remaining, amount_kind: "loan_principal", currency: "KRW",
    evidence_status: done ? "both_confirmed" : v.loan.repayments.some(active) ? "self_reported" : "none",
    next_check_at: done ? null : (rp?.next_check_on ?? v.loan.due_on), pct: int(rp?.progress_pct), version: v.repayment_snapshot?.version ?? null,
    state: total != null && remaining != null && remaining > total ? "error" : raw === "checking" && owesInterest ? "partial" : raw };
}

export const PROGRESS_LABEL: Record<ProgressState, string> = {
  unknown: "확인 필요", waiting: "아직 받은 돈 없음", partial: "일부 받음", checking: "금액은 다 찼어요 · 확인 전", done: "다 받음", error: "금액을 다시 확인해 주세요",
};
export const KIND_LABEL: Record<AmountKind, string> = { expected_refund: "못 받은 수업 가치 · 단순 환산", loan_principal: "빌려준 원금" };
export const EVIDENCE_LABEL = { none: "아직 없음", self_reported: "내가 적은 기록", both_confirmed: "양쪽 모두 확인" } as const;

/** 화면 낭독기와 색을 못 보는 분을 위한 한 줄. */
export function progressText(p: MoneyProgress): string {
  const r = ratioOf(p);
  if (p.state === "error") return PROGRESS_LABEL.error;
  if (p.state === "waiting" && p.total) return `${p.total.toLocaleString("ko-KR")}원 중 아직 받은 기록이 없어요`;
  if (r == null) return "기준 금액을 몰라서 진행률을 계산하지 않았어요. 확인 필요";
  return `${p.total!.toLocaleString("ko-KR")}원 중 ${p.confirmed_received!.toLocaleString("ko-KR")}원 받음, ${Math.floor(r * 100)}퍼센트`;
}
