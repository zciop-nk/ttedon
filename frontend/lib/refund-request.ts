// B05·P-11 환불 신청 화면 문구·상태 — 서버의 환불 규칙 판정(refund-eligibility)을 그대로 화면 말로 옮긴다.
// 화면이 규칙을 지어내지 않고, 서버가 막은 이유(열람·5분 창)를 그대로 보여 준다.
import type { RefundEligibility } from "./v2-api.ts";
import { formatKrw } from "./v2-format.ts";

export const REFUND_POLICY_LINES = [
  "유료 결과를 열람하기 전 · 결제 후 5분 이내: 전액 환불",
  "유료 결과를 열람한 뒤: 디지털 콘텐츠 특성상 청약철회 제한(환불 불가)",
  "결제 후 5분이 지나고 열람하지 않은 경우: 자동 환불 창 마감 · 결제 오류·중복 결제는 문의로 확인",
] as const;

export type RefundRequestTone = "allowed" | "blocked" | "done" | "info";

export type RefundRequestView = {
  tone: RefundRequestTone;
  badge: string;
  title: string;
  detail: string;
  canSubmit: boolean;
  submitLabel: string;
  countdown: string | null;
  viewedAtLabel: string | null;
  amountLabel: string | null;
  policyLines: string[];
};

export function formatCountdown(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  if (safe <= 0) return "환불 가능 시간이 지났어요";
  const minutes = Math.floor(safe / 60);
  const rest = safe % 60;
  return minutes > 0 ? `${minutes}분 ${rest}초 남음` : `${rest}초 남음`;
}

function timeLabel(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleString("ko-KR", { timeZone: "Asia/Seoul", month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function base(): Omit<RefundRequestView, "tone" | "badge" | "title" | "detail" | "canSubmit" | "submitLabel"> {
  return { countdown: null, viewedAtLabel: null, amountLabel: null, policyLines: [...REFUND_POLICY_LINES] };
}

export function refundRequestView(e: RefundEligibility | null): RefundRequestView {
  if (!e) {
    return {
      ...base(),
      tone: "info",
      badge: "확인 전",
      title: "환불 가능 여부를 확인하고 있어요",
      detail: "결제 기록과 열람 여부를 확인한 뒤 안내해 드려요.",
      canSubmit: false,
      submitLabel: "확인 중",
    };
  }
  const common = {
    ...base(),
    countdown: e.decision === "full_refund_allowed" ? formatCountdown(e.seconds_remaining) : null,
    viewedAtLabel: timeLabel(e.content.viewed_at),
    amountLabel: e.refundable_krw > 0 ? formatKrw(e.refundable_krw) : null,
  };
  switch (e.decision) {
    case "full_refund_allowed":
      return {
        ...common,
        tone: "allowed",
        badge: "환불 가능",
        title: `지금 환불하면 ${formatKrw(e.refund_amount_krw)}을 전액 돌려받아요`,
        detail: "아직 유료 리포트를 열람하지 않았고 결제 후 5분 안이에요. 환불을 신청하면 남은 금액을 전액 환불해 드려요.",
        canSubmit: true,
        submitLabel: `${formatKrw(e.refund_amount_krw)} 환불 신청`,
      };
    case "blocked_after_view":
      return {
        ...common,
        tone: "blocked",
        badge: "환불 제한",
        title: "이미 리포트를 열람해서 환불할 수 없어요",
        detail: `${common.viewedAtLabel ? `${common.viewedAtLabel}에 ` : ""}유료 결과를 열람했어요. 결제 즉시 제공되는 디지털 콘텐츠는 열람한 뒤 청약철회가 제한돼요.`,
        canSubmit: false,
        submitLabel: "환불할 수 없어요",
      };
    case "blocked_window_expired":
      return {
        ...common,
        tone: "blocked",
        badge: "환불 창 마감",
        title: "결제 후 5분이 지나 자동 환불을 할 수 없어요",
        detail: "결제 오류·중복 결제로 확인되면 문의·신고에서 수동으로 확인해 드려요.",
        canSubmit: false,
        submitLabel: "환불할 수 없어요",
      };
    case "already_refunded":
      return {
        ...common,
        tone: "done",
        badge: "환불 완료",
        title: "이미 전액 환불된 결제예요",
        detail: "환불 내역은 결제 기록에 남아 있어요.",
        canSubmit: false,
        submitLabel: "환불 완료",
      };
    case "blocked_window_unknown":
      return {
        ...common,
        tone: "blocked",
        badge: "확인 필요",
        title: "결제 승인 시각을 확인할 수 없어요",
        detail: "자동 환불을 진행하지 않았어요. 문의·신고로 확인해 주세요.",
        canSubmit: false,
        submitLabel: "문의로 확인",
      };
    case "not_paid":
      return {
        ...common,
        tone: "info",
        badge: "환불 대상 아님",
        title: "결제가 승인되지 않아 환불할 금액이 없어요",
        detail: e.reason ?? "결제 대기·실패·취소된 기록은 환불 대상이 아니에요.",
        canSubmit: false,
        submitLabel: "환불 대상 아님",
      };
    default:
      return {
        ...common,
        tone: "blocked",
        badge: "환불 불가",
        title: "이 결제는 환불할 수 없어요",
        detail: e.reason ?? "환불 규칙을 확인해 주세요.",
        canSubmit: false,
        submitLabel: "환불할 수 없어요",
      };
  }
}

/** 환불 신청 실패(409 등) 응답의 오류 코드를 화면 문구로. */
export function refundErrorCopy(code: string, detail?: string | null): string {
  switch (code) {
    case "refund_blocked_after_view":
      return "이미 리포트를 열람해서 환불할 수 없어요. 결제 즉시 제공되는 디지털 콘텐츠는 열람한 뒤 청약철회가 제한돼요.";
    case "refund_window_expired":
      return "결제 후 5분이 지나 자동 환불을 할 수 없어요. 결제 오류·중복 결제는 문의로 확인해 주세요.";
    case "already_refunded":
      return "이미 전액 환불된 결제예요.";
    case "payment_provider_not_configured":
      return "결제사 연결이 아직 준비되지 않아 환불을 진행하지 않았어요. 돈이 빠지지 않았어요.";
    case "payment_provider_conflict":
      return "결제사가 환불을 거절했어요. 잠시 뒤 결제 기록을 다시 확인해 주세요.";
    default:
      return detail?.trim() || "환불 신청을 처리하지 못했어요. 잠시 뒤 다시 시도해 주세요.";
  }
}
