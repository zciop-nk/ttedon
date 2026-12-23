// 홈 '오늘 확인할 일' 줄 세우기 (추가 기획 09, N05). 순서는 서버(GET /api/priorities)와 같아요:
// 기한 지남 → 승인 필요 → 확인 필요(보류) → 기한 가까운 순. 같은 단계 안에서는 서버가 준 순번을 먼저 따라요.
import type { Goal, LoanView, RefundCheck } from "./api.ts";
import type { Case, Pass } from "./types.ts";

export type TodayItem = { key: string; bucket: 0 | 1 | 2 | 3; rank: number; due: string | null;
  tone: "coral" | "amber" | "forest"; chip: string; title: string; reason: string; href: string; action: string; meta: string; face: string;
  /** 이 일에 걸린 돈(원). 서버가 준 값만 쓰고, 모르면 비워요. */ amount?: number };
export type Priority = { kind: "pass_goal" | "loan_goal" | "case"; id: string; rank: number; why: string[]; title?: string; href?: string; action_label?: string };

const short = (iso: string | null | undefined) => { if (!iso) return ""; const [, m, d] = iso.slice(0, 10).split("-").map(Number); return `${m}월 ${d}일`; };
const enc = encodeURIComponent;
const money = (n: number | null | undefined) => typeof n === "number" && n > 0 ? { amount: n } : {};
export const placeOf = (p?: Pass) => p ? [p.business.name, p.business.branch].filter(Boolean).join(" ") : "이용권";

const PAY: Record<string, string> = { card_lump_sum: "카드 일시불", bank_transfer: "계좌이체", cash: "현금" };
const payOf = (p: Pass) => { const i = p.payment.installment; return p.payment.method === "card_installment" ? `카드 ${i ? `${i.months}개월 ` : ""}할부` : PAY[p.payment.method] ?? ""; };
/** 같은 가게 이름의 이용권이 여러 장이면 서로 다른 점(누구 것·결제 방법·계약일)을 짧게 붙여 구분해요. 한 장뿐이면 빈 문자열. */
export function passTag(p: Pass, all: Pass[]): string {
  const same = all.filter((o) => placeOf(o) === placeOf(p));
  if (same.length < 2) return "";
  const parts: string[] = [];
  if (new Set(same.map((o) => o.member?.display_name)).size > 1 && p.member?.display_name) parts.push(p.member.display_name);
  if (new Set(same.map(payOf)).size > 1 && payOf(p)) parts.push(payOf(p));
  if (!parts.length && p.contract.signed_on) parts.push(`${short(p.contract.signed_on)} 계약`);
  return parts.join(" · ");
}

/** 받침에 맞춰 조사를 골라요. 한글로 끝나지 않으면 '이(가)'처럼 둘 다 적어요. */
export function josa(word: string, withFinal: string, without: string): string {
  const c = word.trim().charCodeAt(word.trim().length - 1) - 0xac00;
  return c < 0 || c > 11171 ? `${word}${withFinal}(${without})` : `${word}${c % 28 ? withFinal : without}`;
}

export function dayGap(iso: string | null | undefined, today: string): number | null {
  if (!iso) return null;
  const n = Math.round((Date.parse(iso.slice(0, 10)) - Date.parse(today)) / 86400000);
  return Number.isFinite(n) ? n : null;
}

export function todayItems(x: { active: Case[]; passes: Pass[]; loans: LoanView[]; refunds: RefundCheck[]; goals: Goal[]; priorities: Priority[]; today: string }): TodayItem[] {
  const pass = new Map(x.passes.map((p) => [p.pass_id, p]));
  const goalCases = new Map(x.goals.map((g) => [g.goal_id, g.case_ids ?? []]));
  const rankOf = (caseId: string) => {
    const hit = x.priorities.find((p) => p.kind === "case" ? p.id === caseId : p.kind === "pass_goal" && goalCases.get(p.id)?.includes(caseId));
    return hit ? hit.rank : 999;
  };
  const allPasses = [...pass.values()];
  const tagOf = (id: string) => { const p = pass.get(id), t = p ? passTag(p, allPasses) : ""; return t ? `${t} 이용권이에요. ` : ""; };
  const out: TodayItem[] = [];
  for (const r of x.refunds) {
    const gap = dayGap(r.expected_refund_on, x.today);
    const asks = r.status === "waiting" && (!!r.checked_event_id || (gap != null && gap < 0));
    const again = r.status === "later" && !!r.snooze_until && r.snooze_until <= x.today;
    if (!asks && !again) continue;
    const name = placeOf(pass.get(r.pass_id)), tag = tagOf(r.pass_id);
    out.push({ key: `refund-${r.case_id}`, bucket: 0, rank: rankOf(r.case_id), due: r.expected_refund_on, tone: "coral", chip: "예정일 지남",
      title: "환불 예정일이 지났어요.", reason: `${tag}${josa(name, "이", "가")} 약속한 ${short(r.expected_refund_on)}이 지났어요. 들어온 돈이 있었나요?`,
      href: `/cases/${enc(r.case_id)}/refund`, action: "받은 돈 확인하기", meta: short(r.expected_refund_on), face: "E14", ...money(r.remaining_amount ?? r.expected_refund_amount) });
  }
  for (const v of x.loans) {
    const L = v.loan, gap = dayGap(L.due_on, x.today), href = `/loans/${enc(L.loan_id)}`;
    if (L.status === "completed" || L.status === "cancelled" || gap == null || gap > 7) continue;
    // 이번 기한 주기를 '이번엔 안 보내기'로 거절했으면 홈 활성 카드에서 뺐어요 (기록·선호는 그대로, UI-01)
    if (v.deadline_declined) continue;
    const lent = L.role === "lender";
    out.push(gap < 0
      ? { key: href, bucket: 0, rank: 999, due: L.due_on, tone: "coral", chip: "예정일 지남", title: `${L.counterparty_ref} 상환일이 지났어요.`,
          reason: lent ? `갚기로 한 날은 ${short(L.due_on)}이었어요. 받으셨는지 확인해 주세요.` : `갚기로 한 날은 ${short(L.due_on)}이었어요.`, href, action: lent ? "받은 돈 확인하기" : "약속 확인하기", meta: short(L.due_on), face: "E14", ...money(v.balance) }
      : { key: href, bucket: 3, rank: 999, due: L.due_on, tone: "forest", chip: gap === 0 ? "오늘" : `D-${gap}`, title: `${L.counterparty_ref} 상환일이 다가와요.`,
          reason: gap === 0 ? "오늘이 갚기로 한 날이에요." : `상환 예정일까지 ${gap}일 남았어요.`, href, action: "약속 내용 보기", meta: short(L.due_on), face: "E04", ...money(v.balance) });
  }
  for (const c of x.active) {
    const hold = c.decision === "HOLD", closed = c.classification?.notice_type === "closure", name = placeOf(pass.get(c.pass_id)), tag = tagOf(c.pass_id);
    out.push({ key: `case-${c.case_id}`, bucket: hold ? 2 : 1, rank: rankOf(c.case_id), due: null, tone: hold ? "amber" : "coral",
      chip: hold ? "아직 확인 중" : closed ? "운영 종료" : "승인 필요",
      title: hold ? `${name} 소식을 더 확인해야 해요.` : closed ? `${josa(name, "이", "가")} 문을 닫아요.` : c.summary,
      reason: tag + (hold ? c.summary : "요청서를 준비했어요. 승인하기 전에는 보내지 않아요."),
      href: `/cases/${enc(c.case_id)}`, action: hold ? "필요한 자료 보기" : "요청서 검토하기", meta: hold ? "자료 필요" : "승인 필요", face: hold ? "E12" : "E13" });
  }
  return out.sort((a, b) => a.bucket - b.bucket || a.rank - b.rank || (a.due ?? "9999").localeCompare(b.due ?? "9999") || a.key.localeCompare(b.key));
}

/** 다음 확인: 오늘 이후 가장 가까운 날짜 하나. */
export function nextCheck(x: { loans: LoanView[]; refunds: RefundCheck[]; week: { title: string; date: string; pass_id?: string | null }[]; today: string; passes?: Pass[] }): { date: string; what: string } | null {
  const passes = x.passes ?? [];
  const tagged = (d: { title: string; pass_id?: string | null }) => { const p = passes.find((q) => q.pass_id === d.pass_id), t = p ? passTag(p, passes) : ""; return t ? `${d.title} (${t})` : d.title; };
  const all = [
    ...x.loans.filter((v) => v.loan.due_on && !["completed", "cancelled"].includes(v.loan.status)).map((v) => ({ date: v.loan.due_on!, what: `${v.loan.counterparty_ref} 상환일` })),
    ...x.refunds.filter((r) => ["waiting", "partial"].includes(r.status)).map((r) => ({ date: r.expected_refund_on, what: "환불 예정일" })),
    ...x.week.map((d) => ({ date: d.date.slice(0, 10), what: tagged(d) })),
  ].filter((d) => d.date >= x.today).sort((a, b) => a.date.localeCompare(b.date));
  if (!all[0]) return null;
  // 같은 날 할 일이 여러 개면 하나만 보여 주고 나머지는 '외 N건'으로 알려요.
  const more = all.filter((d) => d.date === all[0].date).length - 1;
  return more > 0 ? { date: all[0].date, what: `${all[0].what} 외 ${more}건` } : all[0];
}
