import type { Case, Draft, OutboxItem, Pass, Record as ProcessingRecord } from "./types.ts";
import type {
  EvidenceBundle,
  EvidenceSearchResult,
  HybridBalance,
  HybridSummary,
  PauseResult,
  PauseState,
  VendorCompare,
} from "./pass-tools.ts";
import type { PlaceSearch } from "./places.ts";
import type { PushStatusResponse, PushSubscriptionApi, PushSubscriptionJson } from "./push.ts";

export const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
export type Failure = { error?: string; detail?: unknown; current_version?: number; latest?: unknown; draft?: Draft; new_case_id?: string | null;
  new_draft_id?: string | null; missing_info?: string[]; retry_after_s?: number; words?: string[]; info_issues?: string[];
  /** 409 stale일 때 마지막 확인 뒤에 바뀐 것 (#106). 화면에 그대로 보여 줘요. */
  reverify_issues?: string[]; citation_issues?: string[]; expires_at?: string };
export class ApiError extends Error {
  status: number;
  data: Failure;
  constructor(status: number, data: Failure) {
    super(`API ${status}`);
    this.status = status;
    this.data = data;
  }
}
// Only share session creation, never a caller's abort signal or a write.
let session: Promise<void> | undefined;
async function startSession() {
  const res = await fetch(`${API_BASE}/api/session`, {
    method: "POST", credentials: "include", cache: "no-store", signal: AbortSignal.timeout(15000),
  });
  if (!res.ok) throw new ApiError(res.status, {});
}
export function ensureSession() {
  return session ??= startSession().catch((error) => { session = undefined; throw error; });
}
export async function deleteSession() {
  if (session) await session;
  const res = await fetch(`${API_BASE}/api/session`, {
    method: "DELETE", credentials: "include", cache: "no-store", signal: AbortSignal.timeout(15000),
  });
  if (!res.ok) throw new ApiError(res.status, {});
  session = undefined;
}
/** 로그인한 계정과 연결된 모든 데이터를 서버에서 지워요 (DELETE /api/account). 되돌릴 수 없어요.
 *  게스트는 대상이 아니며(401 login_required), 그때는 deleteSession()을 써요. */
export type AccountDeleted = { deleted: boolean; user_id?: string; sessions?: number; oauth_accounts?: number; revoke_attempted?: boolean; tokens_revoked?: boolean };
export async function deleteAccount(): Promise<AccountDeleted> {
  if (session) await session;
  const res = await fetch(`${API_BASE}/api/account`, {
    method: "DELETE", credentials: "include", cache: "no-store", signal: AbortSignal.timeout(15000),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data);
  session = undefined;
  return data as AccountDeleted;
}
export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  await ensureSession();
  init.signal?.throwIfAborted();
  // multipart(FormData)는 브라우저가 경계값을 붙이도록 Content-Type을 비워 둬요.
  const json = typeof init.body === "string";
  const response = await fetch(`${API_BASE}${path}`, { ...init, credentials: "include", cache: "no-store",
    headers: { ...(json ? { "Content-Type": "application/json" } : {}), ...init.headers } });
  if (response.status === 401) {
    session = undefined;
    // Old drafts must not be replayed into a new session.
    if (typeof window !== "undefined") window.dispatchEvent(new Event("session-expired"));
    throw new ApiError(401, {});
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, data);
  return data as T;
}
export async function getCase(id: string, signal?: AbortSignal): Promise<Case | null> {
  const result = await request<Case | { status: "running" }>(`/api/cases/${encodeURIComponent(id)}`, { signal });
  return "status" in result && result.status === "running" ? null : result as Case;
}
export const api = {
  passes: (signal?: AbortSignal) => request<Pass[]>("/api/passes", { signal }),
  records: (signal?: AbortSignal) => request<ProcessingRecord[]>("/api/records", { signal }),
  /** 승인 기간(24시간)이 지난 요청서를 지금 자료로 다시 확인해 새 요청서로 받아요. */
  reverify: (id: string) => request<Draft>(`/api/drafts/${encodeURIComponent(id)}/reverify`, { method: "POST" }),
  outbox: (signal?: AbortSignal) => request<OutboxItem[]>("/api/outbox", { signal }),
  drafts: (id: string, signal?: AbortSignal) => request<Draft[]>(`/api/cases/${encodeURIComponent(id)}/drafts`, { signal }),
  draft: (id: string) => request<Draft>(`/api/drafts/${encodeURIComponent(id)}`),
  // source_trust를 비우면 서버가 커뮤니티 출처로 보고 HOLD(missing_notice_source)로 둔다.
  notice: (pass_id: string, body: string, corrects_notice_id?: string, source_trust?: "official" | "sms" | "community") =>
    request<{ case_id: string; notice_id: string }>("/api/notices", { method: "POST",
      body: JSON.stringify({ pass_id, body, channel: "manual", ...(source_trust ? { source_trust } : {}), ...(corrects_notice_id ? { corrects_notice_id } : {}) }) }),
  edit: (id: string, body: string) => request<Draft>(`/api/drafts/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify({ body }) }),
  act: (id: string, action: "approve" | "reject") => request<Draft>(`/api/drafts/${encodeURIComponent(id)}/${action}`, { method: "POST" }),
};
// v1.5 화면용 (알림함 G3 · 빌려준 돈 S10–S15 · 이름 O1). 응답 모양은 backend/app/api 의 각 파일 그대로.
export type Notification = { notification_id: string; code: string; kind: "action" | "confirm" | "info"; title: string; body: string;
  target: NotificationTarget; created_at: string; read: boolean;
  priority?: string | null; classification?: "risk" | "general" | null; action_label?: string; route?: string | null };
export type NotificationTarget = { type: "case"; case_id: string; pass_id: string } | { type: "loan"; loan_id: string; case_id: string }
  | { type: "refund"; case_id: string; pass_id: string; expected_refund_on?: string } | { type: "pass"; pass_id: string } | { type: string; [key: string]: unknown };
export type Loan = { loan_id: string; role: "lender" | "borrower"; counterparty_ref: string; principal: number | null; due_on: string | null;
  interest: { kind: string; annual_rate_pct: number | null; basis_ref: string | null }; installment_count?: number | null; funded_status: string; terms_version: number;
  repayment_version: number; status: string; repayments: { repayment_id: string; amount: number; on: string; evidence_ref: string; status?: string;
    principal_applied?: number | null; interest_applied?: number | null; installment_no?: number | null }[] };
export type LoanInstallmentRow = { installment_no: number; due_on: string; principal: number; interest: number | null; total: number | null;
  remaining_principal_after: number; status: "paid" | "unpaid"; repayment_id: string | null };
export type LoanInstallmentPlan = { loan_id: string | null; as_of: string; status: "ok" | "interest_unknown"; interest_kind: string;
  annual_rate_pct: number | null; installment_count: number; principal: number; rows: LoanInstallmentRow[];
  total_interest: number | null; total_amount: number | null; paid_count: number; paid_principal: number; remaining_principal: number;
  basis: { principal_split: string; due_dates: string; interest_formula: string | null }; note: string };
export type LoanCase = { case: { case_id: string; decision: "ACTION" | "HOLD" | "SILENT"; reasons: string[]; summary: string; checklist: string[]; created_at: string; artifact_ids?: string[] }; meta: { kind: string; invalidated: boolean; event_id?: string; recommendation?: string | null; extracted?: { intent: string; proposed_due_on?: string } } };
export type LoanArtifact = { artifact_id: string; case_id: string; kind: string; title: string; body: string; status: string; version: number };
export type LoanView = { loan: Loan; balance: number | null; repayment_snapshot: { version: number; hash: string };
  preference: { reminder: "d3" | "d0" | "off" | null; tone: string | null; goal?: "deadline_matters" | "flexible" | null; version: number }; cases?: LoanCase[];
  deadline_declined?: boolean; case?: LoanCase;
  /** 이자 총액과 남은 이자. 아직 정하지 않았으면 null이에요. */
  interest_total?: number | null; interest_remaining?: number | null;
  /** 사용자가 고른 관계. 고르지 않았으면 null이에요. */
  relation_label?: string | null;
  repayment_progress?: { principal: number | null; confirmed_received_amount: number; confirmed_principal_paid: number; pending_amount: number; balance: number | null; progress_pct: number | null; next_check_on: string | null } };
export type Profile = { display_name: string | null; profile_version: number };
export const v15 = {
  cases: (signal?: AbortSignal) => request<Case[]>("/api/cases", { signal }),
  notifications: (signal?: AbortSignal) => request<{ items: Notification[]; unread: number }>("/api/notifications", { signal }),
  read: (id: string) => request<{ read: boolean }>(`/api/notifications/${encodeURIComponent(id)}/read`, { method: "POST" }),
  loans: (signal?: AbortSignal) => request<LoanView[]>("/api/loans", { signal }),
  readLoanCapture: (file: File, consentExternal: boolean) => { const form = new FormData(); form.append("file", file); if (consentExternal) form.append("consent_external", "true");
    return request<{ text: string; saved: boolean }>("/api/loans/read-capture", { method: "POST", body: form }); },
  loan: (id: string, signal?: AbortSignal) => request<LoanView>(`/api/loans/${encodeURIComponent(id)}`, { signal }),
  createLoan: (body: { counterparty_ref: string; principal?: number; due_on?: string; interest_kind?: "none_explicit" | "agreed" | "unknown"; interest_basis?: string; annual_rate_pct?: number | null; installment_count?: number | null; funded?: boolean }) =>
    request<LoanView>("/api/loans", { method: "POST", body: JSON.stringify(body) }),
  // 저장한 약정 조건 수정(F05-02). 화면이 읽은 terms_version을 그대로 보낸다(다르면 409 stale)
  updateLoanTerms: (id: string, patch: Record<string, unknown> & { expected_terms_version: number }) =>
    request<LoanView & { case?: LoanCase }>(`/api/loans/${encodeURIComponent(id)}/terms`, { method: "PATCH", body: JSON.stringify(patch) }),
  // 분할 상환 미리보기·저장된 계획(F05-03)
  installmentPlanPreview: (body: { principal: number; due_on: string; interest_kind: "none_explicit" | "agreed" | "unknown"; interest_basis?: string; annual_rate_pct?: number | null; installment_count: number }) =>
    request<LoanInstallmentPlan>("/api/loans/installment-plan", { method: "POST", body: JSON.stringify(body) }),
  setInterestTotal: (id: string, amount: number, expected_terms_version: number) =>
    request<LoanView>(`/api/loans/${encodeURIComponent(id)}/interest-total`, { method: "PUT", body: JSON.stringify({ amount, expected_terms_version }) }),
  loanInstallmentPlan: (id: string, signal?: AbortSignal) =>
    request<LoanInstallmentPlan>(`/api/loans/${encodeURIComponent(id)}/installment-plan`, { signal }),
  repay: (id: string, body: { amount: number; on: string; evidence_ref: string; principal_applied?: number; interest_applied?: number; installment_no?: number }) =>
    request<LoanView>(`/api/loans/${encodeURIComponent(id)}/repayments`, { method: "POST", body: JSON.stringify(body) }),
  // 양측 확인: 화면이 본 상환 버전·해시를 그대로 보내요. 다르면 서버가 확인으로 세지 않아요 (S13).
  confirmLoan: (id: string, actor_role: "owner" | "counterparty", snap: { version: number; hash: string }) =>
    request<LoanView & { case?: LoanCase }>(`/api/loans/${encodeURIComponent(id)}/confirmations`, { method: "POST", body: JSON.stringify({ actor_role, target_version: snap.version, target_hash: snap.hash }) }),
  revokeRepayment: (id: string, repayment_id: string) => request<LoanView>(`/api/loans/${encodeURIComponent(id)}/repayments/${encodeURIComponent(repayment_id)}/revoke`, { method: "POST" }),
  // expected_version: 화면이 읽은 선호 버전. 그새 다른 화면이 바꿨으면 409 version_conflict (UI-02)
  preference: (id: string, reminder: "d3" | "d0" | "off", tone?: string | null, expected_version?: number) =>
    request<LoanView["preference"]>(`/api/loans/${encodeURIComponent(id)}/preference`, { method: "PUT", body: JSON.stringify({ reminder, ...(tone ? { tone } : {}), ...(expected_version !== undefined ? { expected_version } : {}) }) }),
  loanMessage: (id: string, text: string, corrects_event_id?: string) =>
    request<LoanCase>(`/api/loans/${encodeURIComponent(id)}/messages`, { method: "POST", body: JSON.stringify({ text, occurred_at: new Date().toISOString(), ...(corrects_event_id ? { corrects_event_id } : {}) }) }),
  // tone을 빼고 보내면 서버가 말투를 지운다 — 화면은 지금 말투를 같이 보낸다
  loanGoal: (id: string, reminder: "d3" | "d0" | "off" | null, goal: "deadline_matters" | "flexible" | null, expected_version?: number, tone?: string | null) =>
    request<LoanView["preference"]>(`/api/loans/${encodeURIComponent(id)}/preference`, { method: "PUT", body: JSON.stringify({ reminder, goal, ...(tone ? { tone } : {}), ...(expected_version !== undefined ? { expected_version } : {}) }) }),
  loanArtifact: (id: string, signal?: AbortSignal) => request<LoanArtifact>(`/api/loan-artifacts/${encodeURIComponent(id)}`, { signal }),
  loanArtifactAct: (id: string, act: "approve" | "decline") => request<unknown>(`/api/loan-artifacts/${encodeURIComponent(id)}/${act}`, { method: "POST" }),
  profile: (signal?: AbortSignal) => request<Profile>("/api/profile", { signal }),
  saveProfile: (display_name: string | null, expected_version: number) =>
    request<Profile>("/api/profile", { method: "PATCH", body: JSON.stringify({ display_name, expected_version }) }),
};
export function errorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "서버에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.";
  if (error.status === 401) return "세션이 끝났어요. 홈에서 다시 시작해 주세요.";
  if (error.status === 403) return "이 자료를 볼 권한이 없어요. 홈에서 다시 시작해 주세요.";
  const messages: { [key: string]: string } = {
    invalid_body: "요청서 본문을 1~5,000자로 입력해 주세요.",
    stale: "내용이 바뀌었어요. 최신 내용을 확인해 주세요.",
    busy: "처리 중이에요. 새 소식 확인이 끝나면 다시 시도해 주세요.",
    incomplete: "확인할 자료가 남아 있어 저장할 수 없어요.",
    rejected: "이미 거절한 요청서예요.", already_sent: "이미 모의 보낸 편지함에 저장된 요청서예요.",
    not_editable: "이 요청서는 수정할 수 없어요.", banned_words: "쓸 수 없는 문구가 있어요. 요청서 문구를 다시 확인해 주세요.",
    invalid_terms: "금액·날짜를 다시 확인해 주세요.", invalid_repayment: "받은 금액과 날짜, 증빙 위치를 확인해 주세요.",
    invalid_installment_no: "분할 회차 번호를 다시 확인해 주세요.", duplicate_installment: "이미 기록한 회차예요. 다른 회차를 골라 주세요.",
    no_installment_plan: "분할 상환으로 정하지 않은 약속이에요.", invalid_duplicate_check: "업종·기간을 다시 확인해 주세요.",
    already_revoked: "이미 취소한 기록이에요.", nothing_to_confirm: "확인할 상환 기록이 아직 없어요.", overpaid: "남은 금액보다 많아요. 금액을 다시 확인해 주세요.",
    not_active: "진행 중인 약속에만 기록할 수 있어요.", invalid_name: "이름은 1~20자로 적어 주세요.",
    // v1.5 Wave 1~4 화면 (기억·설정·환불 확인·등록·대화)
    invalid_quiet_hours: "조용한 시간을 확인해 주세요. 시작과 끝은 같을 수 없어요.",
    invalid_daily_limit: "하루 알림 수는 0~10 사이로 골라 주세요.",
    invalid_memory: "기억 내용을 다시 확인해 주세요.", invalid_until: "미룰 시각을 다시 골라 주세요.",
    not_refund_case: "요청서를 준비한 사건에만 환불 예정일을 적을 수 있어요.",
    already_resolved: "이미 다 받았다고 기록한 약속이에요.", superseded: "정정 공지로 새 사건이 생겼어요. 최신 사건에서 확인해 주세요.",
    already_answered: "이미 답한 확인이에요.", invalid_route: "이 사건에 없는 요청 경로예요.",
    not_due: "아직 예정일이 지나지 않았어요. 예정일이 지나면 여쭤볼게요.", no_refund_plan: "환불 예정일을 먼저 적어 주세요.",
    invalid_amount: "받은 금액이 남은 금액보다 클 수 없어요.", no_sent_draft: "모의 보낸 편지함에 저장한 요청서가 없어요. 준비된 요청서를 먼저 확인하고 보내 주세요.",
    pending_draft: "다시 준비한 요청서가 이미 있어요. 사건 화면에서 확인해 주세요.",
    pass_exists: "같은 이용권이 이미 있어요.", invalid_pass: "이용권 정보를 다시 확인해 주세요.",
    missing_fields: "비어 있거나 잘못된 항목을 채워 주세요.", invalid_usage: "사용 횟수를 다시 확인해 주세요.",
    empty_file: "빈 파일이에요. 다른 파일을 골라 주세요.", file_too_large: "파일이 너무 커요. 10MB 이하로 골라 주세요.",
    unsupported_file_type: "JPG·PNG·WEBP·PDF 파일만 읽을 수 있어요.",
    invalid_message: "메시지를 1~2,000자로 적어 주세요.",
    request_budget_exceeded: "이번 시간에 대화를 많이 했어요. 잠시 쉬었다가 다시 물어봐 주세요.",
    token_budget_exceeded: "이번 시간에 대화를 많이 했어요. 잠시 쉬었다가 다시 물어봐 주세요.",
    tts_failed: "음성을 만들지 못했어요. 글로 먼저 읽어 주세요.", audio_disabled: "지금은 음성을 만들 수 없어요.",
    stt_failed: "음성을 글자로 바꾸지 못했어요. 다시 말하거나 글로 입력해 주세요.",
    voice_not_configured: "음성 기능이 아직 설정되지 않았어요. 글로 입력해 주세요.",
    voice_budget_exceeded: "음성은 한 시간에 정해진 횟수까지만 쓸 수 있어요. 잠시 뒤 다시 해 주세요.",
    version_conflict: "다른 화면에서 설정이 먼저 바뀌었어요. 새로 고친 뒤 다시 골라 주세요.",
    not_connected: "연결 안 된 서비스예요.", unknown_provider: "모르는 연결 서비스예요.",
    // v15 핵심 기능 UI 연결 (증빙·예방·답변 확인)
    untrusted_source: "출처가 확인되지 않은 답변은 계획에 반영할 수 없어요. 공식 메일이거나 내가 직접 받은 답장인지 확인해 주세요.",
    needs_manual_check: "답변만으로는 알 수 없어요. 금액과 날짜를 직접 확인해 주세요.",
    date_required: "새 기한 날짜가 답변에서 확인되지 않았어요. 새 날짜를 정해 주세요.",
    no_candidate: "연결할 이용권 후보가 없어요. 이 이용권이 맞는지 확인해 주세요.",
    empty_evidence: "증빙 내용을 한 가지 이상 적어 주세요.",
    pass_not_found: "이용권을 찾지 못했어요.", evidence_not_found: "증빙을 찾지 못했어요.", reply_not_found: "답변 기록을 찾지 못했어요.",
    // PRD 129 Track A (복합 이용권 · 휴회·연장 · 업체 비교 · 증빙 검색·묶음)
    pause_overlap: "이미 기록한 휴회 기간과 겹쳐요. 날짜를 바꿔 주세요.", pause_not_active: "이미 끝난 휴회예요.", pause_after_expiry: "이용권이 끝난 뒤에 시작하는 휴회는 기록할 수 없어요. 시작일을 확인해 주세요.",
    expires_on_required: "만료일이 적혀 있어야 휴회·연장을 기록할 수 있어요.", period_required: "휴회 기간을 골라 주세요.",
    period_mismatch: "적어 주신 기간과 날짜가 달라요.",
    // invalid_period는 휴회·연장(passes/pauses.py)과 중복 구매 만료일(passes/duplicate.py)이 함께 쓰는 코드라 두 경우를 모두 안내해요.
    invalid_period: "기간을 다시 확인해 주세요. 만료일이 시작일보다 빠르거나 휴회·연장 기간이 올바르지 않아요.",
    days_required: "연장할 날수를 골라 주세요.", mixed_industries: "같은 업종 업체끼리만 비교할 수 있어요.",
    industry_required: "비교할 업종을 골라 주세요.", vendor_not_found: "업체를 찾지 못했어요.",
    query_required: "찾을 키워드를 입력해 주세요.", query_too_long: "키워드는 200자까지 입력할 수 있어요.",
    too_many_keywords: "키워드는 한 번에 8개까지 찾을 수 있어요.", scope_required: "묶을 범위를 골라 주세요.",
    bundle_not_found: "증빙 묶음을 찾지 못했어요.", case_not_found: "사건을 찾지 못했어요.",
    too_many_items: "한 묶음에는 증빙을 100개까지 넣을 수 있어요.",
    thread_already_linked: "이 대화는 다른 사건·맡긴 일에 이미 연결돼 있어요.",
  };
  if (error.data.error && messages[error.data.error]) return messages[error.data.error];
  if (error.status === 429 || error.status === 503) return "지금은 새로 시작하기 어려워요. 잠시 후 다시 시도해 주세요.";
  if (error.status === 422) return "입력한 값을 다시 확인해 주세요.";
  return error.status === 404 ? "요청한 자료를 찾지 못했어요." : "자료를 불러오지 못했어요. 다시 시도해 주세요.";
}

// ── v1.5 남은 화면 (기억 M1·M2 · 알림 설정 G1 · H9 환불 확인 · 등록 A2 · 대화 V3 · 계정 · 주간 브리핑) ──
// 응답 모양은 backend/app/api/{memory,personal,notifications,refunds,passes,voice,auth,connectors,briefings}.py 그대로.
export type Memory = { memory_id: string; tier: "M1" | "M2"; scope: "global" | "pass"; pass_id: string | null; kind: string; content: string;
  confirmed_at: string | null; created_at: string; updated_at: string; source: string | null; active_for_judgment: boolean };
export type MemoryInput = { scope: "global" | "pass"; pass_id?: string; kind: string; content: string; confirmed?: boolean };
export type Tone = "warm" | "plain" | "coordinating";
export type QuietHours = { enabled: boolean; start: string; end: string };
export type PersonalProfile = { profile_version: number; display_name: string | null; default_tone: Tone | null;
  quiet_hours: QuietHours; daily_notification_limit: number; updated_at: string };
export type ProfilePatch = { display_name?: string | null; default_tone?: Tone | null; quiet_hours?: QuietHours; daily_notification_limit?: number };
export type NotificationSettings = { quiet_hours: QuietHours; daily_notification_limit: number; profile_version: number;
  effective: { quiet_hours: QuietHours; daily_notification_limit: number; overrides: { [id: string]: { source: string } } } };
export type Snooze = { notification_id: string; reason: string; defer_until: string; queued: boolean; duplicate: boolean };
export type RefundStatus = "waiting" | "received" | "partial" | "not_received" | "later" | "superseded";
export type RefundStep = { step: number; kind: string; code: string; title: string; detail: string; action: string; available: boolean };
export type RefundHistory = { response: "received" | "partial" | "not_received" | "later"; at: string; expected_refund_on: string | null;
  // 회차별: 이 응답에서 받은 금액 / 이 응답 뒤 남은 금액 / 이 응답까지 받은 누적 금액
  received_amount: number | null; remaining_amount: number | null; received_total?: number | null; snooze_until: string | null };
export type RefundCheck = { case_id: string; pass_id: string; expected_refund_on: string; route: string; status: RefundStatus;
  checked_event_id: string | null; checked_at: string | null; responded_at: string | null; next_steps: string[]; next_steps_detail: RefundStep[];
  installment_dispute: { months: number; paid_count: number; remaining_count: number; remaining_amount: number | null; next_billing_on: string | null } | null;
  // #68 계약: expected_refund_amount=최초 예상액(새 예정일에도 유지) · received_amount=누적 수령액 · remaining_amount=최초−누적
  expected_refund_amount: number | null; received_amount: number | null; remaining_amount: number | null; snooze_until: string | null; history: RefundHistory[];
  /** UI API 계약 V15 §1.1.1: 서버가 계산한 진행률·다음 확인일. 모르면 null */
  progress_pct?: number | null; next_check_on?: string | null };
export type RefundReply = "received" | "partial" | "not_received" | "later";
export type PassDraft = { business?: { name?: string; branch?: string | null }; contract?: { product_name?: string; total_sessions?: number | null; price?: number | null; signed_on?: string; expires_on?: string | null };
  payment?: { method?: Pass["payment"]["method"]; amount?: number; paid_on?: string; installment?: { months: number; paid_count: number; next_billing_on?: string | null } | null }; usage?: { used_sessions?: number | null } };
export type IntakePageLine = { text: string; bbox: number[] | null; confidence?: number | null; char_start?: number | null; char_end?: number | null };
export type IntakePage = { page: number; text: string; source?: string; ocr_status?: string | null; engine?: string | null;
  width?: number | null; height?: number | null; lines?: IntakePageLine[] };
export type IntakeFieldMeta = { present: boolean; uncertain: boolean; reason: string | null; confidence: number | null; source: string;
  page: number | null; char_start: number | null; char_end: number | null; bbox: number[] | null };
export type IntakeFieldEvidence = { field: string; value: unknown; page: number; char_start: number; char_end: number; matched_text: string;
  bbox: number[] | null; page_width: number | null; page_height: number | null; confidence: number | null };
export type IntakeQuality = { status?: string; applied?: string[]; exif_rotated?: boolean; resized?: boolean; blur_score?: number; is_blurry?: boolean;
  possibly_cropped?: boolean; retake_recommended?: boolean; warnings?: string[]; processed_size?: number[]; note?: string };
export type Intake = { intake_id: string; status: string; filename: string; parser: string; draft: PassDraft; missing_fields: string[]; warnings: string[]; text_preview: string;
  pages?: IntakePage[]; page_count?: number | null; page_source?: string; clauses?: { clause_id: string; title: string; text: string; page: number | null; page_known: boolean; bbox?: number[] | null }[];
  source_text_masked?: string | null; privacy?: { masked: number; kinds?: string[]; source_stored?: boolean } | null;
  ocr?: { charged: boolean; day_limit: number; month_limit: number; external?: boolean; consent_external?: boolean; engine?: string; model?: string | null; status?: string; measured?: boolean; real_ocr?: boolean } | null;
  ocr_status?: string | null; ocr_engine?: string | null; ocr_measured?: boolean; quality?: IntakeQuality | null; quality_warnings?: string[];
  field_meta?: { [path: string]: IntakeFieldMeta } | null; field_evidence?: IntakeFieldEvidence[] | null; editable?: boolean };
export type OcrCapability = { ocr_engine_setting: string; parser: string; engine: string; external: boolean; paid: boolean; model: string | null;
  vision: { model: string; key_configured: boolean; status: string; verified: boolean; live_call: boolean; note: string };
  paddleocr: { installed: boolean; license: string; lang: string; solution: string; external: boolean };
  rule_stub: { available: boolean; is_real_ocr: boolean; note: string }; consent_required_for_external: boolean;
  privacy: { external_payload: string; consent_gate: boolean; mask_before_store: boolean; store_original_file: boolean };
  limits: { daily: number; monthly: number; cost_per_call_usd: number } };
export type OcrRecord = { pass_id: string; has_record: boolean; page_count: number | null; page_source: string; pages: IntakePage[];
  clauses: { clause_id: string; title: string; text: string; page: number | null; page_known: boolean; bbox?: number[] | null }[];
  field_evidence: IntakeFieldEvidence[]; field_meta: { [path: string]: IntakeFieldMeta }; quality: IntakeQuality | null;
  ocr: { status?: string; engine?: string; measured?: boolean; verified?: boolean; model?: string | null } | null;
  edits: { field: string; before: unknown; after: unknown; at?: string; via?: string }[]; revisions: { at: string; via?: string; edits: { field: string; before: unknown; after: unknown }[] }[];
  source_text_masked?: string | null; privacy?: Record<string, unknown> };
export type OcrStatusSource = { parser?: string; ocr_status?: string | null; ocr_engine?: string | null; ocr_measured?: boolean; ocr?: { status?: string; measured?: boolean; engine?: string; external?: boolean } | null };
/** OCR 상태·불확실 필드 도우미는 lib/ocr-compare.ts 에서 내보낸다. */
export type PendingConfirmation = { confirmation_id: string; action: string; summary: string; requires_confirmation: boolean; status: string; expires_at: string };
export type AgentReply = { reply: string; intent: string; pending_confirmation: PendingConfirmation | null; blocked: { reason: string; detail: string } | null;
  data?: Record<string, unknown>; tool_calls?: { tool: string; ok: boolean; count?: number | null }[];
  budget: { requests_used: number; requests_limit: number } };
export type VoiceTranscription = { transcript: string; duration_s: number; provider: string; format: string; warning: string | null };
export type VoiceBriefing = { script: string; provider: string; audio_content_type: string | null; audio_base64: string | null; item_count: number; warning: string | null };
export type GoalStep = { step_id: string; kind: string; title: string; status: "pending" | "running" | "done" | "waiting_approval" | "waiting_external" | "blocked" | "failed" | "skipped" | "cancelled";
  tools: string[]; evidence: { tool: string; ok: boolean; error?: string }[]; result: Record<string, unknown>; attempts: number; error: string | null; started_at: string | null; finished_at: string | null };
export type Goal = { goal_id: string; kind: string; title: string; pass_id: string; case_ids: string[]; status: string; plan_version: number; steps: GoalStep[];
  replan_reasons: { at: string; version: number; reason: string }[]; approval: { draft_ids: string[]; plan_version: number | null; approved_draft_ids: string[] };
  next_check_on: string | null; planner: { kind: string; model_calls: number }; created_at: string; updated_at: string; completed_at: string | null;
  history: { at: string; message: string; step?: string }[]; progress: { done: number; total: number; current: string | null }; needs_approval: boolean; version?: number; needs_user_confirmation?: boolean;
  next_action?: { kind: "approve_draft" | "resolve_blocker" | "resume"; label: string; href: string; step_id?: string } | null; plan_history?: { version: number; steps: [string, string][] }[] };
export type VoiceOption = { voice_id: string; label: string; description: string };
export type VoicePrefs = { voice: string; proactive_voice: boolean; privacy: "summary" | "full"; version: number; voices: VoiceOption[]; styles: string[] };
export type VoicePrefsPatch = Partial<Pick<VoicePrefs, "voice" | "proactive_voice" | "privacy">>;
export type VoicePreview = { voice: string; script: string; provider: string; audio_content_type: string | null; audio_base64: string | null; warning: string | null };
// F11-05 음성 등록 — 신청·동의 기록·샘플 메타·철회/삭제. 실제 복제·합성은 법무 확인 전(external_pending).
export type VoiceRegistrationConsent = { given: boolean; version: string; agreed_at: string; purpose: string; scope: string; withdrawable: boolean; notice: string; notice_sha256: string };
export type VoiceRegistrationSample = { filename: string; content_type: string; format: string; size_bytes: number; duration_s: number; sha256: string; stored: boolean; note: string };
export type VoiceRegistration = { registration_id: string; status: string; created_at: string; updated_at: string; consent: VoiceRegistrationConsent; sample: VoiceRegistrationSample; validation: { format: string; accepted: boolean; warnings: string[] }; external_processing: { model: string | null; invoked: boolean; reason: string; note: string }; synthesis_ready: boolean; note: string };
export type VoiceRegistrationList = { registrations: VoiceRegistration[]; consent_notice: string; consent_version: string; consent_notice_sha256: string; external_pending: boolean; status_note: string; max_registrations: number; accepted_formats: string[] };
/** 서버가 지금 실제로 할 수 있는 음성. 화면은 이걸 보고 어떤 목소리로 말하는지 그대로 알린다. */
export type VoiceCapabilities = { provider: { name: string; available: boolean; server_audio?: boolean }; server_stt: boolean };
export type ProactiveVoice = { item: { notification_id: string; script: string; style: string; expression: string; privacy: "summary" | "full"; voice: string } | null; reason: string | null };
export type Me = { authenticated: boolean; user: { email: string | null; name: string | null; provider: string } | null };
export type ConnectorStatus = { connectors: { provider: string; connected: boolean; scopes: string[]; connected_at: string | null; needs_reauth: boolean; reauth_reason?: string | null; capabilities: string[] }[]; oauth_mode: string; mcp_servers: number };
export type WeeklyBriefing = { week_start: string; week_end: string; summary: string;
  counts: { deadlines: number; refunds_in_progress: number; refunds_partial: number; refunds_not_received: number; resolved: number };
  deadlines: { type: string; title: string; date: string; pass_id?: string | null }[] };

const enc = encodeURIComponent;
const send = (method: string, body?: unknown): RequestInit => ({ method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
export const wave = {
  memories: (signal?: AbortSignal) => request<Memory[]>("/api/memories", { signal }),
  addMemory: (body: MemoryInput) => request<Memory>("/api/memories", send("POST", body)),
  confirmMemory: (id: string, confirmed: boolean) => request<Memory>(`/api/memories/${enc(id)}`, send("PATCH", { confirmed })),
  deleteMemory: (id: string) => request<void>(`/api/memories/${enc(id)}`, send("DELETE")),
  personal: (signal?: AbortSignal) => request<PersonalProfile>("/api/personal/profile", { signal }),
  savePersonal: (patch: ProfilePatch, expected_version: number) => request<PersonalProfile>("/api/personal/profile", send("PATCH", { ...patch, expected_version })),
  notificationSettings: (signal?: AbortSignal) => request<NotificationSettings>("/api/notifications/settings", { signal }),
  snooze: (id: string, days = 7) => request<Snooze>(`/api/notifications/${enc(id)}/snooze`, send("POST", { reason: "user_snooze", days })),
  snoozed: (signal?: AbortSignal) => request<{ active: { notification_id: string; reason: string; defer_until: string; title?: string; body?: string; code?: string }[] }>("/api/notifications/queue", { signal }),
  unsnooze: (id: string) => request<{ cleared: boolean }>(`/api/notifications/${enc(id)}/snooze`, send("DELETE")),
  // 환불 달력: 이 세션의 환불 확인 문서 전체 (읽기만 — 점검 실행 POST는 부르지 않아요).
  refundChecks: (signal?: AbortSignal) => request<{ seen: string[]; checks: RefundCheck[] }>("/api/passes/refund-checks", { signal }),
  refundPlan: (caseId: string, signal?: AbortSignal) => request<RefundCheck>(`/api/cases/${enc(caseId)}/refund-plan`, { signal }),
  saveRefundPlan: (caseId: string, expected_refund_on: string) => request<RefundCheck>(`/api/cases/${enc(caseId)}/refund-plan`, send("PUT", { expected_refund_on })),
  answerRefund: (caseId: string, response: RefundReply, received_amount?: number, client_request_id?: string) =>
    request<{ status: string; remaining_amount: number | null }>(`/api/cases/${enc(caseId)}/refund-check`, send("POST", { response, ...(received_amount ? { received_amount } : {}), ...(client_request_id ? { client_request_id } : {}) })),
  reRequest: (caseId: string) => request<Draft>(`/api/cases/${enc(caseId)}/re-request`, send("POST")),
  // 이용 기록. 누적 횟수를 그대로 보내서 두 번 눌러도 한 번만 더해져요.
  recordUsage: (id: string, used_sessions: number, on: string) => request<Pass>(`/api/passes/${enc(id)}/usage`, send("POST", { used_sessions, on })),
  passPreference: (id: string, signal?: AbortSignal) => request<{ version: number; goal: "continue_using" | "want_to_end" | null }>(`/api/passes/${enc(id)}/preference`, { signal }),
  savePassGoal: (id: string, goal: "continue_using" | "want_to_end", expected_version: number) => request<{ version: number }>(`/api/passes/${enc(id)}/preference`, send("PUT", { goal, expected_version, confirmed_at: new Date().toISOString() })),
  pass: (id: string, signal?: AbortSignal) => request<Pass>(`/api/passes/${enc(id)}`, { signal }),
  createPass: (body: PassDraft) => request<Pass>("/api/passes", send("POST", body)),
  patchPass: (id: string, body: PassDraft, expected_version: number) => request<Pass>(`/api/passes/${enc(id)}`, send("PATCH", { ...body, expected_version })),
  upload: (file: File, opts: { consentExternal?: boolean } = {}) => { const form = new FormData(); form.append("file", file);
    if (opts.consentExternal) form.append("consent_external", "true");
    return request<Intake>("/api/passes/intake/uploads", { method: "POST", body: form }); },
  confirmIntake: (id: string, body: PassDraft) => request<Pass>(`/api/passes/intake/${enc(id)}/confirm`, send("POST", body)),
  chat: (message: string, channel: "text" | "voice" = "text", passId?: string) => request<AgentReply>("/api/agent/chat", send("POST", { message, channel, ...(passId ? { pass_id: passId } : {}) })),
  voiceBriefing: () => request<VoiceBriefing>("/api/voice/briefing", send("POST", { scope: "today", focus: "full", include_audio: true, response_format: "json" })),
  // 답변 읽어 주기: 같은 TTS 경로에 대본(script)만 넘겨요.
  speak: (script: string) => request<VoiceBriefing>("/api/voice/briefing", send("POST", { script: script.slice(0, 4000), include_audio: true, response_format: "json" })),
  transcribe: (audio: Blob, filename: string) => { const form = new FormData(); form.append("file", audio, filename);
    return request<VoiceTranscription>("/api/voice/transcribe", { method: "POST", body: form }); },
  transcribePartial: (audio: Blob, filename: string) => { const form = new FormData(); form.append("file", audio, filename);
    return request<{ transcript: string; provider: string; final: boolean; duration_s: number }>("/api/voice/transcribe/partial", { method: "POST", body: form }); },
  // 맡긴 일 (작업 위임·지속 추적·재계획). 진행 상태는 서버 단계 상태 그대로예요.
  goals: (signal?: AbortSignal) => request<Goal[]>("/api/goals", { signal }),
  goal: (id: string, signal?: AbortSignal) => request<Goal>(`/api/goals/${enc(id)}`, { signal }),
  startGoal: (case_id: string) => request<Goal>("/api/goals", send("POST", { case_id })),
  goalAction: (id: string, action: "advance" | "pause" | "resume" | "cancel") => request<Goal>(`/api/goals/${enc(id)}/${action}`, send("POST")),
  // 음성 3·4단계: 목소리·능동 음성 설정 (목록에 있는 값만 서버가 받아요)
  voicePrefs: (signal?: AbortSignal) => request<VoicePrefs>("/api/voice/preferences", { signal }),
  saveVoicePrefs: (patch: VoicePrefsPatch, expected_version: number) => request<VoicePrefs>("/api/voice/preferences", send("PATCH", { ...patch, expected_version })),
  voiceCapabilities: (signal?: AbortSignal) => request<VoiceCapabilities>("/api/voice/capabilities", { signal }),
  voicePreview: (voice: string) => request<VoicePreview>("/api/voice/preview", send("POST", { voice })),
  // 음성 등록(F11-05): 신청·동의·샘플 메타 검증·철회/삭제. 실제 복제 모델은 부르지 않아요.
  voiceRegistrations: (signal?: AbortSignal) => request<VoiceRegistrationList>("/api/voice/registrations", { signal }),
  registerVoice: (file: File, consent: boolean) => { const form = new FormData(); form.append("file", file); form.append("consent", consent ? "true" : "false");
    return request<VoiceRegistration>("/api/voice/registrations", { method: "POST", body: form }); },
  deleteVoiceRegistration: (id: string) => request<{ registration_id: string; deleted: boolean; revoked_at: string; note: string }>(`/api/voice/registrations/${enc(id)}`, { method: "DELETE" }),
  proactiveVoice: (signal?: AbortSignal) => request<ProactiveVoice>("/api/voice/proactive", { signal }),
  ackProactive: (id: string) => request<{ ok: boolean }>(`/api/voice/proactive/${enc(id)}/ack`, send("POST")),
  speakAs: (script: string, style?: string) => request<VoiceBriefing>("/api/voice/briefing", send("POST", { script: script.slice(0, 4000), ...(style ? { style } : {}), include_audio: true, response_format: "json" })),
  me: (signal?: AbortSignal) => request<Me>("/api/me", { signal }),
  logout: () => request<{ logged_out: boolean }>("/api/auth/logout", send("POST")),
  connectors: (signal?: AbortSignal) => request<ConnectorStatus>("/api/connectors/status", { signal }),
  lawStatus: (signal?: AbortSignal) => request<{ configured: boolean; priority_laws: string[]; corpus_laws: string[] }>("/api/law/status", { signal }),
  disconnect: (provider: string) => request<{ disconnected: boolean }>(`/api/connectors/${enc(provider)}`, send("DELETE")),
  // 웹 푸시(G04): 구독 상태·구독/해제 (실제 권한은 브라우저가 가지고 있어요)
  pushStatus: (signal?: AbortSignal) => request<PushStatusResponse>("/api/push/status", { signal }),
  pushSubscriptions: (signal?: AbortSignal) => request<{ count: number; items: PushSubscriptionApi[] }>("/api/push/subscriptions", { signal }),
  pushSubscribe: (body: PushSubscriptionJson) => request<PushSubscriptionApi>("/api/push/subscriptions", send("POST", body)),
  pushUnsubscribe: (id: string) => request<{ deleted: boolean }>(`/api/push/subscriptions/${enc(id)}`, send("DELETE")),
  // 카카오 로컬 장소 검색: 화면에 보여 주기만 해요. 결과를 저장하면 카카오 운영정책 위반이에요.
  places: (query: string, signal?: AbortSignal) => request<PlaceSearch>(`/api/public-data/local/search?query=${enc(query)}&size=5`, { signal }),
  weekly: (signal?: AbortSignal) => request<WeeklyBriefing>("/api/briefings/weekly", { signal }),
};
// 파일 내려받기(세션 쿠키 포함). 서버가 오류 JSON을 주면 ApiError로 바꿔요.
export async function downloadFromApi(path: string, filename: string) {
  await ensureSession();
  const res = await fetch(`${API_BASE}${path}`, { credentials: "include", cache: "no-store" });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new ApiError(res.status, data);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = filename; document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

// P0-B 고도화(판단 비교 실험실·성과 실측·근거 재검증·OCR 보완·예방·경로 비교·목표 도구).
// 응답 모양은 backend/app/api/p0b.py 와 각 모듈 그대로예요. 표시만 하고 저장은 서버가 해요.
export type DecisionSide = { decision: "ACTION" | "HOLD" | "SILENT"; reason: string; route: string | null; goal: string | null; goal_confirmed: boolean };
export type DecisionPair = { pair_id: string; description: string; only_changed: string[]; same_input: boolean; same_evidence: boolean;
  evidence_hash: string; left: DecisionSide; right: DecisionSide; outcome_differs: boolean; matches_expected: boolean };
export type DecisionPairs = { fixture_version: number; notice_type: string; notice: string; read_only: boolean;
  side_effects: { outbox: number; notifications: number; records: number }; pairs: DecisionPair[] };
export type ImpactSummary = { mode: string; generated_at: string; has_data: boolean; empty_state: boolean; message: string;
  samples: { total: number; sample_counts: { manual: number; assisted: number }; by_arm: Record<string, unknown> };
  ai_observed: { has_data: boolean; tasks_tracked: number; tasks_completed: number; steps_done: number; tool_calls: number; tool_success: number; tool_failures: number; replans: number; drafts_prepared: number; mock_outbox_items: number; source: string };
  work_reduction: { available: boolean; reason: string; sample_counts: { manual: number; assisted: number } };
  claimed_savings: unknown; note: string };
export type EvidenceStatus = { as_of: string; refs: number; findings: number; open_findings: number; last_run_on: string | null; next_due_on: string | null; interval_days: number; due: boolean; auto_applied: boolean; note: string };
export type RecoveryRoute = { route: string; label: string; in_case: boolean; available: boolean; resolved: boolean; filed: boolean; excluded_reason: string | null;
  amount: number | null; known: boolean; value_kind: string; remaining_sessions?: number; reason: string | null; basis: string; time_cost: { minutes: number; time_cost_krw: number } };
export type RecoveryComparison = { case_id: string; pass_id: string; decision: string; routes: RecoveryRoute[]; sum_allowed: boolean; sum_note: string;
  time_cost: { hourly_value_krw: number; recommendation: string; best_route: string | null; max_known_amount: number | null; message: string; user_choice_remains: boolean } };
export type DisputeRoute = { route: string; title: string; available: boolean; already_filed: boolean; unavailable_reason: string | null; basis: string[];
  steps: { step: number; title: string; detail: string }[]; contacts: { name: string; number: string }[]; required_docs: string[]; note?: string };
export type DisputeRoutes = { case_id: string; pass_id: string; settled: boolean; decision: string; routes: DisputeRoute[] };
export type GiveUpCriteria = { goal_id: string; version: number; criteria: { deadline?: string | null; max_follow_ups?: number | null; stop_below_amount?: number | null; no_response_days?: number | null } | null;
  give_up: { triggered?: boolean; status?: string; reasons?: { code: string; message?: string }[] } | null; status: string };
export type ApprovalBundle = { bundle_id: string; kind: string; goal_id: string | null; case_id: string | null; counts: { total: number; ready: number; blocked: number };
  drafts: { draft_id: string; case_id: string; route: string; title: string; status: string; missing_info: string[]; ready: boolean }[];
  approve_individually_only: boolean; review_note: string };
export const p0b = {
  capability: (signal?: AbortSignal) => request<OcrCapability>("/api/ocr/capability", { signal }),
  ocrRecord: (passId: string, signal?: AbortSignal) => request<OcrRecord>(`/api/passes/${enc(passId)}/ocr-record`, { signal }),
  pairs: (signal?: AbortSignal) => request<DecisionPairs>("/api/decision-lab/pairs", { signal }),
  impact: (signal?: AbortSignal) => request<ImpactSummary>("/api/impact/summary", { signal }),
  evidenceStatus: (signal?: AbortSignal) => request<EvidenceStatus>("/api/evidence/status", { signal }),
  evidenceRevalidations: (signal?: AbortSignal) => request<{ items: Record<string, unknown>[]; total: number }>("/api/evidence/revalidations", { signal }),
  evidenceRevalidate: () => request<{ ran: boolean; new_findings: number; checked: number }>("/api/evidence/revalidate", send("POST", { force: true })),
  evidenceSync: () => request<{ added: number; refs: number }>("/api/evidence/references/sync", send("POST")),
  clauses: (passId: string, signal?: AbortSignal) => request<{ pass_id: string; page_count: number | null; page_source: string; clauses: { clause_id: string; title: string; text: string; page: number | null; page_known: boolean }[] }>(`/api/passes/${enc(passId)}/clauses`, { signal }),
  clauseVerify: (passId: string, signal?: AbortSignal) => request<{ pass_id: string; clauses: { clause_id: string; title: string; text: string; page: number | null; page_known: boolean; quote_verified: boolean | null }[] }>(`/api/passes/${enc(passId)}/clauses/verify`, { signal }),
  usagePace: (passId: string, signal?: AbortSignal) => request<{ pass_id: string; status: string; message: string; reason?: string; basis?: string; method?: string | null }>(`/api/passes/${enc(passId)}/usage-pace`, { signal }),
  versions: (passId: string, signal?: AbortSignal) => request<{ pass_id: string; current_version: number; versions: { version: number; saved_at?: string }[] }>(`/api/passes/${enc(passId)}/versions`, { signal }),
  compareVersions: (passId: string, from: number, to: number, signal?: AbortSignal) => request<Record<string, unknown>>(`/api/passes/${enc(passId)}/versions/compare?from=${from}&to=${to}`, { signal }),
  recoveryComparison: (caseId: string, signal?: AbortSignal) => request<RecoveryComparison>(`/api/cases/${enc(caseId)}/recovery-comparison`, { signal }),
  disputeRoutes: (caseId: string, signal?: AbortSignal) => request<DisputeRoutes>(`/api/cases/${enc(caseId)}/dispute-routes`, { signal }),
  prepayChecklist: (params: { business_name?: string; biz_reg_no?: string; price?: number; months?: number; method?: string } = {}, signal?: AbortSignal) => {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "" && v !== null) q.set(k, String(v));
    const tail = q.toString();
    return request<{ business_name: string | null; count: number; items: { id: string; required: boolean; question: string; why: string }[]; note: string; biz_status?: Record<string, unknown> | null }>(`/api/prepay/checklist${tail ? `?${tail}` : ""}`, { signal });
  },
  loanRelation: (loanId: string, signal?: AbortSignal) => request<{ loan_id: string; relation: string | null; relation_known: boolean; label: string | null; updated_at: string | null }>(`/api/loans/${enc(loanId)}/relation`, { signal }),
  setLoanRelation: (loanId: string, relation: string) => request<{ loan_id: string; relation: string | null; relation_known: boolean; label: string | null; updated_at: string | null }>(`/api/loans/${enc(loanId)}/relation`, send("PUT", { relation })),
  tonePreview: (loanId: string, tone?: string, signal?: AbortSignal) => request<{ relation: string; relation_known: boolean; relation_label: string | null; tone_used: string; rule: string; guidance: string; draft_lines: string[]; sent: boolean; note: string }>(`/api/loans/${enc(loanId)}/tone-preview${tone ? `?tone=${enc(tone)}` : ""}`, { signal }),
  recommendationSetting: (signal?: AbortSignal) => request<{ enabled: boolean; explicit: boolean; updated_at: string | null }>("/api/recommendations/setting", { signal }),
  setRecommendationEnabled: (enabled: boolean) => request<{ enabled: boolean; explicit: boolean; updated_at: string | null }>("/api/recommendations/setting", send("PUT", { enabled })),
  approvalBundles: (signal?: AbortSignal) => request<{ bundles: ApprovalBundle[]; total: number; approve_individually_only: boolean }>("/api/approval-bundles", { signal }),
  calendarDraft: (goalId: string, signal?: AbortSignal) => request<{ draft_only: boolean; written_to_calendar: boolean; date: string; title: string; description: string }>(`/api/goals/${enc(goalId)}/calendar-draft`, { signal }),
  giveUpCriteria: (goalId: string, signal?: AbortSignal) => request<GiveUpCriteria>(`/api/goals/${enc(goalId)}/give-up-criteria`, { signal }),
  setGiveUpCriteria: (goalId: string, body: { version: number; confirmed: boolean; deadline?: string | null; max_follow_ups?: number | null; stop_below_amount?: number | null; no_response_days?: number | null }) => request<GiveUpCriteria>(`/api/goals/${enc(goalId)}/give-up-criteria`, send("PUT", body)),
  evaluateGiveUp: (goalId: string) => request<{ triggered: boolean; reasons: { code: string; message?: string }[] }>(`/api/goals/${enc(goalId)}/give-up/evaluate`, send("POST", {})),
  confirmGiveUp: (goalId: string, accept: boolean, version?: number) => request<Goal>(`/api/goals/${enc(goalId)}/give-up/confirm`, send("POST", { accept, ...(version !== undefined ? { version } : {}) })),
};

// 수상 전략 핵심 흐름(P0-02~07 · 조건부 18~20). 응답 모양은 backend/app/award/api.py 와 각 모듈 그대로예요.
export type LegalBasis = { source_id: string; title: string; kind?: string; article_id: string; article: string; heading: string; quote: string;
  source_version: string | null; effective_from: string | null; effective_until: string | null; as_of: string; status: string;
  in_force_at_as_of: boolean; verified: boolean; verify_error?: string | null; why?: string };
export type ClauseRef = { clause_id: string; title: string; quote: string; page: number | null; page_known: boolean };
export type ContractTopic = { topic: string; label: string; contract_found: boolean; contract_clauses: ClauseRef[];
  basis: LegalBasis[]; basis_not_in_force: LegalBasis[]; assessment: string; uncertainty: string[] };
export type UnfavorableCondition = { flag_id: string; pattern_id: string; topic: string; clause_id: string; clause_title: string;
  quote: string; matched_text: string; reason: string; level: string; label: string; basis: LegalBasis[]; basis_not_in_force: LegalBasis[]; uncertainty: string };
export type InstallmentDefense = { precheck: string; claimable: boolean | null; title: string; facts: Record<string, unknown>;
  basis: LegalBasis[]; basis_not_in_force: LegalBasis[]; uncertainty: string[]; needs_more_info: string[]; assertion: string };
export type ContractReview = { pass_id: string; as_of: string; business: { name: string; branch: string | null; product_name: string };
  contract_version: number; clause_count: number; topics: ContractTopic[]; unfavorable_conditions: UnfavorableCondition[]; missing_topics: string[];
  installment_defense: InstallmentDefense;
  dispute_paths: { available: boolean; case_id?: string; note: string; routes: { route: string; title: string; available: boolean; unavailable_reason: string | null; basis?: string[] }[] };
  legal_sources: { source_id: string; title: string; version: string | null; effective_from: string | null }[];
  needs_more_info: string[]; disclaimer: string };
export type DeadlineItem = { kind: string; label: string; date: string | null; status: string; days_left: number | null; is_explicit: boolean;
  basis: { type: string; clause_id: string | null; clause_title: string | null; quote: string | null; derivation: string | null };
  action: string; reason?: string; case_id?: string };
export type Deadlines = { pass_id: string; as_of: string; business: { name: string; branch: string | null }; product_name: string;
  deadlines: DeadlineItem[]; confirmed_count: number; unconfirmed_count: number; note: string };
export type DeadlineImpact = { pass_id: string; as_of: string; change: { field: string; before: string | null; after: string | null; saved: boolean };
  deadlines: { kind: string; label: string; before_date: string | null; after_date: string | null; changed: boolean }[];
  goals: { goal_id: string; status: string; next_check_on: string | null; affected: boolean; note: string }[];
  drafts: { draft_id: string; case_id: string; route: string; status: string; needs_reapproval: boolean; note: string }[];
  notifications: { stored: { notification_id: string; code: string | null; title: string | null }[]; payment_reminder_schedule_before: { offset_days: number; on: string; code: string }[];
    payment_reminder_schedule_after: { offset_days: number; on: string; code: string }[]; note: string }; note: string };
export type PortfolioPass = { pass_id: string; business: { name: string; branch: string | null }; product_name: string; price: number | null;
  total_sessions: number | null; used_sessions: number | null; remaining_sessions: number | null; expires_on: string | null; days_left: number | null;
  unused_value: number | null; remaining_installment_principal: number | null; next_billing_on: string | null;
  usage_pace: { status: string; message?: string; projected_unused_sessions?: number | null; projected_unused_value?: number | null };
  confirmed_goal: { goal: string; confirmed_at: string } | null; priority: { rank: number; kind: string; why: string[] } | null; why: string[];
  conflicts: { type: string; pass_id?: string; pass_ids?: string[]; message: string }[];
  alternatives: { kind: string; label: string; contract_clause_found: boolean; suggested: boolean; note: string; estimated_value?: number | null; estimate_note?: string }[];
  expiry_urgency: string; recommended_order: number; first_to_watch: boolean; unusable_reason?: "closed" | "all_used" | "expired" | null };
export type PassPortfolio = { as_of: string; pass_count: number; priority_engine: string; reused_priorities: { rank: number; kind: string; id: string; why: string[] }[];
  passes: PortfolioPass[]; conflicts: { type: string; message: string; pass_id?: string; pass_ids?: string[] }[];
  calendar: { source: string; real_google_calendar: boolean; stub_is_not_real: boolean; events_checked: number; note: string };
  ics_drafts: { pass_id: string; kind: string; label: string; date: string; title: string; uid: string; draft_only: boolean; written_to_calendar: boolean; ics: string; ics_sha256: string }[];
  calendar_write: boolean; note: string };
export type GmailLink = { link_id: string; thread_id: string; pass_id: string | null; case_id: string | null; goal_id: string | null; status: string;
  message_ids: string[]; created_at: string; updated_at: string; last_reply_at: string | null; last_status: string; reply_count?: number; reply_status?: string;
  last_reply?: { reply_id: string; message_id: string; classification: string; received_at: string; summary: string } | null };
export type GmailReply = { reply_id: string; message_id: string; thread_id: string; link_id: string; case_id: string | null; goal_id: string | null; pass_id: string | null;
  sender: string | null; subject: string | null; body_excerpt: string; received_at: string; recorded_at: string;
  extracted: { amounts: { value: number; raw: string }[]; dates: { date: string; raw: string }[]; conditions: { kind: string; text: string }[] };
  comparison: { baseline_amount: number | null; baseline_amount_source: string | null; baseline_expected_refund_on: string | null; amount_difference: number | null; date_changed: boolean; amount_match?: string | null };
  classification: string; signals: string[]; suggested_h9_response: string | null; suggested_action: string; applied_to_refund_check: boolean; auto_sent: boolean; prepared_draft_id: string | null;
  // v15 답변 문서의 출처 신뢰·확인 상태 (경고 배지·확인 버튼용 · 기존 필드는 그대로)
  source_trust?: string | null; trusted?: boolean; status?: string; warnings?: string[]; applied?: boolean;
  applied_detail?: { relation?: string; settlement?: { promised_amount?: number; final_settlement?: boolean; target_amount?: number; remaining_after_agreement?: number | null }; new_expected_refund_on?: string; detail?: string } | null;
  confirmed_at?: string | null };
// v15 핵심 기능 B~E 화면 연결 응답 모양 (backend/app/api/v15.py 그대로)
export type EvidenceBasis = { field: string; evidence?: unknown; pass?: unknown; matched?: boolean; detail?: string };
export type EvidenceConflict = { field: string; evidence?: unknown; pass?: unknown; message?: string };
export type EvidenceCandidate = { pass_id: string; business_name?: string; confidence: number };
export type EvidenceItem = { evidence_id: string; kind: string; source: string; filename: string | null; intake_id?: string | null;
  identifiers: Record<string, unknown>; status: "linked" | "needs_confirmation" | "unmatched" | "unlinked" | string;
  pass_id: string | null; text_excerpt?: string | null; created_at: string; updated_at: string;
  confidence: number; basis: EvidenceBasis[]; conflicts: EvidenceConflict[]; candidates: EvidenceCandidate[];
  message?: string | null; linked_by?: string | null; history?: { at: string; action: string; by?: string; detail?: string }[]; duplicate?: boolean };
export type EvidenceRecheck = { pass_id: string; needs_revalidation: boolean; last_reason?: string | null; last_evidence_id?: string | null;
  conflicts?: EvidenceConflict[]; drafts: { draft_id?: string; case_id?: string; status?: string; needs_revalidation?: boolean; reason?: string }[];
  goals: { goal_id: string; status?: string; needs_revalidation?: boolean; reason?: string }[];
  refund_checks: { case_id?: string; status?: string }[]; events: { at: string; reason: string; evidence_id?: string; conflict_fields?: string[] }[]; updated_at?: string };
export type PassEvidence = { pass_id: string; items: EvidenceItem[]; count: number; linked_count: number; pending_confirmation_count: number; conflict_count: number; recheck: EvidenceRecheck };
export type PreventionDeadline = { kind: string; label: string; date: string | null; computed: boolean; days_left?: number | null; basis?: string | null; derivation?: string | null; reason?: string | null; categories?: string[]; clause_id?: string | null; basis_quote?: string | null; reference_date?: string | null };
export type PreventionRisk = { kind: string; severity: string; title: string; detail?: string | null; projected_unused_sessions?: number | null; projected_unused_value?: number | null; exhaust_on?: string | null; basis?: string | null; reason?: string | null };
export type PreventionClause = { clause_id?: string | null; title: string; categories: string[]; category_labels?: string[]; unfavorable: boolean; flags: { kind: string; detail?: string; severity?: string }[]; text_excerpt?: string };
export type PreventionDefense = { eligible: string; label: string; requirements: { id: string; label: string; status: string; detail?: string }[]; possible_amount?: number | null; amount_note?: string | null; note?: string | null; as_of?: string };
export type PreventionPlan = { flow: string; pass_id: string; as_of: string; signature: string; clauses: PreventionClause[]; unfavorable_clauses: PreventionClause[];
  deadlines: PreventionDeadline[]; upcoming_deadlines: { label: string; date: string; days_left: number; categories?: string[]; kind: string }[];
  risks: PreventionRisk[]; installment_defense: PreventionDefense; pace?: { status?: string; message?: string } | null; generated_at: string;
  state: { signature: string; checked_on: string; updated_at: string; changed_fields: string[]; notification_ids: string[]; changes: { at: string; fields: string[] }[] } | null;
  notifications?: { notification_id: string; code: string; title: string }[]; changed?: boolean; changed_fields?: string[] };
export type AvailabilitySlot = { weekday: number; slots: number; confirmed?: boolean };
export type PortfolioFeasibility = { computed: boolean; reason?: string; remaining_sessions?: number; available_slots?: number; raw_slots?: number; weeks_left?: number; busy_days?: string[]; possible_to_exhaust?: boolean; shortfall?: number; basis?: string };
export type PortfolioPassAnalysis = { pass_id: string; business_name: string; product_name: string; remaining_sessions: number | null; expires_on: string | null; days_left: number | null;
  risk: { kind: string; severity: string; detail?: string | null }; feasibility: PortfolioFeasibility;
  schedule_conflicts: { date: string; deadline: string; event_title?: string | null; detail: string }[]; priority: number };
export type PortfolioAnalysis = { as_of: string; items: PortfolioPassAnalysis[]; count: number; recommendations: { recommendation_id: string; pass_id: string; suggestion: string; why: string }[]; hidden_recommendations?: unknown[];
  calendar: { events_read: number; availability_confirmed: boolean; written_to_calendar: boolean; note?: string }; signature: string; changed: boolean; changed_fields: string[]; generated_at: string; run_id?: string };
export type StoredPortfolio = { signature: string; pass_ids: string[]; recommendation_ids: string[]; calendar: string[]; weekly: [number, number][]; as_of?: string; updated_at?: string };
export type CanonicalReply = { message_id: string; thread_id?: string | null; case_id?: string | null; pass_id?: string | null; sender?: string; source_trust: string; trusted: boolean;
  classification: string; request?: { amount?: number | null; expected_on?: string | null; source?: string | null } | null;
  extracted?: { classification?: string; offered_amount?: number | null; date?: string | null; amounts?: number[]; dates?: string[]; conditions?: string[]; date_details?: { date: string; raw?: string }[]; amount_details?: { value: number; raw?: string }[]; condition_details?: { kind: string; text?: string }[] };
  comparison?: { relation?: string; amount?: number | null; new_date?: string | null; detail?: string; remaining_after?: number | null } | null;
  applied: boolean; status: string; warnings: string[]; text_excerpt?: string; received_at?: string; confirmed_at?: string | null;
  applied_detail?: { relation?: string; settlement?: { promised_amount?: number; final_settlement?: boolean; target_amount?: number; remaining_after_agreement?: number | null }; new_expected_refund_on?: string; detail?: string } | null; duplicate_confirm?: boolean };
export type FeedbackItem = { feedback_id: string; target_kind: string; target_id: string | null; recommendation_key: string | null; action: string; reason: string | null;
  edited_fields: unknown; pass_id: string | null; case_id: string | null; goal_id: string | null; created_at: string; applied_for_personalization: boolean };
export type PersonalizationSetting = { enabled: boolean; explicit: boolean; updated_at: string | null; scope: string; note: string };
export type Suppressed = { enabled: boolean; items: { recommendation_key: string; count: number; last_at: string | null; actions: string[]; source: string; reasons?: string[] }[]; note: string };
export type PersonalizationSummary = { setting: PersonalizationSetting; feedback_count: number; suppressed: Suppressed;
  memories: { total: number; confirmed: number; note: string }; facts_unchanged: boolean; note: string };
export type RecommendationItem = { key: string; kind: string; label: string; basis: string | null; pass_id: string;
  suppressed: boolean; shown: boolean; suppressed_reason: string | null };
export type ResultReport = { title: string; report_kind: string; month: string; generated_at: string; data_as_of: string; disclaimer: string;
  summary: { label: string; value: string }[];
  managed_contracts: { pass_id: string; business: string; product_name: string; price: number | null; used_sessions: number | null; total_sessions: number | null; remaining_sessions: number | null; unused_value: number | null; expires_on: string | null; settled: boolean }[];
  resolved_contracts: { pass_id: string; business: string; product_name: string }[];
  confirmed_received: { total: number; this_month: number; definition: string; items: { case_id: string; pass_id: string; where: string | null; received_total: number; received_this_month: number; last_responded_at: string | null; status: string; source: string }[]; unmeasured: { pass_id: string; note: string }[] };
  remaining_unrecovered: { total: number; definition: string; items: { case_id: string; pass_id: string; where: string | null; remaining_amount: number; expected_refund_amount: number | null; received_amount: number; status: string; expected_refund_on: string }[] };
  confirmed_repayments?: { total: number; this_month: number }; loan_receivables?: { total: number };
  expected_unconfirmed: { case_id: string; pass_id: string; unused_value: number | null; note: string }[];
  potential_prevention: { title: string; monetary_value: null; counted_in_money_totals: boolean; items: { label: string; count: number }[]; note: string };
  ai_work: { tasks_tracked: number; tasks_completed: number; steps_done: number; tool_calls: number; tool_success: number; tool_failures: number; replans: number; drafts_prepared: number; mock_outbox_items: number; model_calls: number; decisions: Record<string, number>; notifications_created: number; records: number };
  approval_history: { at: string | null; kind: string; message: string }[]; data_sources: string[]; privacy: { masked: boolean; mask_count: number } };
export type ConditionalScope = { policy: string; count: number; note: string; statuses: Record<string, string>;
  items: { id: string; key: string; title: string; status: string; implemented: boolean; mode: string; summary: string; in_scope: string[]; out_of_scope: string[];
    guarantees: Record<string, unknown>; roadmap_note: string }[] };
export type TransferReview = { item_id: string; pass_id: string; as_of: string; mode: string; read_only: boolean; other_user_data_access: boolean; write_actions: string[];
  transfer_clause_found: boolean; transfer_clauses: ClauseRef[]; remaining_sessions: number | null; expires_on: string | null;
  transfer_apply_deadline: DeadlineItem | null; checklist: { id: string; question: string; answer_from_record: boolean | null; evidence: string | null; note: string | null }[]; disclaimer: string };
export const award = {
  contractReview: (passId: string, asOf?: string, signal?: AbortSignal) => request<ContractReview>(`/api/award/passes/${enc(passId)}/contract-review${asOf ? `?as_of=${enc(asOf)}` : ""}`, { signal }),
  deadlines: (passId: string, asOf?: string, signal?: AbortSignal) => request<Deadlines>(`/api/award/passes/${enc(passId)}/deadlines${asOf ? `?as_of=${enc(asOf)}` : ""}`, { signal }),
  deadlineImpact: (passId: string, newExpiresOn: string, signal?: AbortSignal) => request<DeadlineImpact>(`/api/award/passes/${enc(passId)}/deadline-impact?new_expires_on=${enc(newExpiresOn)}`, { signal }),
  portfolio: (signal?: AbortSignal) => request<PassPortfolio>("/api/award/pass-portfolio", { signal }),
  gmailLinks: (signal?: AbortSignal) => request<{ links: GmailLink[]; total: number }>("/api/award/gmail/links", { signal }),
  linkGmail: (body: { thread_id: string; goal_id?: string; case_id?: string; pass_id?: string }) => request<GmailLink>("/api/award/gmail/links", send("POST", body)),
  recordReply: (body: { message_id: string; thread_id: string; body: string; sender?: string; source_trust?: "user_confirmed" }) => request<GmailReply & { duplicate?: boolean }>("/api/award/gmail/replies", send("POST", body)),
  gmailReplies: (params: { link_id?: string; thread_id?: string } = {}, signal?: AbortSignal) => { const q = new URLSearchParams(); for (const [k, v] of Object.entries(params)) if (v) q.set(k, v); const tail = q.toString(); return request<{ replies: GmailReply[]; total: number }>(`/api/award/gmail/replies${tail ? `?${tail}` : ""}`, { signal }); },
  prepareReplyRequest: (replyId: string) => request<{ reply_id: string; case_id: string; draft_id: string; draft_status: string; auto_sent: boolean; note: string }>(`/api/award/gmail/replies/${enc(replyId)}/prepare-request`, send("POST")),
  feedbackList: (signal?: AbortSignal) => request<{ items: FeedbackItem[]; total: number; setting: PersonalizationSetting; note: string }>("/api/award/feedback", { signal }),
  feedback: (body: { target_kind: string; target_id?: string; recommendation_key?: string; action: string; reason?: string; edited_fields?: string[] | Record<string, unknown>; pass_id?: string; case_id?: string; goal_id?: string }) => request<FeedbackItem>("/api/award/feedback", send("POST", body)),
  personalization: (passId?: string, signal?: AbortSignal) => request<PersonalizationSummary>(`/api/award/personalization${passId ? `?pass_id=${enc(passId)}` : ""}`, { signal }),
  setPersonalization: (enabled: boolean) => request<PersonalizationSetting>("/api/award/personalization", send("PUT", { enabled })),
  recommendations: (passId: string, signal?: AbortSignal) => request<{ pass_id: string; items: RecommendationItem[]; shown: RecommendationItem[]; suppressed: RecommendationItem[]; facts_unchanged: boolean; note: string }>(`/api/award/passes/${enc(passId)}/recommendations`, { signal }),
  resultReport: (month?: string, signal?: AbortSignal) => request<ResultReport>(`/api/award/result-report${month ? `?month=${enc(month)}` : ""}`, { signal }),
  conditionalScope: (signal?: AbortSignal) => request<ConditionalScope>("/api/award/conditional-scope", { signal }),
  transferReview: (passId: string, signal?: AbortSignal) => request<TransferReview>(`/api/award/passes/${enc(passId)}/transfer-review`, { signal }),
};

// v15 canonical 핵심 기능 UI 연결 (증빙 자동 연결 · 예방 계획 · 가용시간 포트폴리오 · 답변 확인)
export const core4 = {
  passEvidence: (passId: string, signal?: AbortSignal) => request<PassEvidence>(`/api/passes/${enc(passId)}/evidence`, { signal }),
  allEvidence: (signal?: AbortSignal) => request<{ items: EvidenceItem[]; count: number }>("/api/evidence-items", { signal }),
  addEvidence: (body: { kind?: string; filename?: string; text?: string; identifiers?: Record<string, unknown> }) => request<EvidenceItem>("/api/evidence-items", send("POST", { source: "manual", ...body })),
  confirmEvidence: (id: string, body?: { pass_id?: string; case_id?: string }) => request<EvidenceItem>(`/api/evidence-items/${enc(id)}/confirm`, send("POST", body ?? {})),
  relinkEvidence: (id: string, passId: string) => request<EvidenceItem>(`/api/evidence-items/${enc(id)}/relink`, send("POST", { pass_id: passId })),
  unlinkEvidence: (id: string) => request<EvidenceItem>(`/api/evidence-items/${enc(id)}/unlink`, send("POST", {})),
  preventionPlan: (passId: string, signal?: AbortSignal) => request<PreventionPlan>(`/api/passes/${enc(passId)}/prevention-plan`, { signal }),
  recomputePrevention: (passId: string, body?: { notify?: boolean }) => request<PreventionPlan>(`/api/passes/${enc(passId)}/prevention-plan/recompute`, send("POST", body ?? { notify: true })),
  portfolioGet: (signal?: AbortSignal) => request<{ stored?: StoredPortfolio; items?: null } | PortfolioAnalysis>("/api/portfolio", { signal }),
  portfolioAnalyze: (body: { as_of?: string; calendar_events?: Record<string, unknown>[]; availability?: AvailabilitySlot[]; save?: boolean }) => request<PortfolioAnalysis>("/api/portfolio", send("POST", body)),
  replyGet: (messageId: string, signal?: AbortSignal) => request<CanonicalReply>(`/api/replies/${enc(messageId)}`, { signal }),
  confirmReply: (messageId: string, body?: { confirm?: boolean; amount?: number; new_date?: string }) => request<CanonicalReply>(`/api/replies/${enc(messageId)}/confirm`, send("POST", body ?? { confirm: true })),
};

// PRD 129 Track A — 복합 이용권 · 휴회·연장 · 업체 비교 · 증빙 검색·묶음 (backend/app/api/pass_tools.py)
const qsOf = (params: Record<string, string | number | null | undefined>) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
};
export const passTools = {
  balance: (passId: string, opts: { as_of?: string; pace_per_week?: number | null } = {}, signal?: AbortSignal) =>
    request<HybridBalance>(`/api/passes/${enc(passId)}/balance${qsOf(opts)}`, { signal }),
  balances: (opts: { as_of?: string; pace_per_week?: number | null } = {}, signal?: AbortSignal) =>
    request<HybridSummary>(`/api/hybrid-balances${qsOf(opts)}`, { signal }),
  pauses: (passId: string, signal?: AbortSignal) => request<PauseState>(`/api/passes/${enc(passId)}/pauses`, { signal }),
  createPause: (passId: string, body: { kind: "pause" | "extension"; starts_on?: string; ends_on?: string; days?: number; note?: string; expected_version?: number }) =>
    request<PauseResult>(`/api/passes/${enc(passId)}/pauses`, send("POST", body)),
  endPause: (passId: string, pauseId: string, body: { ended_on?: string; note?: string } = {}) =>
    request<PauseResult>(`/api/passes/${enc(passId)}/pauses/${enc(pauseId)}/end`, send("POST", body)),
  compareVendors: (params: { industry?: string; vendor_ids?: string[]; region?: string; district?: string; neighborhood?: string; as_of?: string }, signal?: AbortSignal) => {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (Array.isArray(v)) v.forEach((x) => q.append(k, x));
      else if (v) q.set(k, v);
    }
    const s = q.toString();
    return request<VendorCompare>(`/api/market/vendors/compare${s ? `?${s}` : ""}`, { signal });
  },
  searchEvidence: (params: { q: string; pass_id?: string; kind?: string; status?: string; limit?: number }, signal?: AbortSignal) =>
    request<EvidenceSearchResult>(`/api/evidence-items/search${qsOf(params)}`, { signal }),
  bundles: (params: { pass_id?: string; case_id?: string } = {}, signal?: AbortSignal) =>
    request<{ count: number; items: EvidenceBundle[]; disclaimer: string }>(`/api/evidence-bundles${qsOf(params)}`, { signal }),
  createBundle: (body: { pass_id?: string; case_id?: string; evidence_ids?: string[]; title?: string }) =>
    request<EvidenceBundle>("/api/evidence-bundles", send("POST", body)),
  getBundle: (bundleId: string, signal?: AbortSignal) => request<EvidenceBundle>(`/api/evidence-bundles/${enc(bundleId)}`, { signal }),
  bundleDownloadPath: (bundleId: string) => `/api/evidence-bundles/${enc(bundleId)}/download`,
};

export const loginUrl = `${API_BASE}/api/auth/google/login`;
export const kakaoLoginUrl = `${API_BASE}/api/auth/kakao/login`;
/** 로그인 버튼 상태. true면 누를 때 실제 회사 로그인으로 가요. false면 데모(준비 중 안내). */
export type AuthProviders = { google: boolean; kakao: boolean; stub: boolean };
export const authProviders = (signal?: AbortSignal) => request<AuthProviders>("/api/auth/providers", { signal });
