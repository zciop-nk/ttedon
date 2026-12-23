// H9 환불 받았는지 확인 (S17). 서버 모양: GET /api/cases/{id}/refund-plan → RefundCheck.
// "일부만 받았어요"는 해결이 아니에요 — 남은 금액을 계속 챙겨요.
import type { RefundCheck } from "./api.ts";

export type RefundStage = "none" | "scheduled" | "asking" | "received" | "partial" | "not_received" | "later" | "superseded";
export type RefundView = { stage: RefundStage; tone: "forest" | "amber" | "coral" | "line"; title: string; sub: string;
  resolved: boolean; canAnswer: boolean; canReplan: boolean };

// 카드의 금액 표기(192만 원)와 같은 모양으로 맞춰요. 만 원 단위로 안 떨어지면 원 단위 그대로.
const won = (n: number | null | undefined) => n == null ? "확인 필요"
  : n >= 10000 && n % 10000 === 0 ? `${(n / 10000).toLocaleString("ko-KR")}만 원` : `${n.toLocaleString("ko-KR")}원`;
const day = (d: string | null | undefined) => d ? d.replaceAll("-", ".") : "미정";

export function refundView(c: RefundCheck | null): RefundView {
  if (!c) return { stage: "none", tone: "line", title: "환불 예정일을 아직 몰라요", sub: "가게가 약속한 환불 날짜를 적어 두면, 그날이 지났을 때 받았는지 여쭤볼게요.", resolved: false, canAnswer: false, canReplan: true };
  switch (c.status) {
    case "received":
      return { stage: "received", tone: "forest", title: "환불을 다 받았어요", sub: `받은 금액 ${won(c.received_amount)} · 이 약속은 해결로 기록했고, 이후 같은 소식은 조용히 넘겨요.`, resolved: true, canAnswer: false, canReplan: false };
    case "partial":
      // #68: received_amount는 누적 수령액, remaining_amount는 최초 예상액 − 누적 수령액
      return { stage: "partial", tone: "amber", title: `일부만 받았어요 · 남은 ${won(c.remaining_amount)}`, sub: `${c.received_amount != null ? `지금까지 ${won(c.received_amount)} 받았어요` : "받은 금액을 기록했어요"}. 아직 해결이 아니라 남은 금액을 계속 챙길게요.`, resolved: false, canAnswer: true, canReplan: true };
    case "not_received":
      return { stage: "not_received", tone: "coral", title: "아직 못 받았어요", sub: "받지 못한 걸로 기록했어요. 아래 순서로 다음 행동을 고를 수 있어요. 새 예정일을 받으면 다시 적어 주세요.", resolved: false, canAnswer: true, canReplan: true };
    case "later":
      return { stage: "later", tone: "line", title: `${day(c.snooze_until)}에 다시 여쭤볼게요`, sub: "그 전에 확인되면 언제든 답해 주세요.", resolved: false, canAnswer: true, canReplan: true };
    case "superseded":
      return { stage: "superseded", tone: "line", title: "정정 공지로 새 사건이 생겼어요", sub: "이 사건의 예정일은 더 묻지 않아요. 최신 사건에서 확인해 주세요.", resolved: false, canAnswer: false, canReplan: false };
    default:
      return c.checked_event_id
        ? { stage: "asking", tone: "amber", title: `약속한 날(${day(c.expected_refund_on)})이 지났어요`, sub: "계좌는 보지 않아요. 받으셨는지 알려 주세요.", resolved: false, canAnswer: true, canReplan: true }
        : { stage: "scheduled", tone: "line", title: `약속한 날(${day(c.expected_refund_on)})이 지나면 여쭤볼게요`, sub: "그때까지는 조용히 기다려요. 날짜가 바뀌면 고쳐 주세요.", resolved: false, canAnswer: false, canReplan: true };
  }
}

/** 일부 환불 금액 확인. limit은 지금 남은 금액(없으면 계약 기준 최초 예상액). 문제가 있으면 이유, 괜찮으면 null. */
export function partialProblem(raw: string, limit: number | null): string | null {
  const n = Number(raw.replace(/[^\d]/g, ""));
  if (!raw.trim() || !Number.isFinite(n) || n <= 0) return "받은 금액을 적어 주세요.";
  if (limit != null && n > limit) return `남은 금액(${won(limit)})보다 클 수 없어요.`;
  if (limit != null && n === limit) return "다 받았다면 ‘네, 다 받았어요’를 눌러 주세요.";
  return null;
}

export const REPLY_LABEL = { received: "네, 다 받았어요", partial: "일부만 받았어요", not_received: "아직 못 받았어요", later: "잘 모르겠어요 · 3일 뒤에" } as const;

/** H9 금액 칸. 화면에서 더하거나 빼지 않고 서버 값만 골라 이름을 붙여요 (금액 계산은 백엔드 계약 기준). */
export type RefundAmountRow = { key: "initial" | "this_round" | "received" | "remaining" | "next_due"; label: string; value: number | string; small?: string };
export function refundAmounts(c: RefundCheck | null): RefundAmountRow[] {
  if (!c) return [];
  const rows: RefundAmountRow[] = [];
  // #68 계약: 새 예정일을 적어도 expected_refund_amount에는 최초 예상액이 그대로 남고,
  // received_amount는 지금까지 받은 누적 수령액, remaining_amount는 최초 예상액 − 누적 수령액이에요.
  // (회차별 수령액·누적은 history[].received_amount / history[].received_total에 따로 남아요.)
  const replanned = c.history.length > 0 && c.status === "waiting";
  if (c.expected_refund_amount != null) rows.push({ key: "initial", label: "처음 예상한 환불액", value: c.expected_refund_amount, small: "남은 수업만큼의 금액 · 실제 환불액과 다를 수 있어요" });
  if (c.received_amount != null) rows.push({ key: "received", label: c.status === "received" ? "받은 금액 (합계)" : "지금까지 받은 금액 (합계)", value: c.received_amount });
  if (c.remaining_amount != null && c.status !== "received") rows.push({ key: "remaining", label: "아직 못 받은 금액", value: c.remaining_amount });
  if (replanned) rows.push({ key: "next_due", label: "다음 예정일", value: day(c.expected_refund_on) });
  return rows;
}

/** 가게 환불과 카드 할부 항변은 같은 돈을 두 번 받는 길이 아니에요 (단순 합산 금지). */
export const NOT_ADDITIVE_NOTE = "가게 환불과 카드사 할부 항변은 같은 돈을 두 번 받는 길이 아니에요. 카드사가 남은 할부 청구를 멈추면 그만큼은 가게에 받을 돈에서 빠질 수 있어요. 두 금액을 더하지 말고, 정확한 금액은 가게·카드사와 확인해 주세요.";

/** 정정 공지로 새 사건이 생긴 사건이면 서버 상태와 상관없이 '대체됨'으로 보여요 (답·예정일 입력 잠금). */
export function refundViewFor(c: RefundCheck | null, successorId: string | null): RefundView {
  if (!successorId) return refundView(c);
  return { stage: "superseded", tone: "line", title: "정정 공지로 새 사건이 생겼어요", sub: "이 사건에서는 더 묻지 않아요. 환불 기록은 최신 사건에서 이어서 확인해 주세요.", resolved: false, canAnswer: false, canReplan: false };
}

/** 사건 목록에서 이 사건을 대체한 가장 최근 사건 번호 (없으면 null). */
export function latestSuccessor(id: string, cases: { case_id: string; supersedes_case_id?: string | null }[]): string | null {
  let cur = id;
  const seen = new Set([id]);
  for (;;) {
    const next = cases.find((x) => x.supersedes_case_id === cur);
    if (!next || seen.has(next.case_id)) return cur === id ? null : cur;
    seen.add(next.case_id); cur = next.case_id;
  }
}

// 환불 응답 한 번에 하나씩 쓰는 요청 id (서버 client_request_id, 8~80자). 같은 id는 같은 응답으로 봐요.
export function newRequestId(): string {
  const c = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  return c?.randomUUID ? c.randomUUID() : `req-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}
