/**
 * v4.1 나머지 19개 화면의 결정형 도우미 — 화면 렌더와 테스트가 같은 함수를 쓴다.
 * 숫자를 지어내지 않도록, 계산은 여기서 저장된 값·날짜 문자열만으로 끝낸다.
 */
import type { BillingSubscription, FamilyScope } from "./v2-api.ts";

/* ── 가족 공유: 동의한 항목만 공유 (백엔드 ALLOWED_SCOPES 화이트리스트와 1:1) ── */

export type ScopeOption = { scope: FamilyScope; label: string; hint: string; defaultOn: boolean };

export const FAMILY_SCOPE_OPTIONS: ScopeOption[] = [
  { scope: "expires_on", label: "만료일", hint: "언제까지 쓸 수 있는지", defaultOn: true },
  { scope: "remaining_sessions", label: "남은 횟수", hint: "지금 몇 번 남았는지", defaultOn: true },
  { scope: "product_name", label: "이용권 이름", hint: "예: 필라테스 40회권", defaultOn: true },
  { scope: "business_name", label: "업체 이름", hint: "가게·지점 이름", defaultOn: true },
  { scope: "used_sessions", label: "사용한 횟수", hint: "지금까지 쓴 횟수", defaultOn: false },
  { scope: "last_used_on", label: "마지막 이용일", hint: "최근에 간 날", defaultOn: false },
];

export const FAMILY_DEFAULT_SCOPES: FamilyScope[] = FAMILY_SCOPE_OPTIONS.filter((o) => o.defaultOn).map((o) => o.scope);

/** 절대 공유하지 않는 것 — 백엔드 NEVER_SHARED와 같은 안내. 토글로도 켤 수 없다. */
export const FAMILY_NEVER_SHARED = ["결제 금액", "카드·계좌", "증빙·요청서", "차용 기록"];

export const scopeLabel = (scope: FamilyScope): string =>
  FAMILY_SCOPE_OPTIONS.find((o) => o.scope === scope)?.label ?? scope;

/** 순서를 FAMILY_SCOPE_OPTIONS 기준으로 고정해 같은 선택이면 같은 목록이 되게 한다. */
export function toggleScope(scopes: FamilyScope[], scope: FamilyScope): FamilyScope[] {
  const next = scopes.includes(scope) ? scopes.filter((s) => s !== scope) : [...scopes, scope];
  return FAMILY_SCOPE_OPTIONS.map((o) => o.scope).filter((s) => next.includes(s));
}

export function canShare(scopes: FamilyScope[]): boolean {
  return scopes.length > 0;
}

export const permissionLabel = (p: "read_only" | "read_usage"): string =>
  p === "read_usage" ? "사용 기록까지 기재" : "읽기만";

/* ── 휴회·연장: 만료일 더하기 (UTC 날짜 연산으로 시간대 흔들림 없이) ── */

export const PAUSE_PRESETS: { days: number; label: string }[] = [
  { days: 14, label: "2주" },
  { days: 28, label: "4주" },
  { days: 56, label: "8주" },
];

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export function isValidIsoDate(value: string | null | undefined): value is string {
  if (!value || !DATE_RE.test(value)) return false;
  const [y, m, d] = value.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
}

/** YYYY-MM-DD에 days를 더한 날짜. 날짜가 없거나 형식이 틀리면 null(지어내지 않음). */
export function addDaysToDate(iso: string | null | undefined, days: number): string | null {
  if (!isValidIsoDate(iso) || !Number.isInteger(days)) return null;
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + days));
  const yy = dt.getUTCFullYear();
  const mm = String(dt.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(dt.getUTCDate()).padStart(2, "0");
  return `${yy}-${mm}-${dd}`;
}

/** 휴회 기간만큼 만료일을 미룬 새 날짜. 1~365일 정수만 허용한다. */
export function pausedExpiry(currentExpiresOn: string | null | undefined, days: number): string | null {
  if (!Number.isInteger(days) || days < 1 || days > 365) return null;
  return addDaysToDate(currentExpiresOn, days);
}

/* ── 장터 찜: 이 기기에만 저장하는 목록 ── */

export const SAVED_LISTING_KEY = "ttedon.market.saved.v1";
const ID_RE = /^[A-Za-z0-9._:-]{1,120}$/;

export function parseSavedIds(raw: string | null | undefined): string[] {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return [...new Set(parsed.filter((v): v is string => typeof v === "string" && ID_RE.test(v)))];
  } catch {
    return [];
  }
}

export function toggleSavedId(ids: string[], id: string): string[] {
  if (!ID_RE.test(id)) return ids;
  return ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
}

export const serializeSavedIds = (ids: string[]): string => JSON.stringify(ids);

/* ── 구독: 지금 쓰는 구독 고르기 ── */

export function pickCurrentSubscription(subs: BillingSubscription[]): BillingSubscription | null {
  const active = subs.filter((s) => s.status === "active");
  if (active.length) return active[active.length - 1];
  return null;
}

export const subscriptionStatusLabel = (status: string): string =>
  status === "active" ? "이용 중" : status === "cancelled" ? "해지됨(기간까지 이용)" : status;

export const paymentStatusLabel = (p: { status_label?: string | null; status: string }): string =>
  p.status_label || ({ pending: "결제 대기", paid: "결제 완료", failed: "결제 실패", cancelled: "취소됨", partially_refunded: "일부 환불", refunded: "환불 완료" }[p.status] ?? p.status);

/* ── 맡긴 일 성과 영수증: 저장된 기록만 센다 ── */

export type GoalLike = {
  status: string;
  title: string;
  created_at?: string | null;
  updated_at?: string | null;
  completed_at?: string | null;
  plan_version?: number;
  progress?: { done?: number; total?: number };
  approval?: { draft_ids?: string[]; approved_draft_ids?: string[] };
  history?: unknown[];
  replan_reasons?: unknown[];
  steps?: { status: string; tools?: string[]; evidence?: { tool?: string; ok?: boolean }[] }[];
};

export type GoalReceiptNumbers = {
  stepsDone: number;
  stepsTotal: number;
  toolsUsed: number;
  toolsOk: number;
  toolsFailed: number;
  draftsPrepared: number;
  draftsApproved: number;
  historyCount: number;
  replans: number;
  finished: boolean;
};

export function goalReceiptNumbers(goal: GoalLike): GoalReceiptNumbers {
  const steps = Array.isArray(goal.steps) ? goal.steps : [];
  const stepsDone = steps.filter((s) => s.status === "done").length;
  let toolsUsed = 0;
  let toolsOk = 0;
  let toolsFailed = 0;
  for (const step of steps) {
    const ev = Array.isArray(step.evidence) ? step.evidence : [];
    toolsUsed += ev.length;
    toolsOk += ev.filter((e) => e.ok === true).length;
    toolsFailed += ev.filter((e) => e.ok === false).length;
  }
  const draftsPrepared = Array.isArray(goal.approval?.draft_ids) ? goal.approval!.draft_ids!.length : 0;
  const draftsApproved = Array.isArray(goal.approval?.approved_draft_ids) ? goal.approval!.approved_draft_ids!.length : 0;
  return {
    stepsDone,
    stepsTotal: steps.length || goal.progress?.total || 0,
    toolsUsed,
    toolsOk,
    toolsFailed,
    draftsPrepared,
    draftsApproved,
    historyCount: Array.isArray(goal.history) ? goal.history.length : 0,
    replans: Array.isArray(goal.replan_reasons) ? goal.replan_reasons.length : 0,
    finished: goal.status === "completed",
  };
}
