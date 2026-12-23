/**
 * 떼돈 2.0 프런트 API 클라이언트 (Track B).
 *
 * - 비회원 안심 점검: POST /api/check/analyze · GET /api/check/{id} · POST /api/check/{id}/share
 *                     GET /api/r/{token} · POST /api/check/{id}/claim · /goal-draft · /share/revoke
 *                     GET /api/check/{id}/report.pdf (잠금 해제한 점검만)
 * - 돈의 디지털 트윈: GET /api/twin/summary · POST /api/twin/simulate · POST /api/twin/life-scenarios
 * - 장터:             GET/POST /api/market/listings · GET/POST /api/market/wanted
 *                     신청·대화·협의·인계·찜은 판매자와 구매자 두 사람만 보는 서버 기록이다
 * - 문의·신고:        GET/POST /api/support/tickets · GET/POST /api/reports
 *                     GET /api/market/matches · GET /api/market/prices
 *
 * 원칙
 * 1) 서버가 2xx + 올바른 JSON을 돌려준 뒤에만 결과를 돌려준다. 연결 실패(오프라인), 501, 404,
 *    형식 오류는 모두 V2ApiError로 던져 화면이 '미연결/오류' 상태를 정직하게 보여 주게 한다.
 *    실패를 빈 목록·0원·가짜 링크 같은 '성공'으로 바꾸지 않는다.
 * 2) 점검·트윈 응답 타입은 projects/ttedon-track-c/backend/app/{check,twin}/service.py 의 실제
 *    반환 모양과 1:1로 맞췄다. 장터(/api/market/*)는 백엔드 라우트가 아직 없어
 *    docs/architecture/API_CONTRACT.md §2.3의 표준 계약으로 타입과 정규화만 정의했다.
 * 3) 테스트(node --test)에서는 createV2Api({ baseUrl, fetch })로 가짜 fetch를 주입한다.
 */

import type { BillingCheckoutSession, BillingPaymentCreated } from "./checkout-flow.ts";

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export type V2ErrorInfo = {
  /** HTTP 상태. 0이면 서버에 닿지 못함(오프라인·연결 거부·시간 초과) */
  status: number;
  code: string;
  title: string;
  detail: string;
  /** true면 서버 미연결 상태 — 화면은 '입력한 내용은 그대로 있어요' 같은 안내를 함께 보여 준다 */
  disconnected: boolean;
};

export class V2ApiError extends Error {
  status: number;
  code: string;
  data: Record<string, unknown>;
  constructor(status: number, code: string, detail: string, data: Record<string, unknown> = {}) {
    super(detail || code);
    this.name = "V2ApiError";
    this.status = status;
    this.code = code;
    this.data = data;
  }
}

const DEFAULT_BASE = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

function readDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => (isObj(d) && typeof d.msg === "string" ? d.msg : typeof d === "string" ? d : ""))
      .filter(Boolean)
      .join(" · ");
  }
  return "";
}

function buildQuery(query?: Record<string, string | number | undefined | null>): string {
  if (!query) return "";
  const parts: string[] = [];
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`);
  }
  return parts.length ? `?${parts.join("&")}` : "";
}

/* ────────────────────────────── 점검 타입 ────────────────────────────── */

export type CheckLevel = "red" | "amber" | "green";
export type CheckVerification = "confirmed" | "estimated";

export type CheckEvidence = { clause_id: string; title?: string; quote: string };

export type CheckItem = {
  id: string;
  label: string;
  level: CheckLevel;
  status: string;
  verification: CheckVerification;
  locked?: boolean;
  blurred?: boolean;
  headline: string;
  summary: string | null;
  evidence: CheckEvidence[];
  details: Record<string, unknown> | null;
  basis_note: string | null;
};

export type CheckSummary = {
  overall: CheckLevel;
  headline: string;
  caution_count: number;
  red_count: number;
  amber_count: number;
  green_count: number;
  confirmed_count: number;
  estimated_count: number;
};

export type CheckPrivacy = {
  mask_pii?: boolean;
  raw_text_stored?: boolean;
  raw_text_exposed?: boolean;
  masked?: boolean;
  core_mask_events?: number;
  note?: string;
};

export type CheckUnlock = {
  price_krw: number;
  available: boolean;
  endpoint: string;
  payment_connected: boolean;
  billing_provider: string;
  payment_test_mode: boolean;
  note: string;
};

/** 업체에 물어볼 질문. 잠긴 항목이면 why에 결론 대신 잠금 안내가 온다. */
export type CheckQuestion = { id: string; question: string; why: string; related_item_id: string | null };

/** 지금 서버가 문서를 읽는 방식. external이면 원본이 외부 AI로 나가서 동의가 먼저 필요하다. */
export type CheckReader = { parser: string; external: boolean; model: string | null };

/** 매물에서 빠진 칸에 대한 질문 (B02). 사용자가 답을 채워 다시 점검할 수 있다. */
export type CheckListingAsk = { field: "vendor" | "amount" | "remaining" | string; label: string; question: string; why: string };
export type CheckListingSource = "label" | "text" | "fields" | "user" | null;
/** 글·사진·파일에서 뽑은 업체·금액·남은 이용 (B02). 뽑지 못한 칸은 missing·asks로 물어본다. */
export type CheckListing = {
  vendor: string | null;
  amount: number | null;
  amount_label: string | null;
  transfer_fee: number | null;
  remaining: string | null;
  sources: { vendor: CheckListingSource; amount: CheckListingSource; remaining: CheckListingSource };
  missing: string[];
  asks: CheckListingAsk[];
  override_errors: Record<string, string>;
  link_detected: boolean;
  external_link_opened: boolean;
  link_note: string | null;
  is_listing: boolean;
  note: string;
};
/** 빠진 칸을 사용자가 채워 다시 보낼 때의 값 */
export type CheckListingInput = { vendor?: string; amount?: string | number; remaining?: string };

export type CheckView = {
  check_id: string;
  created_at: string | null;
  as_of: string | null;
  source: string;
  paid: boolean;
  preview: boolean;
  locked_count: number;
  summary: CheckSummary;
  items: CheckItem[];
  questions: CheckQuestion[];
  privacy: CheckPrivacy;
  ocr: Record<string, unknown>;
  listing: CheckListing;
  disclaimer: string;
  /** "account"면 내 계정에 저장된 점검, 아니면 비회원 임시 보관 */
  storage: string | null;
  /** 비회원 임시 보관이 끝나는 시각 */
  expires_at: string | null;
  unlock: CheckUnlock;
};

export type CheckAnalyzeInput = {
  text?: string;
  clauses?: { clause_id?: string; title?: string; text: string }[];
  mask_pii?: boolean;
  as_of?: string;
  listing?: CheckListingInput;
};

export type ShareLink = {
  token: string;
  path: string;
  url: string;
  created_at: string;
  expires_at: string;
  ttl_days: number;
  views: number;
};

export type SharedReport = {
  check_id: string;
  as_of: string | null;
  created_at: string | null;
  summary: CheckSummary;
  items: CheckItem[];
  disclaimer: string;
  privacy: { masked?: boolean; residual_pii_removed?: boolean };
  title: string;
  public: true;
  token: string;
  views: number;
  expires_at: string | null;
  /** 유료 결제가 지금도 유효해 잠긴 항목이 모두 열린 공유본이면 true */
  paid: boolean;
  locked_count: number;
};

export type ClaimResult = {
  check_id: string;
  claimed: boolean;
  user_id: string;
  saved_to_account: boolean;
  check: CheckView;
};

export type ShareRevokeResult = {
  check_id: string;
  revoked_count: number;
  already_revoked_count: number;
};

export type CheckGoalDraftStep = { step_id: string; title: string; detail: string };

/** 점검 결과로 만든 초안. 맡긴 일이 시작됐거나 요청서를 보냈다는 뜻이 아니다. */
export type CheckGoalDraft = {
  draft_id: string;
  check_id: string;
  title: string;
  summary: string;
  steps: CheckGoalDraftStep[];
  request_title: string;
  request_body: string;
};

/* ────────────────────────────── 결제(PG 체크아웃) 타입 ────────────────────────────── */

export type BillingCheckoutReady = {
  billing_provider: string;
  provider_configured: boolean;
  real_pg_connected: boolean;
  payment_test_mode: boolean;
  missing_env: string[];
};

export type BillingConfirmResult = {
  payment_id: string;
  status: string;
  amount_krw: number;
  real_payment: boolean;
  idempotent_replay: boolean;
  provider: string;
};

export type BillingPaymentInput = {
  plan_id: string;
  idempotency_key: string;
  amount_krw?: number;
  withdrawal_consent?: { agreed: boolean; wording_version: string; agreed_at?: string };
};

export type BillingCheckoutInput = {
  success_url: string;
  fail_url: string;
  customer_key?: string;
  customer_email?: string;
};

export type BillingConfirmInput = {
  payment_key?: string;
  amount_krw?: number;
  idempotency_key?: string;
};

/* ────────────────────────────── 트윈 타입 ────────────────────────────── */

export type TwinPassItem = {
  record_id: string;
  record_type: "pass";
  label: string;
  product_name: string;
  remaining_sessions: number | null;
  value_krw: number | null;
  estimated: boolean;
  basis: string;
  expires_on: string | null;
  days_left: number | null;
};

export type TwinLoanItem = {
  record_id: string;
  record_type: "loan";
  label: string;
  counterparty_ref?: string;
  due_on: string | null;
  value_krw: number | null;
  estimated: boolean;
  basis: string;
};

export type TwinRefundItem = {
  record_id: string | null;
  record_type: "refund";
  pass_id?: string | null;
  label: string;
  value_krw: number;
  expected_refund_on: string | null;
  status?: string | null;
  estimated: boolean;
  confirmed: boolean;
  basis: string;
  evidence_ref?: string | null;
};

export type TwinRiskItem = {
  record_id: string;
  record_type: "pass";
  label: string;
  remaining_sessions: number;
  value_krw: number;
  expires_on: string;
  days_left: number;
  estimated: boolean;
  basis: string;
};

export type TwinSection<T> = {
  label: string;
  total_krw: number;
  count: number;
  estimated: boolean;
  basis: string;
  items: T[];
  record_ids: string[];
  note?: string;
  unknown_count?: number;
  confirmed?: boolean;
  not_added_to_any_total?: boolean;
};

export type TwinSummary = {
  as_of: string;
  generated_at: string;
  no_combined_total: boolean;
  separation_note: string;
  passes_remaining_value: TwinSection<TwinPassItem>;
  loans_receivable: TwinSection<TwinLoanItem>;
  loans_payable: TwinSection<TwinLoanItem>;
  refunds_expected: TwinSection<TwinRefundItem>;
  at_risk_30d: TwinSection<TwinRiskItem>;
};

export type TwinScenarioName = "current_pace" | "reduced" | "pause";

export type TwinHorizon = {
  horizon_days: number;
  weekly_uses: number | null;
  used_sessions: number | null;
  unused_sessions: number | null;
  expiring_sessions: number | null;
  unused_expiry_value_krw: number | null;
  expires_within_horizon: boolean | null;
  basis: string;
};

export type TwinScenario = {
  weekly_uses: number | null;
  factor: number;
  horizon_30d: TwinHorizon;
  horizon_90d: TwinHorizon;
};

export type TwinBreakEven = {
  weekly_uses_required: number | null;
  possible_before_expiry: boolean | null;
  reason: string | null;
  basis: string;
};

export type TwinAlternative = {
  id: "continue" | "pause" | "transfer" | "refund";
  label: string;
  estimated_recovery_krw: number | null;
  requires_confirmation: boolean;
  basis: string;
  recommended?: boolean;
  fee_krw?: number | null;
  fee_known?: boolean;
  fee_raw?: Record<string, unknown>;
};

export type TwinPassSimulation = {
  pass_id: string;
  business_name: string;
  product_name: string;
  as_of: string;
  expires_on: string | null;
  days_left: number | null;
  total_sessions: number | null;
  used_sessions: number | null;
  remaining_sessions: number | null;
  price_krw: number | null;
  price_per_session_krw: number | null;
  current_weekly_uses: number | null;
  pace_source: string;
  pace_basis: string;
  scenarios: Record<TwinScenarioName, TwinScenario>;
  break_even: TwinBreakEven;
  alternatives: TwinAlternative[];
  best_alternative: string | null;
  notes: string[];
};

export type TwinSimulateResult = {
  as_of: string;
  passes: TwinPassSimulation[];
  note?: string;
};

export type TwinSimulateInput = {
  pass_id?: string;
  as_of?: string;
  current_weekly_uses?: number;
};

/* ── 생활 변화 시나리오 (F02-04 · POST /api/twin/life-scenarios, backend/app/twin/extensions.py 1:1) ── */

/** 서버가 적용한 생활 변화 1종. weekly_factor는 '이렇게 바뀐다고 가정'한 기본 가정값이다. */
export type LifeChangeApplied = {
  kind: string;
  label: string;
  weekly_factor: number;
  why: string;
  /** "기본 가정값" 또는 "가정"(요청에서 계수를 직접 지정) */
  assumption: string;
};

/** 한 기간(30/60/90일)의 기준선(지금 속도) vs 생활 변화 후 비교. null은 0이 아니라 '계산 못 함'이다. */
export type LifeScenarioComparison = {
  horizon_days: number;
  baseline: TwinHorizon;
  changed: TwinHorizon;
  delta_unused_sessions: number | null;
  delta_unused_expiry_value_krw: number | null;
  direction: "more_loss" | "less_loss" | "same" | null;
};

export type LifeScenarioPass = {
  pass_id: string;
  product_name: string;
  as_of: string;
  expires_on: string | null;
  days_left: number | null;
  total_sessions: number | null;
  used_sessions: number | null;
  remaining_sessions: number | null;
  price_krw: number | null;
  baseline_weekly_uses: number | null;
  pace_source: string;
  pace_basis: string;
  status: "ok" | "unknown";
  reason: string | null;
  message: string | null;
  changes_weekly_uses: number | null;
  comparisons: LifeScenarioComparison[];
};

export type LifeScenariosResult = {
  as_of: string;
  changes: LifeChangeApplied[];
  combined_weekly_factor: number;
  horizons: number[];
  note: string;
  passes: LifeScenarioPass[];
};

export type LifeScenarioInput = {
  pass_id?: string;
  as_of?: string;
  current_weekly_uses?: number;
  /** 1~5종 (백엔드 max_length=5). weekly_factor를 빼면 서버 기본 가정값을 쓴다. */
  changes: { kind: string; weekly_factor?: number }[];
  horizons?: number[];
};

/* ────────────────────────────── 장터 타입 ────────────────────────────── */
/*
 * 실제 백엔드(projects/ttedon-track-c/backend/app/api/market.py · app/market/service.py)의
 * 응답 모양과 1:1. 모든 /api/market/* 라우트는 세션 저장소(Store)를 쓰므로 세션 쿠키가 필요하다.
 */

export type MarketFlag = { code: string; label: string };

export type MarketCheckLink = {
  attached: boolean;
  check_id?: string | null;
  share_token?: string | null;
  summary?: Record<string, unknown>;
  masked?: boolean;
};

export type MarketListing = {
  listing_id: string;
  kind?: string;
  status: string;
  industry: string;
  region: string;
  district?: string | null;
  neighborhood?: string | null;
  /** 약 1km 격자(소수 둘째 자리)로 반올림한 대략 위치. 반경 검색용이며 정확한 주소가 아니다 */
  approx_lat?: number | null;
  approx_lng?: number | null;
  /** 내 위치 반경 검색으로 찾았을 때만 있는 거리(km, 소수 첫째 자리) */
  distance_km?: number | null;
  business_name?: string | null;
  branch?: string | null;
  remaining_sessions?: number | null;
  total_sessions?: number | null;
  /** 매물이 적은 금액 = 희망가. 실거래 통계가 아니다 */
  price?: number | null;
  asking_price?: number | null;
  original_price?: number | null;
  /** 실거래가(거래 성사 가격). 있으면 희망가와 분리해 보여 준다 */
  actual_price?: number | null;
  price_per_session?: number | null;
  price_per_day?: number | null;
  price_per_month?: number | null;
  expires_on?: string | null;
  days_left?: number | null;
  transfer_fee?: number | null;
  transfer_fee_known?: boolean;
  created_at?: string | null;
  updated_at?: string | null;
  /** expired · no_remaining · expiring_soon · fee_unknown — 화면은 문구를 그대로 쓴다 */
  flags: MarketFlag[];
  check?: MarketCheckLink | null;
  description?: string | null;
  /** 내가 올린 매물이면 true. 신청 대신 관리 버튼을 보여 준다 */
  is_mine: boolean;
  /** 다른 사람에게 보이는 상태인지 (공개 동의 + 활성) */
  is_public: boolean;
};

/** POST /api/market/listings — ListingIn(extra=forbid). publish_consent가 없으면 나만 보는 초안 */
export type ListingInput = {
  industry: string;
  region: string;
  district?: string;
  business_name?: string;
  branch?: string;
  remaining_sessions?: number;
  total_sessions?: number;
  price?: number;
  original_price?: number;
  expires_on?: string;
  transfer_fee?: number;
  transfer_fee_known?: boolean;
  description?: string;
  publish_consent: boolean;
};

export type DealRole = "seller" | "buyer";

/** 신청 하나가 거래 하나다. 화면 주소 /market/deals/[id]의 id는 application_id */
export type MarketApplication = {
  application_id: string;
  listing_id: string;
  listing: MarketListing | null;
  my_role: DealRole;
  status: "pending" | "accepted" | "rejected";
  message: string | null;
  chat_id: string | null;
  created_at: string | null;
};

export type MarketChat = {
  chat_id: string;
  application_id: string;
  listing: MarketListing | null;
  my_role: DealRole;
  blocked: boolean;
  blocked_by_me: boolean;
};

export type MarketMessage = { message_id: string; sender: DealRole; is_mine: boolean; body: string; created_at: string | null };

export type MarketConversation = { chat: MarketChat; items: MarketMessage[] };

export type MarketNegotiation = {
  negotiation_id: string;
  application_id: string;
  my_role: DealRole;
  status: "pending_human_approval" | "agreed" | "declined";
  is_final: boolean;
  asking_price: number | null;
  proposed_price: number;
  agreed_price: number | null;
  approved: Record<DealRole, boolean>;
  messages: { from: string; price: number | null; message: string }[];
};

export type MarketHandover = {
  handover_id: string;
  application_id: string;
  my_role: DealRole;
  completed: boolean;
  confirmed: Record<DealRole, boolean>;
  completed_at: string | null;
};

export type FavoriteList = { listing_ids: string[]; failed: string[] };

export type SupportTicketInput = { category: "inquiry" | "bug" | "payment" | "account" | "other"; subject: string; body: string };
export type SupportTicket = {
  ticket_id: string;
  category: string;
  subject: string;
  body: string;
  status: string;
  sla_due_at: string | null;
  created_at: string | null;
  replies: { reply: string; at: string | null }[];
};

export type ReportInput = {
  target_type: "listing" | "user" | "chat" | "transaction";
  target_id?: string;
  category: "abuse" | "dispute" | "fraud" | "spam" | "other";
  reason: string;
  details?: string;
};
export type AbuseReport = { report_id: string; target_id: string | null; reason: string; status: string; sla_due_at: string | null; created_at: string | null };

/** 담당자 화면이 보는 문의·신고 한 건. 문의와 신고를 같은 모양으로 맞춘다. */
export type AdminInboxItem = {
  kind: "ticket" | "report";
  id: string;
  title: string;
  body: string;
  category: string;
  status: string;
  /** 아직 답할 일이면 true (서버가 나눈 목록 기준) */
  open: boolean;
  flow: string | null;
  target_type: string | null;
  target_id: string | null;
  owner_kind: string;
  anonymized: boolean;
  sla_due_at: string | null;
  created_at: string | null;
  replies: { text: string; at: string | null }[];
};
export type AdminInbox = { open: AdminInboxItem[]; done: AdminInboxItem[]; done_total: number };

export type MarketWanted = {
  wanted_id: string;
  kind?: string;
  status: string;
  is_mine: boolean;
  /** 매칭 동의. 동의해야 다른 사람에게 보이고 매물과 이어진다 */
  match_consent: boolean;
  industry: string;
  region: string;
  district?: string | null;
  neighborhood?: string | null;
  /** 양수 희망 최대 예산 (희망가) — 실거래 통계가 아니다 */
  max_budget?: number | null;
  min_remaining_sessions?: number | null;
  max_price_per_session?: number | null;
  min_days_left?: number | null;
  created_at?: string | null;
  updated_at?: string | null;
  description?: string | null;
};

/** POST /api/market/wanted — WantedIn(extra=forbid). industry·region은 필수 */
export type WantedInput = {
  industry: string;
  region: string;
  district?: string;
  neighborhood?: string;
  max_budget?: number;
  min_remaining_sessions?: number;
  max_price_per_session?: number;
  min_days_left?: number;
  description?: string;
  match_consent?: boolean;
};

export type MarketMatch = {
  listing_id: string;
  wanted_id: string;
  score: number;
  max_score: number;
  breakdown: Record<string, number>;
  reasons: string[];
  listing: MarketListing;
  wanted: MarketWanted;
};

export type MarketStats = { median: number; min: number; max: number; sample_count: number };

export type MarketPriceGroup = {
  region: string;
  industry: string;
  sample_count: number;
  price_per_session: MarketStats;
  asking_price: MarketStats;
  median_price_per_session: number;
  range_price_per_session: { min: number; max: number };
  basis?: string | null;
};

/** GET /api/market/prices — 표본이 0건이면 status="insufficient_data" + groups=[] (숫자를 지어내지 않는다) */
export type MatchAccuracy = {
  total_matches: number;
  decided: number;
  unrated: number;
  outcomes: { interested: number; not_interested: number; deal_agreed: number };
  positive_rate: number | null;
  deal_rate: number | null;
  sample_sufficient: boolean;
  min_sample: number;
  note: string | null;
};

export type MarketPrices = {
  status: "ok" | "insufficient_data";
  reason?: string | null;
  sample_count: number;
  as_of: string;
  groups: MarketPriceGroup[];
  note?: string | null;
};

export type MarketList<T> = {
  items: T[];
  count: number;
  as_of?: string | null;
  max_score?: number;
  method?: string | null;
};

export type MarketQuery = {
  industry?: string;
  region?: string;
  district?: string;
  neighborhood?: string;
  maxBudget?: number;
  minPrice?: number;
  maxPrice?: number;
  minRemainingSessions?: number;
  hasCheck?: boolean;
  /** 기본은 active. "all"이면 내 초안과 내가 당사자인 끝난 매물도 온다 */
  status?: "active" | "draft" | "closed" | "all";
  /** 내 위치(브라우저가 준 위도·경도). 반경 검색에만 쓰고 서버에 저장하지 않는다 */
  lat?: number;
  lng?: number;
  /** 반경(km). 0보다 크고 50 이하. lat·lng와 함께 보낸다 */
  radiusKm?: number;
};

/* ────────────────────────────── 가족 공유 타입 ────────────────────────────── */
/** 백엔드 app/api/family.py · app/family/service.py 의 응답 모양과 1:1. */

export type FamilyScope = "business_name" | "product_name" | "expires_on" | "remaining_sessions" | "used_sessions" | "last_used_on";
export type FamilyPermission = "read_only" | "read_usage";

export type FamilyMember = {
  member_id: string;
  family_id: string;
  alias: string | null;
  relationship: string | null;
  role: string;
  status: string;
  joined_at?: string | null;
  updated_at?: string | null;
  removed_at?: string | null;
  is_minor?: boolean;
  guardian_member_id?: string | null;
};

export type FamilyShare = {
  share_id: string;
  family_id: string;
  pass_id: string;
  owner_member_id?: string | null;
  member_id: string;
  permission: FamilyPermission;
  scopes: FamilyScope[];
  status: string;
  version: number;
  created_at?: string | null;
  updated_at?: string | null;
  revoked_at?: string | null;
  can_record_usage?: boolean;
};

export type FamilyGroup = {
  family_id: string;
  name: string | null;
  role: string;
  my_member_id: string;
  my_alias: string | null;
  owner_member_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  member_count: number;
  members: FamilyMember[];
  shares: FamilyShare[];
  shared_with_me?: Record<string, unknown>[];
};

export type FamilyOverview = { count: number; groups: FamilyGroup[]; as_of?: string | null };

export type FamilyShareInput = {
  pass_id: string;
  member_id: string;
  permission?: FamilyPermission;
  scopes?: FamilyScope[];
  /** 미성년 구성원에게 공유할 때 보호자(가족 대표)가 직접 동의해야 true로 보낸다 */
  guardian_consent?: boolean;
};

/* ────────────────────────────── 결제·구독 타입 ────────────────────────────── */
/** 백엔드 app/api/billing.py · app/billing/service.py 의 응답 모양과 1:1. */

export type BillingPlan = {
  plan_id: string;
  name: string;
  kind: "one_time" | "subscription" | string;
  price_krw: number;
  period: string | null;
  tier?: string | null;
  hypothesis?: boolean;
  includes?: string[];
  note?: string | null;
  max_members?: number;
};

export type BillingPlans = {
  plans: BillingPlan[];
  plan_count: number;
  currency?: string;
  payment_test_mode?: boolean;
  real_pg_connected?: boolean;
  billing_provider?: string | null;
  payment_gate?: { payment_configured?: boolean; real_pg_connected?: boolean; note?: string };
  prices_are_hypothesis?: boolean;
  note?: string | null;
};

export type BillingPayment = {
  payment_id: string;
  plan_id: string;
  plan_name?: string | null;
  kind?: string | null;
  amount_krw: number;
  currency?: string;
  status: string;
  status_label?: string | null;
  refunded_krw?: number;
  refundable_krw?: number;
  test_mode?: boolean;
  real_payment?: boolean;
  pg_provider?: string | null;
  created_at?: string | null;
  paid_at?: string | null;
  cancelled_at?: string | null;
  refunded_at?: string | null;
  note?: string | null;
};

export type BillingPaymentList = {
  count: number;
  payments: BillingPayment[];
  total_paid_krw: number;
  total_refunded_krw: number;
  net_paid_krw: number;
  note?: string | null;
  payment_test_mode?: boolean;
  real_pg_connected?: boolean;
};

export type BillingSubscription = {
  subscription_id: string;
  plan_id: string;
  plan_name?: string | null;
  status: string;
  monthly_price_krw?: number | null;
  started_on?: string | null;
  current_period_end?: string | null;
  next_billing_on?: string | null;
  access_until?: string | null;
  cancel_at_period_end?: boolean;
  cancelled_at?: string | null;
  test_mode?: boolean;
  created_at?: string | null;
};

export type BillingSubscriptionList = {
  count: number;
  subscriptions: BillingSubscription[];
  payment_test_mode?: boolean;
  real_pg_connected?: boolean;
};

/* ── B05·P-11 환불 규칙(열람 여부·5분 창) ── */

export type RefundContentInfo = {
  kind?: string | null;
  content_id?: string | null;
  linked_at?: string | null;
  viewed?: boolean;
  viewed_at?: string | null;
  views?: number;
};

export type RefundEligibility = {
  payment_id: string;
  plan_id?: string | null;
  status: string;
  status_label?: string | null;
  allowed: boolean;
  decision: string;
  reason_code?: string | null;
  reason?: string | null;
  http_status?: number;
  amount_krw: number;
  refunded_krw: number;
  refundable_krw: number;
  refund_amount_krw: number;
  paid_at?: string | null;
  window_minutes: number;
  window_closes_at?: string | null;
  seconds_remaining: number;
  policy_version?: string | null;
  content: RefundContentInfo;
  test_mode: boolean;
  real_payment: boolean;
  request_endpoint?: string | null;
};

export type RefundRequestResult = {
  payment_id: string;
  status: string;
  status_label?: string | null;
  refunded_krw: number;
  refundable_krw?: number;
  refund_request?: {
    allowed: boolean;
    amount_krw: number;
    real_refund: boolean;
    policy_version?: string | null;
    provider?: string | null;
  } | null;
  last_refund?: {
    refund_id?: string | null;
    amount_krw?: number;
    real_refund?: boolean;
    provider_cancel_id?: string | null;
  } | null;
  note?: string | null;
};

/* ── B09 공유 유입 이벤트 · B10 실험 ── */

export type ShareEventStage = "click" | "free" | "paid";

export type ShareEventResult = {
  event_id?: string;
  token?: string;
  stage?: string;
  created?: boolean;
  duplicate?: boolean;
  at?: string;
};

export type ExperimentAssignment = {
  experiment: string;
  subject_id: string;
  variant: "A" | "B";
  assigned_at?: string | null;
  exposures?: number;
  converted?: boolean;
  created?: boolean;
  sticky?: boolean;
};

export type ExperimentExposureResult = {
  experiment: string;
  variant?: string;
  exposure_count?: number;
  created?: boolean;
  duplicate?: boolean;
};

export type ExperimentConversionResult = {
  experiment: string;
  variant?: string;
  converted?: boolean;
  created?: boolean;
};

/* ── B14·B15 제휴 표시 · 제휴 클릭·예약 ── */

export type PartnerOffer = {
  offer_id: string;
  vendor_name?: string | null;
  title?: string | null;
  industry?: string | null;
  region?: string | null;
  district?: string | null;
  neighborhood?: string | null;
  price?: number | null;
  link?: string | null;
  is_affiliate: boolean;
  affiliate_label?: string | null;
  label?: string | null;
  hidden?: boolean;
  created_at?: string | null;
};

export type PartnerOfferList = {
  count: number;
  items: PartnerOffer[];
  disclosure?: string | null;
  label_policy?: string | null;
};

export type PartnerEventResult = {
  event_id?: string;
  offer_id?: string;
  event_type?: string;
  created?: boolean;
  duplicate?: boolean;
  at?: string | null;
  affiliate_label?: string | null;
};

export type PartnerStats = {
  offer_id: string;
  clicks: number;
  unique_click_visitors: number;
  bookings: number;
  conversion_rate?: number | null;
  last_click_at?: string | null;
  last_booking_at?: string | null;
  events?: { event_id?: string; event_type?: string; at?: string | null; note?: string | null }[];
};

/* ── B18·B09·B10 관리자 운영 분석 ── */

export type AdminAnalyticsMetric = { key: string; label: string };
export type AdminDailyRow = { date: string; [key: string]: number | string };
export type AdminAnalyticsDaily = {
  days: number;
  from: string;
  to: string;
  timezone: string;
  metrics: AdminAnalyticsMetric[];
  daily: AdminDailyRow[];
  totals: Record<string, number>;
  note?: string | null;
};
export type AdminShareFunnelRow = {
  token?: string | null;
  token_suffix?: string | null;
  check_id?: string | null;
  created_at?: string | null;
  revoked?: boolean;
  active?: boolean;
  views?: number;
  counts: Record<string, number>;
  conversion: { click_to_free: number | null; free_to_paid: number | null; click_to_paid: number | null };
};
export type AdminShareFunnel = {
  share_count: number;
  active_share_count: number;
  event_count: number;
  counts: Record<string, number>;
  conversion: { click_to_free: number | null; free_to_paid: number | null; click_to_paid: number | null };
  shares: AdminShareFunnelRow[];
  checks: { check_id?: string | null; share_count: number; counts: Record<string, number> }[];
  note?: string | null;
};
export type AdminExperimentGroup = {
  variant: string;
  assigned: number;
  exposed: number;
  converted: number;
  conversion_rate: number | null;
  exposed_conversion_rate: number | null;
};
export type AdminExperiments = {
  experiment_count: number;
  experiments: {
    experiment: string;
    groups: AdminExperimentGroup[];
    total_assigned: number;
    total_exposed: number;
    total_converted: number;
  }[];
  note?: string | null;
};
export type AdminPartners = {
  event_count: number;
  clicks: number;
  unique_click_visitors: number;
  bookings: number;
  conversion_rate: number | null;
  offers: { offer_id: string; vendor_name?: string | null; title?: string | null; clicks: number; bookings: number; conversion_rate: number | null }[];
  days: { day: string; clicks: number; bookings: number }[];
  note?: string | null;
};
export type AdminAnalyticsOverview = {
  generated_at?: string | null;
  daily: AdminAnalyticsDaily;
  share_funnel: AdminShareFunnel;
  experiments: AdminExperiments;
  partners: AdminPartners;
};

/* ── B16 정산 대사 (관리자 전용) ── */

export type ReconciliationClassification = "matched" | "amount_mismatch" | "internal_missing" | "pg_missing";
export type ReconciliationSummary = {
  settlement_row_count: number;
  internal_paid_count: number;
  matched_count: number;
  amount_mismatch_count: number;
  internal_missing_count: number;
  pg_missing_count: number;
  needs_review_count: number;
  settlement_total_krw: number;
  internal_total_krw: number;
  matched_total_krw: number;
  difference_krw: number;
  unmatched_amount_difference_krw: number;
};
export type ReconciliationRow = {
  payment_id: string;
  pg_tx_id: string | null;
  classification: ReconciliationClassification;
  label: string;
  settlement_amount_krw: number | null;
  internal_amount_krw: number | null;
  difference_krw: number | null;
  internal_payment_id: string | null;
  internal_status: string | null;
  internal_refunded_krw: number;
  internal_test_mode: boolean;
  matched_by: string | null;
  settled_at: string | null;
  note: string | null;
};
export type ReconciliationRun = {
  run_id: string;
  batch_id: string;
  executed_at: string;
  summary: ReconciliationSummary;
  counts: Record<ReconciliationClassification, number>;
  rows: ReconciliationRow[];
  notes: string[];
  pg_api_called: boolean;
  hypothesis: boolean;
};
export type SettlementBatchSummary = {
  batch_id: string;
  filename: string | null;
  row_count: number;
  total_krw: number;
  uploaded_at: string | null;
  uploaded_by: string | null;
};
export type SettlementUploadResult = SettlementBatchSummary & {
  created: boolean;
  duplicate: boolean;
  note: string | null;
};
export type ReconciliationOverview = {
  generated_at: string;
  billing_provider: string;
  payment_connected: boolean;
  internal_paid_count: number;
  internal_test_mode_count: number;
  settlement_batch_count: number;
  batches: SettlementBatchSummary[];
  latest_run: ReconciliationRun | null;
  hypothesis: boolean;
  pg_api_called: boolean;
  note: string | null;
};

/* ── B13 빌링키·자동 갱신 준비 상태 ── */

export type BillingKeyReadiness = {
  billing_provider: string;
  payment_connected: boolean;
  payment_test_mode: boolean;
  billing_key_available: boolean;
  auto_renew_available: boolean;
  missing_env: string[];
  lock_reason: string;
  lock_detail: string;
  skeleton_version: string;
  external_call_performed: boolean;
  note: string | null;
};

/* ── E12 전화 업무 동의 기록 ── */

export type PhoneConsentAudit = {
  event: string;
  seq: number;
  at?: string | null;
  prev_hash?: string | null;
  hash?: string | null;
};
export type PhoneConsent = {
  consent_id: string;
  seq: number;
  purpose: string;
  target_label: string | null;
  summary: string;
  consent_given: boolean;
  consent_version: string;
  recorded_at: string;
  call_placed: boolean;
  audit: PhoneConsentAudit;
  note: string | null;
  status: string;
  revoked_at: string | null;
  revocation_reason: string | null;
};
export type PhoneConsentList = {
  count: number;
  active_count: number;
  revoked_count: number;
  audit_chain_valid: boolean;
  head_hash: string;
  consents: PhoneConsent[];
  note: string | null;
};

/* ── F11-06 음성 위임 확인 카드 저장 ── */

export type DelegationConfirmResult = {
  confirmation_id: string;
  status: string;
  saved: boolean;
  duplicate: boolean;
  task?: {
    task_id: string;
    title?: string | null;
    message?: string | null;
    status?: string | null;
    created_at?: string | null;
  } | null;
};

/* ────────────────────────────── 응답 검증 ────────────────────────────── */

function invalid(what: string): never {
  throw new V2ApiError(200, "invalid_response", `${what} 응답 형식이 올바르지 않아요`, {});
}

function isLevel(v: unknown): v is CheckLevel {
  return v === "red" || v === "amber" || v === "green";
}

function parseCheckItem(v: unknown): CheckItem {
  if (!isObj(v) || typeof v.id !== "string" || typeof v.label !== "string" || !isLevel(v.level)) {
    invalid("점검 항목");
  }
  const evidence = Array.isArray(v.evidence)
    ? v.evidence.filter(isObj).map((e) => ({
        clause_id: typeof e.clause_id === "string" ? e.clause_id : "",
        title: typeof e.title === "string" ? e.title : undefined,
        quote: typeof e.quote === "string" ? e.quote : "",
      }))
    : [];
  return {
    id: v.id,
    label: v.label,
    level: v.level,
    status: typeof v.status === "string" ? v.status : v.level === "red" ? "risk" : v.level === "amber" ? "caution" : "ok",
    verification: v.verification === "confirmed" ? "confirmed" : "estimated",
    locked: v.locked === true,
    blurred: v.blurred === true,
    headline: typeof v.headline === "string" ? v.headline : "",
    summary: typeof v.summary === "string" ? v.summary : null,
    evidence,
    details: isObj(v.details) ? v.details : null,
    basis_note: typeof v.basis_note === "string" ? v.basis_note : null,
  };
}

function parseCheckSummary(v: unknown): CheckSummary {
  if (!isObj(v) || !isLevel(v.overall)) invalid("점검 요약");
  const n = (x: unknown) => (typeof x === "number" && Number.isFinite(x) ? x : 0);
  return {
    overall: v.overall,
    headline: typeof v.headline === "string" ? v.headline : "",
    caution_count: n(v.caution_count),
    red_count: n(v.red_count),
    amber_count: n(v.amber_count),
    green_count: n(v.green_count),
    confirmed_count: n(v.confirmed_count),
    estimated_count: n(v.estimated_count),
  };
}

function parseCheckQuestion(data: unknown): CheckQuestion[] {
  if (!isObj(data) || typeof data.question !== "string" || !data.question) return [];
  return [
    {
      id: typeof data.id === "string" ? data.id : data.question,
      question: data.question,
      why: typeof data.why === "string" ? data.why : "",
      related_item_id: typeof data.related_item_id === "string" ? data.related_item_id : null,
    },
  ];
}

function parseCheckReader(data: unknown): CheckReader {
  if (!isObj(data) || typeof data.parser !== "string") invalid("문서 읽기 방식");
  return { parser: data.parser, external: data.external === true, model: typeof data.model === "string" ? data.model : null };
}

function listingSource(v: unknown): CheckListingSource {
  return v === "label" || v === "text" || v === "fields" || v === "user" ? v : null;
}

/** 매물 추출 결과(B02). 옛 응답처럼 이 키가 없어도 빈 추출 결과로 안전하게 받는다. */
function parseCheckListing(v: unknown): CheckListing {
  const empty: CheckListing = {
    vendor: null, amount: null, amount_label: null, transfer_fee: null, remaining: null,
    sources: { vendor: null, amount: null, remaining: null }, missing: [], asks: [], override_errors: {},
    link_detected: false, external_link_opened: false, link_note: null, is_listing: false, note: "",
  };
  if (!isObj(v)) return empty;
  const sources = isObj(v.sources) ? v.sources : {};
  const errors: Record<string, string> = {};
  if (isObj(v.override_errors)) {
    for (const [k, val] of Object.entries(v.override_errors)) if (typeof val === "string") errors[k] = val;
  }
  const num = (x: unknown) => (typeof x === "number" && Number.isFinite(x) ? x : null);
  const str = (x: unknown) => (typeof x === "string" && x ? x : null);
  const asks = Array.isArray(v.asks)
    ? v.asks.flatMap((q) => isObj(q) && typeof q.question === "string" && q.question
      ? [{ field: typeof q.field === "string" ? q.field : "", label: typeof q.label === "string" ? q.label : "", question: q.question, why: typeof q.why === "string" ? q.why : "" }]
      : [])
    : [];
  return {
    vendor: str(v.vendor), amount: num(v.amount), amount_label: str(v.amount_label), transfer_fee: num(v.transfer_fee),
    remaining: str(v.remaining), sources: { vendor: listingSource(sources.vendor), amount: listingSource(sources.amount), remaining: listingSource(sources.remaining) },
    missing: Array.isArray(v.missing) ? v.missing.filter((x): x is string => typeof x === "string") : [],
    asks, override_errors: errors, link_detected: v.link_detected === true, external_link_opened: v.external_link_opened === true,
    link_note: str(v.link_note), is_listing: v.is_listing === true, note: typeof v.note === "string" ? v.note : "",
  };
}

function parseCheckView(data: unknown): CheckView {
  if (!isObj(data) || typeof data.check_id !== "string" || !Array.isArray(data.items) || !isObj(data.summary)) {
    invalid("점검");
  }
  const unlock = isObj(data.unlock) ? data.unlock : {};
  return {
    check_id: data.check_id,
    created_at: typeof data.created_at === "string" ? data.created_at : null,
    as_of: typeof data.as_of === "string" ? data.as_of : null,
    source: typeof data.source === "string" ? data.source : "text",
    paid: data.paid === true,
    preview: data.preview !== false,
    locked_count: typeof data.locked_count === "number" ? data.locked_count : 0,
    summary: parseCheckSummary(data.summary),
    items: data.items.map(parseCheckItem),
    questions: Array.isArray(data.questions) ? data.questions.flatMap(parseCheckQuestion) : [],
    privacy: isObj(data.privacy) ? (data.privacy as CheckPrivacy) : {},
    ocr: isObj(data.ocr) ? data.ocr : {},
    listing: parseCheckListing(data.listing),
    disclaimer: typeof data.disclaimer === "string" ? data.disclaimer : "",
    storage: typeof data.storage === "string" ? data.storage : null,
    expires_at: typeof data.expires_at === "string" ? data.expires_at : null,
    unlock: {
      price_krw: typeof unlock.price_krw === "number" ? unlock.price_krw : 0,
      available: unlock.available === true,
      endpoint: typeof unlock.endpoint === "string" ? unlock.endpoint : "",
      payment_connected: unlock.payment_connected === true,
      billing_provider: typeof unlock.billing_provider === "string" ? unlock.billing_provider : "none",
      payment_test_mode: unlock.payment_test_mode === true,
      note: typeof unlock.note === "string" ? unlock.note : "",
    },
  };
}

function parseBillingPayment(data: unknown): BillingPaymentCreated {
  if (!isObj(data) || typeof data.payment_id !== "string" || typeof data.status !== "string") {
    invalid("결제 기록");
  }
  return {
    payment_id: data.payment_id,
    plan_id: typeof data.plan_id === "string" ? data.plan_id : "",
    amount_krw: typeof data.amount_krw === "number" ? data.amount_krw : 0,
    status: data.status,
    test_mode: data.test_mode === true,
    real_payment: data.real_payment === true,
    pg_provider: typeof data.pg_provider === "string" ? data.pg_provider : null,
    withdrawn_consent_at: typeof data.withdrawn_consent_at === "string" ? data.withdrawn_consent_at : null,
    withdrawal_consent_version:
      typeof data.withdrawal_consent_version === "string" ? data.withdrawal_consent_version : null,
    idempotent_replay: data.idempotent_replay === true,
  };
}

function parseBillingCheckoutSession(data: unknown): BillingCheckoutSession {
  if (
    !isObj(data) ||
    typeof data.payment_id !== "string" ||
    typeof data.provider !== "string" ||
    !isObj(data.client_fields) ||
    typeof data.amount_krw !== "number"
  ) {
    invalid("결제창");
  }
  return {
    payment_id: data.payment_id,
    provider: data.provider,
    order_id: typeof data.order_id === "string" ? data.order_id : data.payment_id,
    order_name: typeof data.order_name === "string" ? data.order_name : "",
    amount_krw: data.amount_krw,
    currency: typeof data.currency === "string" ? data.currency : "KRW",
    client_fields: data.client_fields as Record<string, unknown>,
    real_pg_connected: data.real_pg_connected === true,
  };
}

function parseBillingConfirmResult(data: unknown): BillingConfirmResult {
  if (!isObj(data) || typeof data.status !== "string") invalid("결제 승인");
  return {
    payment_id: typeof data.payment_id === "string" ? data.payment_id : "",
    status: data.status,
    amount_krw: typeof data.amount_krw === "number" ? data.amount_krw : 0,
    real_payment: data.real_payment === true,
    idempotent_replay: data.idempotent_replay === true,
    provider: typeof data.provider === "string" ? data.provider : "",
  };
}

function parseBillingCheckoutReady(data: unknown): BillingCheckoutReady {
  if (!isObj(data) || !isObj(data.payment_gate)) invalid("결제 설정");
  const gate = data.payment_gate;
  return {
    billing_provider: typeof gate.billing_provider === "string" ? gate.billing_provider : "none",
    provider_configured: gate.provider_configured === true,
    real_pg_connected: gate.real_pg_connected === true,
    payment_test_mode: data.payment_test_mode === true,
    missing_env: Array.isArray(gate.missing_env)
      ? gate.missing_env.filter((v): v is string => typeof v === "string")
      : [],
  };
}

function parseShareLink(data: unknown): ShareLink {
  if (
    !isObj(data) ||
    typeof data.token !== "string" ||
    typeof data.path !== "string" ||
    typeof data.expires_at !== "string"
  ) {
    invalid("공유 링크");
  }
  return {
    token: data.token,
    path: data.path,
    url: typeof data.url === "string" ? data.url : data.path,
    created_at: typeof data.created_at === "string" ? data.created_at : "",
    expires_at: data.expires_at,
    ttl_days: typeof data.ttl_days === "number" ? data.ttl_days : 0,
    views: typeof data.views === "number" ? data.views : 0,
  };
}

function parseSharedReport(data: unknown): SharedReport {
  if (!isObj(data) || typeof data.token !== "string" || !Array.isArray(data.items) || !isObj(data.summary)) {
    invalid("공유 점검서");
  }
  return {
    check_id: typeof data.check_id === "string" ? data.check_id : "",
    as_of: typeof data.as_of === "string" ? data.as_of : null,
    created_at: typeof data.created_at === "string" ? data.created_at : null,
    summary: parseCheckSummary(data.summary),
    items: data.items.map(parseCheckItem),
    disclaimer: typeof data.disclaimer === "string" ? data.disclaimer : "",
    privacy: isObj(data.privacy) ? (data.privacy as SharedReport["privacy"]) : {},
    title: typeof data.title === "string" ? data.title : "떼돈 안심 체크 확인서",
    public: true as const,
    token: data.token,
    views: typeof data.views === "number" ? data.views : 0,
    expires_at: typeof data.expires_at === "string" ? data.expires_at : null,
    paid: data.paid === true,
    locked_count: typeof data.locked_count === "number" ? data.locked_count : 0,
  };
}

function parseClaimResult(data: unknown): ClaimResult {
  if (!isObj(data) || data.claimed !== true || typeof data.check_id !== "string") invalid("점검 이관");
  return {
    check_id: data.check_id,
    claimed: true,
    user_id: typeof data.user_id === "string" ? data.user_id : "",
    saved_to_account: data.saved_to_account === true,
    check: parseCheckView(data.check),
  };
}

function parseShareRevoke(data: unknown): ShareRevokeResult {
  if (!isObj(data) || data.revoked !== true || typeof data.check_id !== "string" || typeof data.revoked_count !== "number") {
    invalid("공유 철회");
  }
  return {
    check_id: data.check_id,
    revoked_count: data.revoked_count,
    already_revoked_count: typeof data.already_revoked_count === "number" ? data.already_revoked_count : 0,
  };
}

function parseCheckGoalDraft(data: unknown): CheckGoalDraft {
  if (!isObj(data) || typeof data.draft_id !== "string" || !isObj(data.goal) || !isObj(data.request_draft)) {
    invalid("맡길 일 초안");
  }
  const goal = data.goal;
  const draft = data.request_draft;
  if (typeof goal.title !== "string" || !Array.isArray(goal.steps) || typeof draft.body !== "string" || !draft.body) {
    invalid("맡길 일 초안");
  }
  return {
    draft_id: data.draft_id,
    check_id: typeof data.check_id === "string" ? data.check_id : "",
    title: goal.title,
    summary: typeof goal.summary === "string" ? goal.summary : "",
    steps: goal.steps.filter(isObj).map((s) => ({
      step_id: typeof s.step_id === "string" ? s.step_id : "",
      title: typeof s.title === "string" ? s.title : "",
      detail: typeof s.detail === "string" ? s.detail : "",
    })),
    request_title: typeof draft.title === "string" ? draft.title : "",
    request_body: draft.body,
  };
}

/** 잠긴 항목의 설명은 초안에서도 보여 주지 않는다. 열린 항목으로 확인된 단계만 설명을 남긴다. */
export function visibleDraftSteps(draft: CheckGoalDraft, items: CheckItem[]): CheckGoalDraftStep[] {
  const open = new Set(items.filter((it) => !it.locked).map((it) => `step-${it.id}`));
  return draft.steps.map((s) => (open.has(s.step_id) ? s : { ...s, detail: "" }));
}

function parseTwinSection<T>(v: unknown, what: string): TwinSection<T> {
  if (!isObj(v) || !Array.isArray(v.items) || typeof v.label !== "string") invalid(what);
  return {
    label: v.label,
    total_krw: typeof v.total_krw === "number" ? v.total_krw : 0,
    count: typeof v.count === "number" ? v.count : v.items.length,
    estimated: v.estimated !== false,
    basis: typeof v.basis === "string" ? v.basis : "",
    items: v.items as T[],
    record_ids: Array.isArray(v.record_ids) ? v.record_ids.filter((x): x is string => typeof x === "string") : [],
    note: typeof v.note === "string" ? v.note : undefined,
    unknown_count: typeof v.unknown_count === "number" ? v.unknown_count : undefined,
    confirmed: typeof v.confirmed === "boolean" ? v.confirmed : undefined,
    not_added_to_any_total: v.not_added_to_any_total === true ? true : undefined,
  };
}

function parseTwinSummary(data: unknown): TwinSummary {
  if (!isObj(data) || typeof data.as_of !== "string" || data.no_combined_total !== true) {
    invalid("돈의 디지털 트윈");
  }
  return {
    as_of: data.as_of,
    generated_at: typeof data.generated_at === "string" ? data.generated_at : "",
    no_combined_total: true,
    separation_note: typeof data.separation_note === "string" ? data.separation_note : "",
    passes_remaining_value: parseTwinSection<TwinPassItem>(data.passes_remaining_value, "이용권 남은 횟수"),
    loans_receivable: parseTwinSection<TwinLoanItem>(data.loans_receivable, "받을 차용금"),
    loans_payable: parseTwinSection<TwinLoanItem>(data.loans_payable, "갚을 차용금"),
    refunds_expected: parseTwinSection<TwinRefundItem>(data.refunds_expected, "환불 예정액"),
    at_risk_30d: parseTwinSection<TwinRiskItem>(data.at_risk_30d, "30일 만료 위험"),
  };
}

function isTwinHorizon(v: unknown): v is TwinHorizon {
  return isObj(v) && typeof v.horizon_days === "number";
}

function isTwinScenario(v: unknown): v is TwinScenario {
  return isObj(v) && isTwinHorizon(v.horizon_30d) && isTwinHorizon(v.horizon_90d);
}

function isTwinPassSimulation(v: unknown): v is TwinPassSimulation {
  return (
    isObj(v) &&
    typeof v.pass_id === "string" &&
    isObj(v.scenarios) &&
    isTwinScenario(v.scenarios.current_pace) &&
    isTwinScenario(v.scenarios.reduced) &&
    isTwinScenario(v.scenarios.pause) &&
    isObj(v.break_even) &&
    Array.isArray(v.alternatives)
  );
}

/** POST /api/twin/simulate 응답은 pass_id 유무에 따라 단건 또는 {passes:[…]} 목록이다. 둘 다 같은 모양으로 맞춘다. */
export function normalizeTwinSimulation(payload: unknown): TwinSimulateResult {
  if (isObj(payload) && Array.isArray(payload.passes)) {
    if (!payload.passes.every(isTwinPassSimulation)) invalid("시뮬레이션");
    return {
      as_of: typeof payload.as_of === "string" ? payload.as_of : "",
      passes: payload.passes,
      note: typeof payload.note === "string" ? payload.note : undefined,
    };
  }
  if (isTwinPassSimulation(payload)) {
    return { as_of: payload.as_of, passes: [payload] };
  }
  return invalid("시뮬레이션");
}

const optStr = (v: unknown): string | null => (typeof v === "string" ? v : null);
const optNum = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

function parseLifeHorizon(v: unknown): TwinHorizon | null {
  if (!isObj(v) || typeof v.horizon_days !== "number") return null;
  return {
    horizon_days: v.horizon_days,
    weekly_uses: optNum(v.weekly_uses),
    used_sessions: optNum(v.used_sessions),
    unused_sessions: optNum(v.unused_sessions),
    expiring_sessions: optNum(v.expiring_sessions),
    unused_expiry_value_krw: optNum(v.unused_expiry_value_krw),
    expires_within_horizon: typeof v.expires_within_horizon === "boolean" ? v.expires_within_horizon : null,
    basis: optStr(v.basis) ?? "",
  };
}

function parseLifeComparison(v: unknown): LifeScenarioComparison | null {
  if (!isObj(v) || typeof v.horizon_days !== "number") return null;
  const baseline = parseLifeHorizon(v.baseline);
  const changed = parseLifeHorizon(v.changed);
  if (!baseline || !changed) return null;
  const direction =
    v.direction === "more_loss" || v.direction === "less_loss" || v.direction === "same" ? v.direction : null;
  return {
    horizon_days: v.horizon_days,
    baseline,
    changed,
    delta_unused_sessions: optNum(v.delta_unused_sessions),
    delta_unused_expiry_value_krw: optNum(v.delta_unused_expiry_value_krw),
    direction,
  };
}

function parseLifePass(v: unknown): LifeScenarioPass | null {
  if (!isObj(v) || typeof v.pass_id !== "string") return null;
  const status = v.status === "ok" ? "ok" : v.status === "unknown" ? "unknown" : null;
  if (status === null) return null;
  // 단건 응답은 comparison({ "30": …, "60": …, "90": … }), 목록은 comparisons([…])로 온다. 둘 다 기간 순으로 맞춘다.
  const rawComparisons: unknown[] = Array.isArray(v.comparisons)
    ? v.comparisons
    : isObj(v.comparison)
      ? Object.values(v.comparison)
      : [];
  const comparisons: LifeScenarioComparison[] = [];
  for (const raw of rawComparisons) {
    const comparison = parseLifeComparison(raw);
    if (!comparison) return null;
    comparisons.push(comparison);
  }
  comparisons.sort((a, b) => a.horizon_days - b.horizon_days);
  // status=ok인데 비교 숫자가 하나도 없으면 0원으로 지어내지 않고 응답 오류로 거절한다.
  if (status === "ok" && comparisons.length === 0) return null;
  return {
    pass_id: v.pass_id,
    product_name: optStr(v.product_name) ?? "",
    as_of: optStr(v.as_of) ?? "",
    expires_on: optStr(v.expires_on),
    days_left: optNum(v.days_left),
    total_sessions: optNum(v.total_sessions),
    used_sessions: optNum(v.used_sessions),
    remaining_sessions: optNum(v.remaining_sessions),
    price_krw: optNum(v.price_krw),
    baseline_weekly_uses: optNum(v.baseline_weekly_uses),
    pace_source: optStr(v.pace_source) ?? "",
    pace_basis: optStr(v.pace_basis) ?? "",
    status,
    reason: optStr(v.reason),
    message: optStr(v.message),
    changes_weekly_uses: optNum(v.changes_weekly_uses),
    comparisons,
  };
}

/**
 * POST /api/twin/life-scenarios 응답을 맞춘다.
 * - pass_id가 있으면 단건(최상위에 pass_id·comparison), 없으면 {passes:[…]} 목록이다.
 * - 계산 불가(status="unknown")는 비교가 없어도 받아들이고, 숫자를 지어내지 않는다.
 */
export function normalizeLifeScenarios(payload: unknown): LifeScenariosResult {
  if (
    !isObj(payload) ||
    typeof payload.as_of !== "string" ||
    !Array.isArray(payload.changes) ||
    typeof payload.combined_weekly_factor !== "number" ||
    !Array.isArray(payload.horizons)
  ) {
    invalid("생활 변화 시나리오");
  }
  const changes: LifeChangeApplied[] = payload.changes.map((c) => {
    if (!isObj(c) || typeof c.kind !== "string" || typeof c.label !== "string" || typeof c.weekly_factor !== "number") {
      invalid("생활 변화 시나리오");
    }
    return {
      kind: c.kind,
      label: c.label,
      weekly_factor: c.weekly_factor,
      why: optStr(c.why) ?? "",
      assumption: optStr(c.assumption) ?? "",
    };
  });
  const horizons = payload.horizons.filter((h): h is number => typeof h === "number");
  let passes: LifeScenarioPass[];
  if (Array.isArray(payload.passes)) {
    passes = payload.passes.map((p) => parseLifePass(p) ?? invalid("생활 변화 시나리오"));
  } else if (typeof payload.pass_id === "string") {
    passes = [parseLifePass(payload) ?? invalid("생활 변화 시나리오")];
  } else {
    return invalid("생활 변화 시나리오");
  }
  return {
    as_of: payload.as_of,
    changes,
    combined_weekly_factor: payload.combined_weekly_factor,
    horizons,
    note: optStr(payload.note) ?? "",
    passes,
  };
}

function parseFlag(v: unknown): MarketFlag | null {
  if (!isObj(v) || typeof v.code !== "string" || typeof v.label !== "string") return null;
  return { code: v.code, label: v.label };
}

function parseCheckLink(v: unknown): MarketCheckLink | null {
  if (!isObj(v)) return null;
  return {
    attached: v.attached === true,
    check_id: optStr(v.check_id),
    share_token: optStr(v.share_token),
    summary: isObj(v.summary) ? v.summary : undefined,
    masked: typeof v.masked === "boolean" ? v.masked : undefined,
  };
}

function parseListing(v: unknown): MarketListing {
  if (!isObj(v) || typeof v.listing_id !== "string" || typeof v.industry !== "string" || typeof v.region !== "string") {
    invalid("매물");
  }
  const flags = Array.isArray(v.flags) ? v.flags.map(parseFlag).filter((f): f is MarketFlag => f !== null) : [];
  return {
    listing_id: v.listing_id,
    kind: optStr(v.kind) ?? undefined,
    status: optStr(v.status) ?? "active",
    industry: v.industry,
    region: v.region,
    district: optStr(v.district),
    neighborhood: optStr(v.neighborhood),
    approx_lat: optNum(v.approx_lat),
    approx_lng: optNum(v.approx_lng),
    distance_km: optNum(v.distance_km),
    business_name: optStr(v.business_name),
    branch: optStr(v.branch),
    remaining_sessions: optNum(v.remaining_sessions),
    total_sessions: optNum(v.total_sessions),
    price: optNum(v.price),
    asking_price: optNum(v.asking_price),
    original_price: optNum(v.original_price),
    actual_price: optNum(v.actual_price),
    price_per_session: optNum(v.price_per_session),
    price_per_month: optNum(v.price_per_month),
    expires_on: optStr(v.expires_on),
    days_left: optNum(v.days_left),
    transfer_fee: optNum(v.transfer_fee),
    transfer_fee_known: v.transfer_fee_known === true,
    created_at: optStr(v.created_at),
    updated_at: optStr(v.updated_at),
    flags,
    check: parseCheckLink(v.check),
    description: optStr(v.description),
    is_mine: v.is_mine === true,
    is_public: v.is_public === true,
  };
}

function parseRole(v: unknown): DealRole {
  if (v !== "seller" && v !== "buyer") invalid("거래 역할");
  return v;
}

function parseApplication(v: unknown): MarketApplication {
  if (!isObj(v) || typeof v.application_id !== "string" || typeof v.listing_id !== "string") invalid("신청");
  if (v.status !== "pending" && v.status !== "accepted" && v.status !== "rejected") invalid("신청 상태");
  return {
    application_id: v.application_id,
    listing_id: v.listing_id,
    listing: v.listing ? parseListing(v.listing) : null,
    my_role: parseRole(v.my_role),
    status: v.status,
    message: optStr(v.message),
    chat_id: optStr(v.chat_id),
    created_at: optStr(v.created_at),
  };
}

function parseChat(v: unknown): MarketChat {
  if (!isObj(v) || typeof v.chat_id !== "string" || typeof v.application_id !== "string") invalid("대화방");
  return {
    chat_id: v.chat_id,
    application_id: v.application_id,
    listing: v.listing ? parseListing(v.listing) : null,
    my_role: parseRole(v.my_role),
    blocked: v.blocked === true,
    blocked_by_me: v.blocked_by_me === true,
  };
}

function parseMessage(v: unknown): MarketMessage {
  if (!isObj(v) || typeof v.message_id !== "string" || typeof v.body !== "string") invalid("메시지");
  return { message_id: v.message_id, sender: parseRole(v.sender), is_mine: v.is_mine === true, body: v.body, created_at: optStr(v.created_at) };
}

function parseConversation(data: unknown): MarketConversation {
  if (!isObj(data) || !Array.isArray(data.items)) invalid("대화");
  return { chat: parseChat(data.chat), items: data.items.map(parseMessage) };
}

/** 양쪽 확인 여부. 값이 없으면 '확인 안 함'으로만 읽고 확인한 것으로 채우지 않는다. */
function parseBoth(v: unknown, key: string): Record<DealRole, boolean> {
  const one = (role: DealRole) => isObj(v) && isObj(v[role]) && (v[role] as Record<string, unknown>)[key] === true;
  return { seller: one("seller"), buyer: one("buyer") };
}

function parseNegotiation(v: unknown): MarketNegotiation {
  if (!isObj(v) || typeof v.negotiation_id !== "string" || typeof v.application_id !== "string") invalid("협의");
  if (v.status !== "pending_human_approval" && v.status !== "agreed" && v.status !== "declined") invalid("협의 상태");
  const proposed = isObj(v.agreement) ? optNum(v.agreement.proposed_price) : null;
  if (proposed === null) invalid("합의안 금액");
  return {
    negotiation_id: v.negotiation_id,
    application_id: v.application_id,
    my_role: parseRole(v.my_role),
    status: v.status,
    is_final: v.is_final === true,
    asking_price: optNum(v.asking_price),
    proposed_price: proposed,
    agreed_price: optNum(v.agreed_price),
    approved: parseBoth(v.approvals, "approved"),
    messages: Array.isArray(v.messages)
      ? v.messages.filter(isObj).map((m) => ({ from: optStr(m.from) ?? "", price: optNum(m.price), message: optStr(m.message) ?? "" }))
      : [],
  };
}

function parseHandover(v: unknown): MarketHandover {
  if (!isObj(v) || typeof v.handover_id !== "string" || typeof v.application_id !== "string") invalid("인계");
  return {
    handover_id: v.handover_id,
    application_id: v.application_id,
    my_role: parseRole(v.my_role),
    completed: v.completed === true,
    confirmed: parseBoth(v.confirmations, "confirmed"),
    completed_at: optStr(v.completed_at),
  };
}

function parseFavorites(data: unknown): FavoriteList {
  const { items, meta } = parseItems(data, "찜", (v) => (isObj(v) ? optStr(v.listing_id) : null));
  const failed = Array.isArray(meta.errors) ? meta.errors.filter(isObj).map((e) => optStr(e.item)) : [];
  const ids = (list: (string | null)[]) => list.filter((x): x is string => !!x);
  return { listing_ids: ids(items), failed: ids(failed) };
}

function parseTicket(v: unknown): SupportTicket {
  if (!isObj(v) || typeof v.ticket_id !== "string" || typeof v.status !== "string") invalid("문의");
  return {
    ticket_id: v.ticket_id,
    category: optStr(v.category) ?? "other",
    subject: optStr(v.subject) ?? "",
    body: optStr(v.body) ?? "",
    status: v.status,
    sla_due_at: optStr(v.sla_due_at),
    created_at: optStr(v.created_at),
    replies: Array.isArray(v.events)
      ? v.events.filter(isObj).flatMap((e) => (typeof e.reply === "string" && e.reply ? [{ reply: e.reply, at: optStr(e.at) }] : []))
      : [],
  };
}

function parseReport(v: unknown): AbuseReport {
  if (!isObj(v) || typeof v.report_id !== "string" || typeof v.status !== "string") invalid("신고");
  return {
    report_id: v.report_id,
    target_id: optStr(v.target_id),
    reason: optStr(v.reason) ?? "",
    status: v.status,
    sla_due_at: optStr(v.sla_due_at),
    created_at: optStr(v.created_at),
  };
}

function parseAdminItem(v: unknown, open: boolean): AdminInboxItem {
  if (!isObj(v) || typeof v.status !== "string") invalid("접수 건");
  const isTicket = typeof v.ticket_id === "string";
  const id = isTicket ? v.ticket_id : v.report_id;
  if (typeof id !== "string") invalid("접수 건");
  const events = Array.isArray(v.events) ? v.events.filter(isObj) : [];
  return {
    kind: isTicket ? "ticket" : "report",
    id,
    title: optStr(isTicket ? v.subject : v.reason) ?? "",
    body: optStr(isTicket ? v.body : v.details) ?? "",
    category: optStr(v.category) ?? "other",
    status: v.status,
    open,
    flow: optStr(v.flow),
    target_type: optStr(v.target_type),
    target_id: optStr(v.target_id),
    owner_kind: optStr(v.owner_kind) ?? "",
    anonymized: v.anonymized === true,
    sla_due_at: optStr(v.sla_due_at),
    created_at: optStr(v.created_at),
    replies: events.flatMap((e) => {
      const text = optStr(isTicket ? e.reply : e.resolution);
      return text ? [{ text, at: optStr(e.at) }] : [];
    }),
  };
}

function parseAdminInbox(data: unknown): AdminInbox {
  if (!isObj(data) || !Array.isArray(data.open) || !Array.isArray(data.done)) invalid("접수 목록");
  return {
    open: data.open.map((v) => parseAdminItem(v, true)),
    done: data.done.map((v) => parseAdminItem(v, false)),
    done_total: typeof data.done_total === "number" ? data.done_total : data.done.length,
  };
}

function parseWanted(v: unknown): MarketWanted {
  if (!isObj(v) || typeof v.wanted_id !== "string" || typeof v.industry !== "string" || typeof v.region !== "string") {
    invalid("양수 희망");
  }
  return {
    wanted_id: v.wanted_id,
    kind: optStr(v.kind) ?? undefined,
    status: optStr(v.status) ?? "active",
    industry: v.industry,
    region: v.region,
    district: optStr(v.district),
    neighborhood: optStr(v.neighborhood),
    max_budget: optNum(v.max_budget),
    min_remaining_sessions: optNum(v.min_remaining_sessions),
    max_price_per_session: optNum(v.max_price_per_session),
    min_days_left: optNum(v.min_days_left),
    created_at: optStr(v.created_at),
    updated_at: optStr(v.updated_at),
    description: optStr(v.description),
    is_mine: v.is_mine === true,
    match_consent: v.match_consent === true,
  };
}

function parseMatch(v: unknown): MarketMatch {
  if (!isObj(v) || typeof v.listing_id !== "string" || typeof v.wanted_id !== "string" || typeof v.score !== "number") {
    invalid("매칭");
  }
  return {
    listing_id: v.listing_id,
    wanted_id: v.wanted_id,
    score: v.score,
    max_score: typeof v.max_score === "number" ? v.max_score : 100,
    breakdown: isObj(v.breakdown) ? (v.breakdown as Record<string, number>) : {},
    reasons: Array.isArray(v.reasons) ? v.reasons.filter((r): r is string => typeof r === "string") : [],
    listing: parseListing(v.listing),
    wanted: parseWanted(v.wanted),
  };
}

function parseItems<T>(data: unknown, what: string, mapItem: (v: unknown) => T): { items: T[]; meta: Record<string, unknown> } {
  if (!Array.isArray(data) && !(isObj(data) && Array.isArray(data.items))) invalid(what);
  const raw = Array.isArray(data) ? data : (data as Record<string, unknown>).items as unknown[];
  const meta = Array.isArray(data) ? {} : (data as Record<string, unknown>);
  return { items: raw.map(mapItem), meta };
}

function parseStats(v: unknown): MarketStats | null {
  if (!isObj(v) || typeof v.median !== "number" || typeof v.min !== "number" || typeof v.max !== "number") return null;
  return {
    median: v.median,
    min: v.min,
    max: v.max,
    sample_count: typeof v.sample_count === "number" ? v.sample_count : 0,
  };
}

function parsePriceGroup(v: unknown): MarketPriceGroup {
  if (!isObj(v) || typeof v.region !== "string" || typeof v.industry !== "string" || typeof v.sample_count !== "number") {
    invalid("지역 시세");
  }
  const per = parseStats(v.price_per_session);
  const total = parseStats(v.asking_price);
  const range = isObj(v.range_price_per_session) ? v.range_price_per_session : null;
  if (!per || !total || !range || typeof range.min !== "number" || typeof range.max !== "number") invalid("지역 시세");
  return {
    region: v.region,
    industry: v.industry,
    sample_count: v.sample_count,
    price_per_session: per,
    asking_price: total,
    median_price_per_session: typeof v.median_price_per_session === "number" ? v.median_price_per_session : per.median,
    range_price_per_session: { min: range.min, max: range.max },
    basis: optStr(v.basis),
  };
}

function parseMarketPrices(data: unknown): MarketPrices {
  if (!isObj(data) || (data.status !== "ok" && data.status !== "insufficient_data") || !Array.isArray(data.groups)) {
    invalid("지역 시세");
  }
  if (typeof data.sample_count !== "number" || typeof data.as_of !== "string") invalid("지역 시세");
  return {
    status: data.status,
    reason: optStr(data.reason),
    sample_count: data.sample_count,
    as_of: data.as_of,
    groups: data.groups.map(parsePriceGroup),
    note: optStr(data.note),
  };
}

/* ────────────────────────────── 가족·결제 응답 정리 ────────────────────────────── */

const FAMILY_SCOPES: FamilyScope[] = ["business_name", "product_name", "expires_on", "remaining_sessions", "used_sessions", "last_used_on"];

function parseFamilyScopes(v: unknown): FamilyScope[] {
  if (!Array.isArray(v)) return [];
  return v.filter((s): s is FamilyScope => typeof s === "string" && (FAMILY_SCOPES as string[]).includes(s));
}

function parseFamilyMember(v: unknown): FamilyMember {
  if (!isObj(v) || typeof v.member_id !== "string" || typeof v.family_id !== "string") invalid("가족 구성원");
  return {
    member_id: v.member_id,
    family_id: v.family_id,
    alias: optStr(v.alias),
    relationship: optStr(v.relationship),
    role: optStr(v.role) ?? "member",
    status: optStr(v.status) ?? "active",
    joined_at: optStr(v.joined_at),
    updated_at: optStr(v.updated_at),
    removed_at: optStr(v.removed_at),
    is_minor: v.is_minor === true,
    guardian_member_id: optStr(v.guardian_member_id),
  };
}

function parseFamilyShare(v: unknown): FamilyShare {
  if (!isObj(v) || typeof v.share_id !== "string" || typeof v.pass_id !== "string" || typeof v.member_id !== "string") {
    invalid("가족 공유");
  }
  const permission = v.permission === "read_usage" ? "read_usage" : "read_only";
  return {
    share_id: v.share_id,
    family_id: typeof v.family_id === "string" ? v.family_id : "",
    pass_id: v.pass_id,
    owner_member_id: optStr(v.owner_member_id),
    member_id: v.member_id,
    permission,
    scopes: parseFamilyScopes(v.scopes),
    status: optStr(v.status) ?? "active",
    version: typeof v.version === "number" ? v.version : 1,
    created_at: optStr(v.created_at),
    updated_at: optStr(v.updated_at),
    revoked_at: optStr(v.revoked_at),
    can_record_usage: v.can_record_usage === true,
  };
}

function parseFamilyGroup(v: unknown): FamilyGroup {
  if (!isObj(v) || typeof v.family_id !== "string" || typeof v.my_member_id !== "string") invalid("가족 그룹");
  return {
    family_id: v.family_id,
    name: optStr(v.name),
    role: optStr(v.role) ?? "member",
    my_member_id: v.my_member_id,
    my_alias: optStr(v.my_alias),
    owner_member_id: optStr(v.owner_member_id),
    created_at: optStr(v.created_at),
    updated_at: optStr(v.updated_at),
    member_count: typeof v.member_count === "number" ? v.member_count : Array.isArray(v.members) ? v.members.length : 0,
    members: Array.isArray(v.members) ? v.members.map(parseFamilyMember) : [],
    shares: Array.isArray(v.shares) ? v.shares.map(parseFamilyShare) : [],
    shared_with_me: Array.isArray(v.shared_with_me) ? (v.shared_with_me.filter(isObj) as Record<string, unknown>[]) : [],
  };
}

function parseFamilyOverview(data: unknown): FamilyOverview {
  if (!isObj(data) || !Array.isArray(data.groups)) invalid("가족 요약");
  const groups = data.groups.map(parseFamilyGroup);
  return { count: typeof data.count === "number" ? data.count : groups.length, groups, as_of: optStr(data.as_of) };
}

function parseBillingPlans(data: unknown): BillingPlans {
  if (!isObj(data) || !Array.isArray(data.plans)) invalid("요금제");
  const plans: BillingPlan[] = data.plans.map((p) => {
    if (!isObj(p) || typeof p.plan_id !== "string" || typeof p.name !== "string" || typeof p.price_krw !== "number") {
      invalid("요금제");
    }
    return {
      plan_id: p.plan_id,
      name: p.name,
      kind: optStr(p.kind) ?? "one_time",
      price_krw: p.price_krw,
      period: optStr(p.period),
      tier: optStr(p.tier),
      hypothesis: p.hypothesis === true,
      includes: Array.isArray(p.includes) ? p.includes.filter((x): x is string => typeof x === "string") : [],
      note: optStr(p.note),
      max_members: optNum(p.max_members) ?? undefined,
    };
  });
  return {
    plans,
    plan_count: typeof data.plan_count === "number" ? data.plan_count : plans.length,
    currency: optStr(data.currency) ?? undefined,
    payment_test_mode: data.payment_test_mode === true,
    real_pg_connected: data.real_pg_connected === true,
    billing_provider: optStr(data.billing_provider),
    payment_gate: isObj(data.payment_gate)
      ? {
          payment_configured: data.payment_gate.payment_configured === true,
          real_pg_connected: data.payment_gate.real_pg_connected === true,
          note: optStr(data.payment_gate.note) ?? undefined,
        }
      : undefined,
    prices_are_hypothesis: data.prices_are_hypothesis === true,
    note: optStr(data.note),
  };
}

function parseBillingPaymentRow(v: unknown): BillingPayment {
  if (!isObj(v) || typeof v.payment_id !== "string" || typeof v.amount_krw !== "number") invalid("결제 내역");
  return {
    payment_id: v.payment_id,
    plan_id: optStr(v.plan_id) ?? "",
    plan_name: optStr(v.plan_name),
    kind: optStr(v.kind),
    amount_krw: v.amount_krw,
    currency: optStr(v.currency) ?? undefined,
    status: optStr(v.status) ?? "pending",
    status_label: optStr(v.status_label),
    refunded_krw: optNum(v.refunded_krw) ?? 0,
    refundable_krw: optNum(v.refundable_krw) ?? 0,
    test_mode: v.test_mode === true,
    real_payment: v.real_payment === true,
    pg_provider: optStr(v.pg_provider),
    created_at: optStr(v.created_at),
    paid_at: optStr(v.paid_at),
    cancelled_at: optStr(v.cancelled_at),
    refunded_at: optStr(v.refunded_at),
    note: optStr(v.note),
  };
}

function parseBillingPaymentList(data: unknown): BillingPaymentList {
  if (!isObj(data) || !Array.isArray(data.payments)) invalid("결제 내역");
  const payments = data.payments.map(parseBillingPaymentRow);
  return {
    count: typeof data.count === "number" ? data.count : payments.length,
    payments,
    total_paid_krw: optNum(data.total_paid_krw) ?? 0,
    total_refunded_krw: optNum(data.total_refunded_krw) ?? 0,
    net_paid_krw: optNum(data.net_paid_krw) ?? 0,
    note: optStr(data.note),
    payment_test_mode: data.payment_test_mode === true,
    real_pg_connected: data.real_pg_connected === true,
  };
}

function parseBillingSubscription(v: unknown): BillingSubscription {
  if (!isObj(v) || typeof v.subscription_id !== "string") invalid("구독");
  return {
    subscription_id: v.subscription_id,
    plan_id: optStr(v.plan_id) ?? "",
    plan_name: optStr(v.plan_name),
    status: optStr(v.status) ?? "active",
    monthly_price_krw: optNum(v.monthly_price_krw),
    started_on: optStr(v.started_on),
    current_period_end: optStr(v.current_period_end),
    next_billing_on: optStr(v.next_billing_on),
    access_until: optStr(v.access_until),
    cancel_at_period_end: v.cancel_at_period_end === true,
    cancelled_at: optStr(v.cancelled_at),
    test_mode: v.test_mode === true,
    created_at: optStr(v.created_at),
  };
}

function parseBillingSubscriptionList(data: unknown): BillingSubscriptionList {
  if (!isObj(data) || !Array.isArray(data.subscriptions)) invalid("구독");
  const subscriptions = data.subscriptions.map(parseBillingSubscription);
  return {
    count: typeof data.count === "number" ? data.count : subscriptions.length,
    subscriptions,
    payment_test_mode: data.payment_test_mode === true,
    real_pg_connected: data.real_pg_connected === true,
  };
}

function parseRefundContent(v: unknown): RefundContentInfo {
  if (!isObj(v)) return {};
  return {
    kind: optStr(v.kind),
    content_id: optStr(v.content_id),
    linked_at: optStr(v.linked_at),
    viewed: v.viewed === true,
    viewed_at: optStr(v.viewed_at),
    views: optNum(v.views) ?? 0,
  };
}

function parseRefundEligibility(data: unknown): RefundEligibility {
  if (!isObj(data) || typeof data.payment_id !== "string" || typeof data.allowed !== "boolean") {
    invalid("환불 가능 여부");
  }
  return {
    payment_id: data.payment_id,
    plan_id: optStr(data.plan_id),
    status: optStr(data.status) ?? "",
    status_label: optStr(data.status_label),
    allowed: data.allowed,
    decision: optStr(data.decision) ?? "",
    reason_code: optStr(data.reason_code),
    reason: optStr(data.reason),
    http_status: optNum(data.http_status) ?? undefined,
    amount_krw: optNum(data.amount_krw) ?? 0,
    refunded_krw: optNum(data.refunded_krw) ?? 0,
    refundable_krw: optNum(data.refundable_krw) ?? 0,
    refund_amount_krw: optNum(data.refund_amount_krw) ?? 0,
    paid_at: optStr(data.paid_at),
    window_minutes: optNum(data.window_minutes) ?? 5,
    window_closes_at: optStr(data.window_closes_at),
    seconds_remaining: optNum(data.seconds_remaining) ?? 0,
    policy_version: optStr(data.policy_version),
    content: parseRefundContent(data.content),
    test_mode: data.test_mode === true,
    real_payment: data.real_payment === true,
    request_endpoint: optStr(data.request_endpoint),
  };
}

function parseRefundRequestResult(data: unknown): RefundRequestResult {
  if (!isObj(data) || typeof data.payment_id !== "string" || typeof data.status !== "string") {
    invalid("환불 신청 결과");
  }
  const rr = isObj(data.refund_request) ? data.refund_request : null;
  const last = isObj(data.last_refund) ? data.last_refund : null;
  return {
    payment_id: data.payment_id,
    status: data.status,
    status_label: optStr(data.status_label),
    refunded_krw: optNum(data.refunded_krw) ?? 0,
    refundable_krw: optNum(data.refundable_krw) ?? undefined,
    refund_request: rr
      ? {
          allowed: rr.allowed === true,
          amount_krw: optNum(rr.amount_krw) ?? 0,
          real_refund: rr.real_refund === true,
          policy_version: optStr(rr.policy_version),
          provider: optStr(rr.provider),
        }
      : null,
    last_refund: last
      ? {
          refund_id: optStr(last.refund_id),
          amount_krw: optNum(last.amount_krw) ?? undefined,
          real_refund: last.real_refund === true,
          provider_cancel_id: optStr(last.provider_cancel_id),
        }
      : null,
    note: optStr(data.note),
  };
}

function parseShareEventResult(data: unknown): ShareEventResult {
  if (!isObj(data) || typeof data.event_id !== "string") invalid("공유 유입 기록");
  return {
    event_id: data.event_id,
    token: optStr(data.token) ?? undefined,
    stage: optStr(data.stage) ?? undefined,
    created: data.created === true,
    duplicate: data.duplicate === true,
    at: optStr(data.at) ?? undefined,
  };
}

function parseExperimentAssignment(data: unknown): ExperimentAssignment {
  if (!isObj(data) || typeof data.experiment !== "string" || (data.variant !== "A" && data.variant !== "B")) {
    invalid("실험 배정");
  }
  return {
    experiment: data.experiment,
    subject_id: optStr(data.subject_id) ?? "",
    variant: data.variant,
    assigned_at: optStr(data.assigned_at),
    exposures: optNum(data.exposures) ?? 0,
    converted: data.converted === true,
    created: data.created === true,
    sticky: data.sticky === true,
  };
}

function parseExperimentExposureResult(data: unknown): ExperimentExposureResult {
  if (!isObj(data) || typeof data.experiment !== "string") invalid("실험 노출 기록");
  return {
    experiment: data.experiment,
    variant: optStr(data.variant) ?? undefined,
    exposure_count: optNum(data.exposure_count) ?? 0,
    created: data.created === true,
    duplicate: data.duplicate === true,
  };
}

function parseExperimentConversionResult(data: unknown): ExperimentConversionResult {
  if (!isObj(data) || typeof data.experiment !== "string") invalid("실험 전환 기록");
  return {
    experiment: data.experiment,
    variant: optStr(data.variant) ?? undefined,
    converted: data.converted === true,
    created: data.created === true,
  };
}

function parsePartnerOffer(v: unknown): PartnerOffer {
  if (!isObj(v) || typeof v.offer_id !== "string") invalid("제휴 항목");
  return {
    offer_id: v.offer_id,
    vendor_name: optStr(v.vendor_name),
    title: optStr(v.title),
    industry: optStr(v.industry),
    region: optStr(v.region),
    district: optStr(v.district),
    neighborhood: optStr(v.neighborhood),
    price: optNum(v.price),
    link: optStr(v.link),
    is_affiliate: v.is_affiliate === true,
    affiliate_label: optStr(v.affiliate_label),
    label: optStr(v.label),
    hidden: v.hidden === true,
    created_at: optStr(v.created_at),
  };
}

function parsePartnerOfferList(data: unknown): PartnerOfferList {
  if (!isObj(data) || !Array.isArray(data.items)) invalid("제휴 항목 목록");
  const items = data.items.map(parsePartnerOffer);
  return {
    count: optNum(data.count) ?? items.length,
    items,
    disclosure: optStr(data.disclosure),
    label_policy: optStr(data.label_policy),
  };
}

function parsePartnerEventResult(data: unknown): PartnerEventResult {
  if (!isObj(data) || typeof data.event_id !== "string") invalid("제휴 기록");
  return {
    event_id: data.event_id,
    offer_id: optStr(data.offer_id) ?? undefined,
    event_type: optStr(data.event_type) ?? undefined,
    created: data.created === true,
    duplicate: data.duplicate === true,
    at: optStr(data.at),
    affiliate_label: optStr(data.affiliate_label),
  };
}

function parsePartnerStats(data: unknown): PartnerStats {
  if (!isObj(data) || typeof data.offer_id !== "string") invalid("제휴 통계");
  return {
    offer_id: data.offer_id,
    clicks: optNum(data.clicks) ?? 0,
    unique_click_visitors: optNum(data.unique_click_visitors) ?? 0,
    bookings: optNum(data.bookings) ?? 0,
    conversion_rate: optNum(data.conversion_rate),
    last_click_at: optStr(data.last_click_at),
    last_booking_at: optStr(data.last_booking_at),
    events: Array.isArray(data.events)
      ? data.events.filter(isObj).map((e) => ({
          event_id: optStr(e.event_id) ?? undefined,
          event_type: optStr(e.event_type) ?? undefined,
          at: optStr(e.at),
          note: optStr(e.note),
        }))
      : [],
  };
}

function parseRateMap(v: unknown): Record<string, number> {
  if (!isObj(v)) return {};
  const out: Record<string, number> = {};
  for (const [k, x] of Object.entries(v)) if (typeof x === "number") out[k] = x;
  return out;
}

function parseAdminAnalyticsDaily(data: unknown): AdminAnalyticsDaily {
  if (!isObj(data) || !Array.isArray(data.daily) || !Array.isArray(data.metrics)) {
    invalid("운영 지표");
  }
  const daily: AdminDailyRow[] = data.daily.filter(isObj).map((row) => {
    const out: AdminDailyRow = { date: optStr(row.date) ?? "" };
    for (const [k, x] of Object.entries(row)) if (k !== "date" && typeof x === "number") out[k] = x;
    return out;
  });
  return {
    days: optNum(data.days) ?? daily.length,
    from: optStr(data.from) ?? "",
    to: optStr(data.to) ?? "",
    timezone: optStr(data.timezone) ?? "Asia/Seoul",
    metrics: data.metrics.filter(isObj).map((m) => ({ key: optStr(m.key) ?? "", label: optStr(m.label) ?? "" })),
    daily,
    totals: parseRateMap(data.totals),
    note: optStr(data.note),
  };
}

function parseAdminShareFunnel(data: unknown): AdminShareFunnel {
  if (!isObj(data) || !isObj(data.counts)) invalid("공유 유입 집계");
  const conv = isObj(data.conversion) ? data.conversion : {};
  const rate = (x: unknown) => (typeof x === "number" ? x : null);
  return {
    share_count: optNum(data.share_count) ?? 0,
    active_share_count: optNum(data.active_share_count) ?? 0,
    event_count: optNum(data.event_count) ?? 0,
    counts: parseRateMap(data.counts),
    conversion: {
      click_to_free: rate(conv.click_to_free),
      free_to_paid: rate(conv.free_to_paid),
      click_to_paid: rate(conv.click_to_paid),
    },
    shares: Array.isArray(data.shares)
      ? data.shares.filter(isObj).map((s) => {
          const c = isObj(s.conversion) ? s.conversion : {};
          return {
            token: optStr(s.token),
            token_suffix: optStr(s.token_suffix),
            check_id: optStr(s.check_id),
            created_at: optStr(s.created_at),
            revoked: s.revoked === true,
            active: s.active === true,
            views: optNum(s.views) ?? 0,
            counts: parseRateMap(s.counts),
            conversion: {
              click_to_free: rate(c.click_to_free),
              free_to_paid: rate(c.free_to_paid),
              click_to_paid: rate(c.click_to_paid),
            },
          };
        })
      : [],
    checks: Array.isArray(data.checks)
      ? data.checks.filter(isObj).map((c) => ({
          check_id: optStr(c.check_id),
          share_count: optNum(c.share_count) ?? 0,
          counts: parseRateMap(c.counts),
        }))
      : [],
    note: optStr(data.note),
  };
}

function parseAdminExperiments(data: unknown): AdminExperiments {
  if (!isObj(data) || !Array.isArray(data.experiments)) invalid("실험 집계");
  const rate = (x: unknown) => (typeof x === "number" ? x : null);
  return {
    experiment_count: optNum(data.experiment_count) ?? data.experiments.length,
    experiments: data.experiments.filter(isObj).map((e) => ({
      experiment: optStr(e.experiment) ?? "",
      groups: Array.isArray(e.groups)
        ? e.groups.filter(isObj).map((g) => ({
            variant: optStr(g.variant) ?? "",
            assigned: optNum(g.assigned) ?? 0,
            exposed: optNum(g.exposed) ?? 0,
            converted: optNum(g.converted) ?? 0,
            conversion_rate: rate(g.conversion_rate),
            exposed_conversion_rate: rate(g.exposed_conversion_rate),
          }))
        : [],
      total_assigned: optNum(e.total_assigned) ?? 0,
      total_exposed: optNum(e.total_exposed) ?? 0,
      total_converted: optNum(e.total_converted) ?? 0,
    })),
    note: optStr(data.note),
  };
}

function parseAdminPartners(data: unknown): AdminPartners {
  if (!isObj(data)) invalid("제휴 집계");
  return {
    event_count: optNum(data.event_count) ?? 0,
    clicks: optNum(data.clicks) ?? 0,
    unique_click_visitors: optNum(data.unique_click_visitors) ?? 0,
    bookings: optNum(data.bookings) ?? 0,
    conversion_rate: typeof data.conversion_rate === "number" ? data.conversion_rate : null,
    offers: Array.isArray(data.offers)
      ? data.offers.filter(isObj).map((o) => ({
          offer_id: optStr(o.offer_id) ?? "",
          vendor_name: optStr(o.vendor_name),
          title: optStr(o.title),
          clicks: optNum(o.clicks) ?? 0,
          bookings: optNum(o.bookings) ?? 0,
          conversion_rate: typeof o.conversion_rate === "number" ? o.conversion_rate : null,
        }))
      : [],
    days: Array.isArray(data.days)
      ? data.days.filter(isObj).map((d) => ({
          day: optStr(d.day) ?? "",
          clicks: optNum(d.clicks) ?? 0,
          bookings: optNum(d.bookings) ?? 0,
        }))
      : [],
    note: optStr(data.note),
  };
}

function parseAdminAnalyticsOverview(data: unknown): AdminAnalyticsOverview {
  if (!isObj(data) || !isObj(data.daily) || !isObj(data.share_funnel) || !isObj(data.experiments)) {
    invalid("운영 분석");
  }
  return {
    generated_at: optStr(data.generated_at),
    daily: parseAdminAnalyticsDaily(data.daily),
    share_funnel: parseAdminShareFunnel(data.share_funnel),
    experiments: parseAdminExperiments(data.experiments),
    partners: parseAdminPartners(data.partners),
  };
}

const RECONCILIATION_CLASSIFICATIONS: ReconciliationClassification[] = ["matched", "amount_mismatch", "internal_missing", "pg_missing"];

function parseReconciliationRow(v: unknown): ReconciliationRow {
  if (!isObj(v) || typeof v.payment_id !== "string" || typeof v.classification !== "string") {
    invalid("정산 대조 행");
  }
  if (!(RECONCILIATION_CLASSIFICATIONS as string[]).includes(v.classification)) invalid("정산 대조 분류");
  const classification = v.classification as ReconciliationClassification;
  return {
    payment_id: v.payment_id,
    pg_tx_id: optStr(v.pg_tx_id),
    classification,
    label: optStr(v.label) ?? classification,
    settlement_amount_krw: optNum(v.settlement_amount_krw),
    internal_amount_krw: optNum(v.internal_amount_krw),
    difference_krw: optNum(v.difference_krw),
    internal_payment_id: optStr(v.internal_payment_id),
    internal_status: optStr(v.internal_status),
    internal_refunded_krw: optNum(v.internal_refunded_krw) ?? 0,
    internal_test_mode: v.internal_test_mode === true,
    matched_by: optStr(v.matched_by),
    settled_at: optStr(v.settled_at),
    note: optStr(v.note),
  };
}

function parseReconciliationSummary(v: unknown): ReconciliationSummary {
  if (!isObj(v)) invalid("정산 대조 요약");
  const n = (k: string) => optNum(v[k]) ?? 0;
  return {
    settlement_row_count: n("settlement_row_count"),
    internal_paid_count: n("internal_paid_count"),
    matched_count: n("matched_count"),
    amount_mismatch_count: n("amount_mismatch_count"),
    internal_missing_count: n("internal_missing_count"),
    pg_missing_count: n("pg_missing_count"),
    needs_review_count: n("needs_review_count"),
    settlement_total_krw: n("settlement_total_krw"),
    internal_total_krw: n("internal_total_krw"),
    matched_total_krw: n("matched_total_krw"),
    difference_krw: n("difference_krw"),
    unmatched_amount_difference_krw: n("unmatched_amount_difference_krw"),
  };
}

function parseReconciliationRun(data: unknown): ReconciliationRun {
  if (!isObj(data) || typeof data.run_id !== "string" || typeof data.batch_id !== "string") {
    invalid("정산 대조 결과");
  }
  const counts = isObj(data.counts) ? data.counts : {};
  return {
    run_id: data.run_id,
    batch_id: data.batch_id,
    executed_at: optStr(data.executed_at) ?? "",
    summary: parseReconciliationSummary(data.summary),
    counts: {
      matched: optNum(counts.matched) ?? 0,
      amount_mismatch: optNum(counts.amount_mismatch) ?? 0,
      internal_missing: optNum(counts.internal_missing) ?? 0,
      pg_missing: optNum(counts.pg_missing) ?? 0,
    },
    rows: Array.isArray(data.rows) ? data.rows.map(parseReconciliationRow) : [],
    notes: Array.isArray(data.notes) ? data.notes.filter((x): x is string => typeof x === "string") : [],
    pg_api_called: data.pg_api_called === true,
    hypothesis: data.hypothesis === true,
  };
}

function parseSettlementBatch(v: unknown): SettlementBatchSummary {
  if (!isObj(v) || typeof v.batch_id !== "string") invalid("정산 배치");
  return {
    batch_id: v.batch_id,
    filename: optStr(v.filename),
    row_count: optNum(v.row_count) ?? 0,
    total_krw: optNum(v.total_krw) ?? 0,
    uploaded_at: optStr(v.uploaded_at),
    uploaded_by: optStr(v.uploaded_by),
  };
}

function parseSettlementUpload(data: unknown): SettlementUploadResult {
  return {
    ...parseSettlementBatch(data),
    created: isObj(data) && data.created === true,
    duplicate: isObj(data) && data.duplicate === true,
    note: isObj(data) ? optStr(data.note) : null,
  };
}

function parseReconciliationOverview(data: unknown): ReconciliationOverview {
  if (!isObj(data) || !Array.isArray(data.batches)) invalid("정산 대사 요약");
  return {
    generated_at: optStr(data.generated_at) ?? "",
    billing_provider: optStr(data.billing_provider) ?? "none",
    payment_connected: data.payment_connected === true,
    internal_paid_count: optNum(data.internal_paid_count) ?? 0,
    internal_test_mode_count: optNum(data.internal_test_mode_count) ?? 0,
    settlement_batch_count: optNum(data.settlement_batch_count) ?? data.batches.length,
    batches: data.batches.map(parseSettlementBatch),
    latest_run: isObj(data.latest_run) ? parseReconciliationRun(data.latest_run) : null,
    hypothesis: data.hypothesis === true,
    pg_api_called: data.pg_api_called === true,
    note: optStr(data.note),
  };
}

function parseBillingKeyReadiness(data: unknown): BillingKeyReadiness {
  if (!isObj(data)) invalid("빌링키 준비 상태");
  return {
    billing_provider: optStr(data.billing_provider) ?? "none",
    payment_connected: data.payment_connected === true,
    payment_test_mode: data.payment_test_mode === true,
    billing_key_available: data.billing_key_available === true,
    auto_renew_available: data.auto_renew_available === true,
    missing_env: Array.isArray(data.missing_env) ? data.missing_env.filter((x): x is string => typeof x === "string") : [],
    lock_reason: optStr(data.lock_reason) ?? "",
    lock_detail: optStr(data.lock_detail) ?? "",
    skeleton_version: optStr(data.skeleton_version) ?? "",
    external_call_performed: data.external_call_performed === true,
    note: optStr(data.note),
  };
}

function parsePhoneConsent(v: unknown): PhoneConsent {
  if (!isObj(v) || typeof v.consent_id !== "string") invalid("전화 업무 동의");
  const audit = isObj(v.audit) ? v.audit : {};
  return {
    consent_id: v.consent_id,
    seq: optNum(v.seq) ?? 0,
    purpose: optStr(v.purpose) ?? "",
    target_label: optStr(v.target_label),
    summary: optStr(v.summary) ?? "",
    consent_given: v.consent_given === true,
    consent_version: optStr(v.consent_version) ?? "",
    recorded_at: optStr(v.recorded_at) ?? "",
    call_placed: v.call_placed === true,
    audit: {
      event: optStr(audit.event) ?? "",
      seq: optNum(audit.seq) ?? 0,
      at: optStr(audit.at),
      prev_hash: optStr(audit.prev_hash),
      hash: optStr(audit.hash),
    },
    note: optStr(v.note),
    status: optStr(v.status) ?? (typeof v.revoked_at === "string" ? "revoked" : "active"),
    revoked_at: optStr(v.revoked_at),
    revocation_reason: optStr(v.revocation_reason),
  };
}

function parsePhoneConsentList(data: unknown): PhoneConsentList {
  if (!isObj(data) || !Array.isArray(data.consents)) invalid("전화 업무 동의 목록");
  const consents = data.consents.map(parsePhoneConsent);
  const revoked = consents.filter((c) => c.revoked_at).length;
  return {
    count: optNum(data.count) ?? consents.length,
    active_count: optNum(data.active_count) ?? consents.length - revoked,
    revoked_count: optNum(data.revoked_count) ?? revoked,
    audit_chain_valid: data.audit_chain_valid === true,
    head_hash: optStr(data.head_hash) ?? "",
    consents,
    note: optStr(data.note),
  };
}

function parseDelegationConfirm(data: unknown): DelegationConfirmResult {
  if (!isObj(data) || typeof data.confirmation_id !== "string" || typeof data.saved !== "boolean") {
    invalid("맡긴 일 저장 결과");
  }
  const t = isObj(data.task) ? data.task : null;
  return {
    confirmation_id: data.confirmation_id,
    status: optStr(data.status) ?? "",
    saved: data.saved,
    duplicate: data.duplicate === true,
    task: t
      ? {
          task_id: optStr(t.task_id) ?? "",
          title: optStr(t.title),
          message: optStr(t.message),
          status: optStr(t.status),
          created_at: optStr(t.created_at),
        }
      : null,
  };
}

/* ────────────────────────────── 클라이언트 ────────────────────────────── */

export type V2ClientOptions = {
  baseUrl?: string;
  fetch?: FetchLike;
  /** 세션이 필요한 API(트윈·양수 희망 등록) 앞에 한 번 부른다. 기본은 POST /api/session. */
  ensureSession?: () => Promise<void>;
};

type RequestOptions = {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
  query?: Record<string, string | number | undefined | null>;
  session?: boolean;
  /** 담당자 API 전용. 헤더로만 보내고 저장하지 않는다. */
  adminToken?: string;
};

export function createV2Api(options: V2ClientOptions = {}) {
  const baseUrl = (options.baseUrl ?? DEFAULT_BASE).replace(/\/$/, "");
  const fetchImpl: FetchLike = options.fetch ?? ((input, init) => fetch(input, init));

  let sessionPromise: Promise<void> | null = null;
  const defaultEnsureSession = () => {
    sessionPromise ??= (async () => {
      const res = await fetchImpl(`${baseUrl}/api/session`, {
        method: "POST",
        credentials: "include",
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      if (!res.ok) {
        throw new V2ApiError(res.status, res.status === 429 ? "too_many_sessions" : "session_failed", "세션을 시작하지 못했어요", {});
      }
    })().catch((error) => {
      sessionPromise = null;
      throw error;
    });
    return sessionPromise;
  };
  const ensureSession = options.ensureSession ?? defaultEnsureSession;

  async function request<T>(
    path: string,
    opts: RequestOptions,
    parse: (data: unknown) => T,
  ): Promise<T> {
    if (opts.session) {
      try {
        await ensureSession();
      } catch (e) {
        if (e instanceof V2ApiError) throw e;
        if (opts.signal?.aborted) throw e;
        throw new V2ApiError(0, "network_error", "연결하지 못했어요", {});
      }
    }
    const url = `${baseUrl}${path}${buildQuery(opts.query)}`;
    const headers: Record<string, string> = { Accept: "application/json" };
    if (opts.adminToken) {
      // 헤더에는 ASCII만 실을 수 있다. 그대로 보내면 fetch가 던져 '연결 실패'로 잘못 보인다
      if (!/^[\x21-\x7e]+$/.test(opts.adminToken)) {
        throw new V2ApiError(403, "admin_required", "관리자 키는 영문·숫자·기호로만 되어 있어요. 한글 입력 상태인지 확인해 주세요.", {});
      }
      headers["X-Admin-Token"] = opts.adminToken;
    }
    let body: string | FormData | undefined;
    if (opts.body instanceof FormData) {
      // 파일은 브라우저가 boundary를 붙이도록 Content-Type을 비워 둔다
      body = opts.body;
    } else if (opts.body !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(opts.body);
    }
    let response: Response;
    try {
      response = await fetchImpl(url, {
        method: opts.method ?? "GET",
        credentials: "include",
        cache: "no-store",
        headers,
        ...(body !== undefined ? { body } : {}),
        signal: opts.signal ?? AbortSignal.timeout(20000),
      });
    } catch (e) {
      // 호출부가 끊은 요청(unmount 등)은 그대로 올려보낸다.
      if (opts.signal?.aborted) throw e;
      throw new V2ApiError(0, "network_error", "연결하지 못했어요", {});
    }
    const raw = await response.text().catch(() => "");
    let data: unknown = null;
    if (raw) {
      try {
        data = JSON.parse(raw);
      } catch {
        data = undefined;
      }
    }
    if (!response.ok) {
      const obj = isObj(data) ? data : {};
      const code =
        typeof obj.error === "string" && obj.error
          ? obj.error
          : response.status === 501
            ? "not_configured"
            : `http_${response.status}`;
      throw new V2ApiError(response.status, code, readDetail(obj.detail), obj);
    }
    if (data === undefined || data === null) {
      throw new V2ApiError(response.status, "invalid_response", "", {});
    }
    return parse(data);
  }

  return {
    /* 비회원 점검 */
    analyzeCheck: (input: CheckAnalyzeInput, opts: { signal?: AbortSignal } = {}) =>
      request<CheckView>(
        "/api/check/analyze",
        { method: "POST", body: { ...input, mask_pii: input.mask_pii ?? true }, signal: opts.signal },
        parseCheckView,
      ),
    /** 사진·PDF 점검. consentExternal은 이용자가 외부 AI 전송에 동의했을 때만 true로 보낸다. */
    analyzeCheckFile: (
      file: File,
      input: { mask_pii?: boolean; consentExternal?: boolean; listing?: CheckListingInput } = {},
      opts: { signal?: AbortSignal } = {},
    ) => {
      const form = new FormData();
      form.append("file", file);
      form.append("mask_pii", String(input.mask_pii ?? true));
      if (input.consentExternal) form.append("consent_external", "true");
      if (input.listing?.vendor) form.append("listing_vendor", input.listing.vendor);
      if (input.listing?.amount !== undefined && String(input.listing.amount).trim()) form.append("listing_amount", String(input.listing.amount));
      if (input.listing?.remaining) form.append("listing_remaining", input.listing.remaining);
      return request<CheckView>("/api/check/analyze", { method: "POST", body: form, signal: opts.signal }, parseCheckView);
    },
    getCheckReader: (opts: { signal?: AbortSignal } = {}) =>
      request<CheckReader>("/api/ocr/capability", { signal: opts.signal }, parseCheckReader),
    getCheck: (checkId: string, opts: { signal?: AbortSignal } = {}) =>
      request<CheckView>(`/api/check/${encodeURIComponent(checkId)}`, { signal: opts.signal }, parseCheckView),
    shareCheck: (checkId: string, opts: { signal?: AbortSignal } = {}) =>
      request<ShareLink>(`/api/check/${encodeURIComponent(checkId)}/share`, { method: "POST", signal: opts.signal }, parseShareLink),
    getSharedReport: (token: string, opts: { signal?: AbortSignal } = {}) =>
      request<SharedReport>(`/api/r/${encodeURIComponent(token)}`, { signal: opts.signal }, parseSharedReport),
    claimCheck: (checkId: string, opts: { signal?: AbortSignal } = {}) =>
      request<ClaimResult>(`/api/check/${encodeURIComponent(checkId)}/claim`, { method: "POST", signal: opts.signal }, parseClaimResult),
    revokeCheckShare: (checkId: string, opts: { signal?: AbortSignal } = {}) =>
      request<ShareRevokeResult>(`/api/check/${encodeURIComponent(checkId)}/share/revoke`, { method: "POST", signal: opts.signal }, parseShareRevoke),
    createCheckGoalDraft: (checkId: string, opts: { signal?: AbortSignal } = {}) =>
      request<CheckGoalDraft>(`/api/check/${encodeURIComponent(checkId)}/goal-draft`, { method: "POST", signal: opts.signal }, parseCheckGoalDraft),
    /** 잠금 해제한 점검의 PDF. 서버가 402를 주면 파일 대신 payment_required를 던진다. */
    getCheckReportPdf: async (checkId: string, opts: { signal?: AbortSignal } = {}): Promise<Blob> => {
      let response: Response;
      let blob: Blob;
      try {
        response = await fetchImpl(`${baseUrl}/api/check/${encodeURIComponent(checkId)}/report.pdf`, {
          method: "GET",
          credentials: "include",
          cache: "no-store",
          headers: { Accept: "application/pdf, application/json" },
          signal: opts.signal ?? AbortSignal.timeout(60000),
        });
        blob = await response.blob();
      } catch (e) {
        if (opts.signal?.aborted) throw e;
        throw new V2ApiError(0, "network_error", "연결하지 못했어요", {});
      }
      if (!response.ok) {
        const data: unknown = await blob.text().then(JSON.parse).catch(() => null);
        const obj = isObj(data) ? data : {};
        const code = typeof obj.error === "string" && obj.error ? obj.error : `http_${response.status}`;
        throw new V2ApiError(response.status, code, readDetail(obj.detail), obj);
      }
      if (!blob.size || !(response.headers.get("Content-Type") ?? "").includes("application/pdf")) {
        throw new V2ApiError(response.status, "invalid_response", "", {});
      }
      return blob;
    },
    unlockCheck: (checkId: string, input: { payment_id: string }, opts: { signal?: AbortSignal } = {}) =>
      request<CheckView>(
        `/api/check/${encodeURIComponent(checkId)}/unlock`,
        { method: "POST", session: true, body: { payment_id: input.payment_id }, signal: opts.signal },
        parseCheckView,
      ),
    /** B09: 공유 링크 유입 이벤트(click → free → paid). 같은 유입은 서버가 1건으로 합친다. */
    recordShareEvent: (token: string, input: { stage: ShareEventStage; visitor_id?: string }, opts: { signal?: AbortSignal } = {}) =>
      request<ShareEventResult>(
        `/api/r/${encodeURIComponent(token)}/events`,
        { method: "POST", body: input, signal: opts.signal },
        parseShareEventResult,
      ),
    /** B10: 실험군 고정 배정(같은 대상은 다시 물어도 같은 군). */
    getExperimentAssignment: (experiment: string, subjectId?: string, opts: { signal?: AbortSignal } = {}) =>
      request<ExperimentAssignment>(
        `/api/experiments/${encodeURIComponent(experiment)}/assignment`,
        { query: { subject_id: subjectId }, signal: opts.signal },
        parseExperimentAssignment,
      ),
    recordExperimentExposure: (experiment: string, input: { subject_id?: string; context?: string } = {}, opts: { signal?: AbortSignal } = {}) =>
      request<ExperimentExposureResult>(
        `/api/experiments/${encodeURIComponent(experiment)}/exposures`,
        { method: "POST", body: input, signal: opts.signal },
        parseExperimentExposureResult,
      ),
    recordExperimentConversion: (experiment: string, input: { subject_id?: string } = {}, opts: { signal?: AbortSignal } = {}) =>
      request<ExperimentConversionResult>(
        `/api/experiments/${encodeURIComponent(experiment)}/conversions`,
        { method: "POST", body: input, signal: opts.signal },
        parseExperimentConversionResult,
      ),
    /** F11-06: 확인 카드 → 맡긴 일로 저장(두 번 눌러도 1건). */
    confirmDelegation: (confirmationId: string) =>
      request<DelegationConfirmResult>(
        `/api/agent/confirmations/${encodeURIComponent(confirmationId)}/confirm`,
        { method: "POST", session: true },
        parseDelegationConfirm,
      ),

    /* 결제(PG 체크아웃): 결제 시도 → 결제창 → 승인 확인 */
    getBillingCheckoutReady: (opts: { signal?: AbortSignal } = {}) =>
      request<BillingCheckoutReady>("/api/billing/plans", { signal: opts.signal }, parseBillingCheckoutReady),
    createBillingPayment: (input: BillingPaymentInput, opts: { signal?: AbortSignal } = {}) =>
      request<BillingPaymentCreated>(
        "/api/billing/payments",
        { method: "POST", session: true, body: input, signal: opts.signal },
        parseBillingPayment,
      ),
    startBillingCheckout: (paymentId: string, input: BillingCheckoutInput, opts: { signal?: AbortSignal } = {}) =>
      request<BillingCheckoutSession>(
        `/api/billing/payments/${encodeURIComponent(paymentId)}/checkout`,
        { method: "POST", session: true, body: input, signal: opts.signal },
        parseBillingCheckoutSession,
      ),
    confirmBillingPayment: (paymentId: string, input: BillingConfirmInput, opts: { signal?: AbortSignal } = {}) =>
      request<BillingConfirmResult>(
        `/api/billing/payments/${encodeURIComponent(paymentId)}/confirm`,
        { method: "POST", session: true, body: input, signal: opts.signal },
        parseBillingConfirmResult,
      ),

    /* 돈의 디지털 트윈 (세션 필요) */
    getTwinSummary: (opts: { asOf?: string; signal?: AbortSignal } = {}) =>
      request<TwinSummary>(
        "/api/twin/summary",
        { session: true, query: { as_of: opts.asOf }, signal: opts.signal },
        parseTwinSummary,
      ),
    simulateTwin: (input: TwinSimulateInput = {}, opts: { signal?: AbortSignal } = {}) =>
      request<TwinSimulateResult>(
        "/api/twin/simulate",
        { method: "POST", session: true, body: input, signal: opts.signal },
        normalizeTwinSimulation,
      ),
    lifeScenarios: (input: LifeScenarioInput, opts: { signal?: AbortSignal } = {}) =>
      request<LifeScenariosResult>(
        "/api/twin/life-scenarios",
        { method: "POST", session: true, body: input, signal: opts.signal },
        normalizeLifeScenarios,
      ),

    /* 장터 (세션 필요 · 백엔드 app/api/market.py 1:1) */
    listListings: (query: MarketQuery = {}, opts: { signal?: AbortSignal } = {}) =>
      request<MarketList<MarketListing>>(
        "/api/market/listings",
        {
          session: true,
          query: {
            industry: query.industry,
            region: query.region,
            district: query.district,
            neighborhood: query.neighborhood,
            min_price: query.minPrice,
            max_price: query.maxPrice,
            min_remaining_sessions: query.minRemainingSessions,
            status: query.status,
            has_check: query.hasCheck === undefined ? undefined : query.hasCheck ? "true" : "false",
            lat: query.lat,
            lng: query.lng,
            radius_km: query.radiusKm,
          },
          signal: opts.signal,
        },
        (data) => {
          const { items: rows, meta: m } = parseItems(data, "매물", parseListing);
          return { items: rows, count: typeof m.count === "number" ? m.count : rows.length, as_of: optStr(m.as_of) };
        },
      ),
    listWanted: (query: MarketQuery = {}, opts: { signal?: AbortSignal } = {}) =>
      request<MarketList<MarketWanted>>(
        "/api/market/wanted",
        {
          session: true,
          query: {
            industry: query.industry,
            region: query.region,
            district: query.district,
            neighborhood: query.neighborhood,
            max_budget: query.maxBudget,
            status: query.status,
          },
          signal: opts.signal,
        },
        (data) => {
          const { items: rows, meta: m } = parseItems(data, "양수 희망", parseWanted);
          return { items: rows, count: typeof m.count === "number" ? m.count : rows.length };
        },
      ),
    registerWanted: (input: WantedInput, opts: { signal?: AbortSignal } = {}) =>
      request<MarketWanted>(
        "/api/market/wanted",
        { method: "POST", session: true, body: input, signal: opts.signal },
        parseWanted,
      ),
    registerListing: (input: ListingInput) =>
      request<MarketListing>("/api/market/listings", { method: "POST", session: true, body: input }, parseListing),
    publishListing: (id: string) =>
      request<MarketListing>(`/api/market/listings/${encodeURIComponent(id)}/publish`, { method: "POST", session: true, body: { consent: true } }, parseListing),
    closeListing: (id: string) =>
      request<MarketListing>(`/api/market/listings/${encodeURIComponent(id)}/close`, { method: "POST", session: true }, parseListing),
    publishWanted: (id: string) =>
      request<MarketWanted>(`/api/market/wanted/${encodeURIComponent(id)}/publish`, { method: "POST", session: true, body: { consent: true } }, parseWanted),
    closeWanted: (id: string) =>
      request<MarketWanted>(`/api/market/wanted/${encodeURIComponent(id)}/close`, { method: "POST", session: true }, parseWanted),

    /* 찜 — 서버 저장 */
    listFavorites: (opts: { signal?: AbortSignal } = {}) =>
      request<FavoriteList>("/api/market/favorites", { session: true, signal: opts.signal }, parseFavorites),
    syncFavorites: (change: { add?: string[]; remove?: string[] }, opts: { signal?: AbortSignal } = {}) =>
      request<FavoriteList>(
        "/api/market/favorites/sync",
        { method: "POST", session: true, body: { add: change.add ?? [], remove: change.remove ?? [] }, signal: opts.signal },
        parseFavorites,
      ),

    /* 거래: 신청 → 수락 → 대화·협의 → 인계. 역할(판매자·구매자)은 서버가 정하므로 보내지 않는다 */
    applyToListing: (listingId: string, message?: string) =>
      request<MarketApplication>(
        `/api/market/listings/${encodeURIComponent(listingId)}/applications`,
        { method: "POST", session: true, body: message ? { message } : {} },
        parseApplication,
      ),
    listApplications: (opts: { signal?: AbortSignal } = {}) =>
      request<MarketApplication[]>("/api/market/applications", { session: true, signal: opts.signal }, (d) => parseItems(d, "신청", parseApplication).items),
    acceptApplication: (id: string) =>
      request<MarketApplication>(`/api/market/applications/${encodeURIComponent(id)}/accept`, { method: "POST", session: true }, (d) =>
        parseApplication(isObj(d) ? d.application : null),
      ),
    rejectApplication: (id: string) =>
      request<MarketApplication>(`/api/market/applications/${encodeURIComponent(id)}/reject`, { method: "POST", session: true }, parseApplication),
    getConversation: (chatId: string, opts: { signal?: AbortSignal } = {}) =>
      request<MarketConversation>(`/api/market/chats/${encodeURIComponent(chatId)}/messages`, { session: true, signal: opts.signal }, parseConversation),
    sendMessage: (chatId: string, body: string) =>
      request<MarketMessage>(`/api/market/chats/${encodeURIComponent(chatId)}/messages`, { method: "POST", session: true, body: { body } }, parseMessage),
    blockChat: (chatId: string) =>
      request<MarketChat>(`/api/market/chats/${encodeURIComponent(chatId)}/block`, { method: "POST", session: true }, parseChat),
    listNegotiations: (opts: { signal?: AbortSignal } = {}) =>
      request<MarketNegotiation[]>("/api/market/negotiations", { session: true, signal: opts.signal }, (d) => parseItems(d, "협의", parseNegotiation).items),
    startNegotiation: (input: { listing_id: string; application_id: string; buyer_max_budget: number }) =>
      request<MarketNegotiation>("/api/market/negotiations", { method: "POST", session: true, body: input }, parseNegotiation),
    answerNegotiation: (id: string, approve: boolean) =>
      request<MarketNegotiation>(
        `/api/market/negotiations/${encodeURIComponent(id)}/approve`,
        { method: "POST", session: true, body: { approve, consent: approve } },
        parseNegotiation,
      ),
    listHandovers: (opts: { signal?: AbortSignal } = {}) =>
      request<MarketHandover[]>("/api/market/handover", { session: true, signal: opts.signal }, (d) => parseItems(d, "인계", parseHandover).items),
    openHandover: (input: { listing_id: string; application_id: string }) =>
      request<MarketHandover>("/api/market/handover", { method: "POST", session: true, body: input }, parseHandover),
    confirmHandover: (id: string) =>
      request<MarketHandover>(`/api/market/handover/${encodeURIComponent(id)}/confirm`, { method: "POST", session: true, body: { consent: true } }, parseHandover),

    /* 고객 문의·신고 */
    createTicket: (input: SupportTicketInput) =>
      request<SupportTicket>("/api/support/tickets", { method: "POST", session: true, body: input }, parseTicket),
    listTickets: (opts: { signal?: AbortSignal } = {}) =>
      request<SupportTicket[]>("/api/support/tickets", { session: true, signal: opts.signal }, (d) => parseItems(d, "문의", parseTicket).items),
    createReport: (input: ReportInput) =>
      request<AbuseReport>("/api/reports", { method: "POST", session: true, body: input }, parseReport),
    listReports: (opts: { signal?: AbortSignal } = {}) =>
      request<AbuseReport[]>("/api/reports", { session: true, signal: opts.signal }, (d) => parseItems(d, "신고", parseReport).items),

    adminInbox: (adminToken: string) =>
      request<AdminInbox>("/api/admin/support", { adminToken }, parseAdminInbox),
    /** B18·B09·B10 관리자 운영 분석 한 번에(일별 지표 · 공유 유입 · 실험 · 제휴). */
    adminAnalyticsOverview: (adminToken: string, days = 14) =>
      request<AdminAnalyticsOverview>(
        "/api/admin/analytics/overview",
        { adminToken, query: { days } },
        parseAdminAnalyticsOverview,
      ),
    adminAnalyticsDaily: (adminToken: string, days = 14) =>
      request<AdminAnalyticsDaily>(
        "/api/admin/analytics/daily",
        { adminToken, query: { days } },
        parseAdminAnalyticsDaily,
      ),
    adminAnalyticsShareFunnel: (adminToken: string) =>
      request<AdminShareFunnel>("/api/admin/analytics/share-funnel", { adminToken }, parseAdminShareFunnel),
    adminAnalyticsExperiments: (adminToken: string) =>
      request<AdminExperiments>("/api/admin/analytics/experiments", { adminToken }, parseAdminExperiments),
    /* B16 정산 대사 (관리자 전용) */
    adminReconciliationOverview: (adminToken: string, opts: { signal?: AbortSignal } = {}) =>
      request<ReconciliationOverview>("/api/admin/reconciliation", { adminToken, signal: opts.signal }, parseReconciliationOverview),
    adminUploadSettlement: (adminToken: string, file: File) => {
      const form = new FormData();
      form.append("file", file);
      return request<SettlementUploadResult>(
        "/api/admin/reconciliation/settlements",
        { method: "POST", adminToken, body: form },
        parseSettlementUpload,
      );
    },
    adminRunReconciliation: (adminToken: string, batchId?: string) =>
      request<ReconciliationRun>(
        "/api/admin/reconciliation/run",
        { method: "POST", adminToken, body: batchId ? { batch_id: batchId } : {} },
        parseReconciliationRun,
      ),
    /* E12 전화 업무 동의 기록 */
    listPhoneConsents: (opts: { signal?: AbortSignal } = {}) =>
      request<PhoneConsentList>("/api/phone-consents", { session: true, signal: opts.signal }, parsePhoneConsentList),
    createPhoneConsent: (input: { purpose: string; summary: string; consent_given: boolean; target_label?: string | null }) =>
      request<PhoneConsent>("/api/phone-consents", { method: "POST", session: true, body: input }, parsePhoneConsent),
    revokePhoneConsent: (consentId: string, reason?: string) => {
      const q = reason?.trim() ? `?reason=${encodeURIComponent(reason.trim())}` : "";
      return request<PhoneConsent>(
        `/api/phone-consents/${encodeURIComponent(consentId)}${q}`,
        { method: "DELETE", session: true },
        parsePhoneConsent,
      );
    },
    /* B13 빌링키·자동 갱신 준비 상태(읽기 전용) */
    getBillingKeyReadiness: (opts: { signal?: AbortSignal } = {}) =>
      request<BillingKeyReadiness>("/api/billing/billing-key/readiness", { signal: opts.signal }, parseBillingKeyReadiness),
    adminUpdate: (adminToken: string, item: Pick<AdminInboxItem, "kind" | "id">, input: { status: string; text: string }) => {
      const isTicket = item.kind === "ticket";
      return request<{ notified: boolean }>(
        `/api/${isTicket ? "support/tickets" : "reports"}/${encodeURIComponent(item.id)}/status`,
        {
          method: "POST",
          adminToken,
          body: { status: input.status, ...(input.text ? { [isTicket ? "reply" : "resolution"]: input.text } : {}) },
        },
        (d) => ({ notified: isObj(d) && d.notification_created === true }),
      );
    },
    listMatches: (opts: { minScore?: number; signal?: AbortSignal } = {}) =>
      request<MarketList<MarketMatch>>(
        "/api/market/matches",
        { session: true, query: { min_score: opts.minScore }, signal: opts.signal },
        (data) => {
          const { items: rows, meta: m } = parseItems(data, "매칭", parseMatch);
          return {
            items: rows,
            count: typeof m.count === "number" ? m.count : rows.length,
            as_of: optStr(m.as_of),
            max_score: optNum(m.max_score) ?? undefined,
            method: optStr(m.method),
          };
        },
      ),
    /** F06-04: 매칭 결과 기록. 내가 당사자인 양쪽 동의 매칭만 서버가 받는다 */
    recordMatchFeedback: (
      input: { listingId: string; wantedId: string; outcome: "interested" | "not_interested" | "deal_agreed" },
      opts: { signal?: AbortSignal } = {},
    ) =>
      request<{ match_id: string; listing_id: string; wanted_id: string; score: number; outcome: string; outcome_source: string | null; decided_at: string | null }>(
        "/api/market/matches/feedback",
        { method: "POST", session: true, body: { listing_id: input.listingId, wanted_id: input.wantedId, outcome: input.outcome }, signal: opts.signal },
        (data) => {
          if (!isObj(data) || typeof data.match_id !== "string" || typeof data.outcome !== "string") invalid("매칭 결과");
          return {
            match_id: data.match_id,
            listing_id: optStr(data.listing_id) ?? input.listingId,
            wanted_id: optStr(data.wanted_id) ?? input.wantedId,
            score: optNum(data.score) ?? 0,
            outcome: data.outcome,
            outcome_source: optStr(data.outcome_source),
            decided_at: optStr(data.decided_at),
          };
        },
      ),
    /** F06-04: 매칭 정확도 집계(개인 식별자 없는 집계 숫자) */
    getMatchAccuracy: (opts: { signal?: AbortSignal } = {}) =>
      request<MatchAccuracy>(
        "/api/market/matches/accuracy",
        { session: true, signal: opts.signal },
        (data) => {
          if (!isObj(data) || typeof data.total_matches !== "number") invalid("매칭 정확도");
          const o = isObj(data.outcomes) ? data.outcomes : {};
          return {
            total_matches: data.total_matches,
            decided: optNum(data.decided) ?? 0,
            unrated: optNum(data.unrated) ?? 0,
            outcomes: {
              interested: optNum(o.interested) ?? 0,
              not_interested: optNum(o.not_interested) ?? 0,
              deal_agreed: optNum(o.deal_agreed) ?? 0,
            },
            positive_rate: optNum(data.positive_rate),
            deal_rate: optNum(data.deal_rate),
            sample_sufficient: data.sample_sufficient === true,
            min_sample: optNum(data.min_sample) ?? 5,
            note: optStr(data.note),
          };
        },
      ),
    listPrices: (query: MarketQuery = {}, opts: { signal?: AbortSignal } = {}) =>
      request<MarketPrices>(
        "/api/market/prices",
        {
          session: true,
          query: {
            industry: query.industry,
            region: query.region,
            district: query.district,
            neighborhood: query.neighborhood,
          },
          signal: opts.signal,
        },
        parseMarketPrices,
      ),

    /* 가족 공유 (세션 필요 · 백엔드 app/api/family.py 1:1) */
    getFamilyOverview: (opts: { signal?: AbortSignal } = {}) =>
      request<FamilyOverview>("/api/family/overview", { session: true, signal: opts.signal }, parseFamilyOverview),
    createFamilyGroup: (name: string, opts: { signal?: AbortSignal } = {}) =>
      request<FamilyGroup>(
        "/api/family/groups",
        { method: "POST", session: true, body: { name }, signal: opts.signal },
        parseFamilyGroup,
      ),
    createFamilyInvite: (familyId: string, opts: { expiresInDays?: number; signal?: AbortSignal } = {}) =>
      request<{ token: string; expires_at?: string | null; ttl_days?: number; one_time?: boolean; path?: string | null }>(
        `/api/family/groups/${encodeURIComponent(familyId)}/invites`,
        { method: "POST", session: true, body: { ...(opts.expiresInDays ? { expires_in_days: opts.expiresInDays } : {}) }, signal: opts.signal },
        (data) => {
          if (!isObj(data) || typeof data.token !== "string") invalid("가족 초대");
          return {
            token: data.token,
            expires_at: optStr(data.expires_at),
            ttl_days: optNum(data.ttl_days) ?? undefined,
            one_time: data.one_time === true,
            path: optStr(data.path),
          };
        },
      ),
    acceptFamilyInvite: (token: string, body: { alias?: string; relationship?: string } = {}, opts: { signal?: AbortSignal } = {}) =>
      request<{ family_id: string; member_id: string; alias: string | null; role: string; family?: FamilyGroup | null }>(
        `/api/family/invites/${encodeURIComponent(token)}/accept`,
        { method: "POST", session: true, body, signal: opts.signal },
        (data) => {
          if (!isObj(data) || typeof data.family_id !== "string" || typeof data.member_id !== "string") invalid("가족 초대 수락");
          return {
            family_id: data.family_id,
            member_id: data.member_id,
            alias: optStr(data.alias),
            role: optStr(data.role) ?? "member",
            family: isObj(data.family) ? parseFamilyGroup(data.family) : null,
          };
        },
      ),
    updateFamilyAlias: (
      familyId: string,
      memberId: string,
      alias: string,
      relationship?: string | null,
      opts: { signal?: AbortSignal } = {},
    ) =>
      request<FamilyMember>(
        `/api/family/groups/${encodeURIComponent(familyId)}/members/${encodeURIComponent(memberId)}/alias`,
        { method: "PUT", session: true, body: { alias, ...(relationship ? { relationship } : {}) }, signal: opts.signal },
        parseFamilyMember,
      ),
    listFamilyShares: (familyId: string, opts: { signal?: AbortSignal } = {}) =>
      request<{ count?: number; shares: FamilyShare[] }>(
        `/api/family/groups/${encodeURIComponent(familyId)}/shares`,
        { session: true, signal: opts.signal },
        (data) => {
          const rows = isObj(data) && Array.isArray(data.shares) ? data.shares : Array.isArray(data) ? data : [];
          const shares = rows.map(parseFamilyShare);
          return { count: shares.length, shares };
        },
      ),
    /** 미성년 여부를 바꾼다. 미성년이 되면 보호자 동의가 없는 공유는 서버가 바로 철회한다. */
    setFamilyMinor: (familyId: string, memberId: string, isMinor: boolean, opts: { signal?: AbortSignal } = {}) =>
      request<FamilyMember & { revoked_count: number }>(
        `/api/family/groups/${encodeURIComponent(familyId)}/members/${encodeURIComponent(memberId)}/minor-policy`,
        { method: "PATCH", session: true, body: { is_minor: isMinor }, signal: opts.signal },
        (v) => ({ ...parseFamilyMember(v), revoked_count: isObj(v) && Array.isArray(v.revoked_shares) ? v.revoked_shares.length : 0 }),
      ),
    createFamilyShare: (familyId: string, input: FamilyShareInput, opts: { signal?: AbortSignal } = {}) =>
      request<FamilyShare>(
        `/api/family/groups/${encodeURIComponent(familyId)}/shares`,
        { method: "POST", session: true, body: input, signal: opts.signal },
        parseFamilyShare,
      ),
    updateFamilyShare: (
      shareId: string,
      patch: { permission?: FamilyPermission; scopes?: FamilyScope[] },
      opts: { signal?: AbortSignal } = {},
    ) =>
      request<FamilyShare>(
        `/api/family/shares/${encodeURIComponent(shareId)}`,
        { method: "PATCH", session: true, body: patch, signal: opts.signal },
        parseFamilyShare,
      ),
    revokeFamilyShare: (shareId: string, opts: { signal?: AbortSignal } = {}) =>
      request<FamilyShare>(
        `/api/family/shares/${encodeURIComponent(shareId)}`,
        { method: "DELETE", session: true, signal: opts.signal },
        parseFamilyShare,
      ),
    /** 대표가 계정은 유지한 채 가족 그룹만 해체한다 (S-11). 공유·초대는 즉시 닫히고 계정은 남는다 */
    dissolveFamilyGroup: (familyId: string, opts: { signal?: AbortSignal } = {}) =>
      request<{ family_id: string; dissolved: boolean; revoked_share_ids: string[]; invites_removed: number; members_removed: number }>(
        `/api/family/groups/${encodeURIComponent(familyId)}`,
        { method: "DELETE", session: true, signal: opts.signal },
        (data) => {
          if (!isObj(data) || typeof data.family_id !== "string") invalid("가족 그룹 해체");
          return {
            family_id: data.family_id,
            dissolved: data.dissolved === true,
            revoked_share_ids: Array.isArray(data.revoked_share_ids) ? data.revoked_share_ids.filter((x): x is string => typeof x === "string") : [],
            invites_removed: optNum(data.invites_removed) ?? 0,
            members_removed: optNum(data.members_removed) ?? 0,
          };
        },
      ),

    /* 결제·구독 (읽기 전용 — 결제 요청은 보내지 않는다) */
    getBillingPlans: (opts: { signal?: AbortSignal } = {}) =>
      request<BillingPlans>("/api/billing/plans", { signal: opts.signal }, parseBillingPlans),
    listBillingPayments: (opts: { signal?: AbortSignal } = {}) =>
      request<BillingPaymentList>(
        "/api/billing/payments",
        { session: true, signal: opts.signal },
        parseBillingPaymentList,
      ),
    listBillingSubscriptions: (opts: { signal?: AbortSignal } = {}) =>
      request<BillingSubscriptionList>(
        "/api/billing/subscriptions",
        { session: true, signal: opts.signal },
        parseBillingSubscriptionList,
      ),
    /** B05·P-11: 환불 신청 화면이 보는 판정(열람 여부·결제 후 5분 창·차단 사유). */
    getRefundEligibility: (paymentId: string, opts: { signal?: AbortSignal } = {}) =>
      request<RefundEligibility>(
        `/api/billing/payments/${encodeURIComponent(paymentId)}/refund-eligibility`,
        { session: true, signal: opts.signal },
        parseRefundEligibility,
      ),
    /** B05·P-11: 환불 신청 — 서버가 규칙(열람 전 + 5분 이내)을 먼저 확인한다. */
    requestRefund: (paymentId: string, input: { reason?: string; idempotency_key?: string } = {}, opts: { signal?: AbortSignal } = {}) =>
      request<RefundRequestResult>(
        `/api/billing/payments/${encodeURIComponent(paymentId)}/refund-request`,
        { method: "POST", session: true, body: input, signal: opts.signal },
        parseRefundRequestResult,
      ),
    /** B14·B15: 제휴 항목 목록(모두에게 공개, '제휴' 라벨 강제) */
    listPartnerOffers: (opts: { signal?: AbortSignal } = {}) =>
      request<PartnerOfferList>("/api/market/partner-offers", { session: true, signal: opts.signal }, parsePartnerOfferList),
    recordPartnerClick: (offerId: string, input: { visitor_id?: string; source?: string } = {}) =>
      request<PartnerEventResult>(
        `/api/market/partner-offers/${encodeURIComponent(offerId)}/clicks`,
        { method: "POST", session: true, body: input },
        parsePartnerEventResult,
      ),
    recordPartnerBooking: (offerId: string, input: { visitor_id?: string; idempotency_key?: string; note?: string } = {}) =>
      request<PartnerEventResult>(
        `/api/market/partner-offers/${encodeURIComponent(offerId)}/bookings`,
        { method: "POST", session: true, body: input },
        parsePartnerEventResult,
      ),
    getPartnerStats: (offerId: string, opts: { signal?: AbortSignal } = {}) =>
      request<PartnerStats>(
        `/api/market/partner-offers/${encodeURIComponent(offerId)}/stats`,
        { session: true, signal: opts.signal },
        parsePartnerStats,
      ),
  };
}

export type V2Api = ReturnType<typeof createV2Api>;

/** 앱 기본 클라이언트 — NEXT_PUBLIC_API_URL(없으면 http://localhost:8000) */
export const v2Api = createV2Api();

/* ────────────────────────────── 오류 → 화면 문구 ────────────────────────────── */

const CODE_TITLE: Record<string, { title: string; detail?: string }> = {
  share_not_found: { title: "공유 점검서를 찾을 수 없어요", detail: "링크가 만료됐거나 철회된 확인서일 수 있어요." },
  share_expired: { title: "공유 링크가 만료됐어요", detail: "공유 링크는 만든 날부터 30일 동안만 열려요." },
  check_not_found: { title: "점검 기록을 찾을 수 없어요", detail: "주소가 바뀌었거나 만료된 점검이에요." },
  check_expired: { title: "점검 보관 시간이 지났어요", detail: "로그인하지 않은 점검은 잠시만 보관해요. 다시 점검해 주세요." },
  no_text: { title: "이 파일은 점검하지 못했어요" },
  file_too_large: { title: "파일이 너무 커요" },
  empty_file: { title: "빈 파일이에요" },
  unsupported_file_type: { title: "읽을 수 없는 파일이에요" },
  external_ocr_consent_required: { title: "외부 AI 전송에 동의가 필요해요" },
  pdf_generation_failed: { title: "PDF를 만들지 못했어요", detail: "잠시 뒤 다시 시도해 주세요." },
  pass_not_found: { title: "이용권을 찾을 수 없어요", detail: "이용권을 등록한 뒤 다시 시도해 주세요." },
  payment_not_configured: { title: "결제가 아직 연결되지 않았어요", detail: "지금은 잠금 해제를 처리하지 않아요. 돈이 빠지지 않았어요." },
  payment_provider_not_configured: { title: "결제가 아직 연결되지 않았어요", detail: "결제사 키가 설정되지 않아 결제를 진행하지 않았어요. 돈이 빠지지 않았어요." },
  withdrawal_consent_required: { title: "청약철회 안내에 동의해 주세요", detail: "동의 체크 없이는 결제를 진행할 수 없어요." },
  payment_required: { title: "결제 확인이 필요해요", detail: "결제 승인이 확인된 뒤에 잠금이 열려요." },
  amount_mismatch: { title: "결제 금액이 주문과 달라요", detail: "결제를 진행하지 않았어요. 화면을 새로고침한 뒤 다시 시도해 주세요." },
  order_mismatch: { title: "주문번호가 결제 내역과 달라요", detail: "결제를 확정하지 않았어요. 고객센터에 문의해 주세요." },
  payment_not_approved: { title: "결제가 아직 승인되지 않았어요", detail: "결제사 승인을 확인한 뒤 다시 시도해 주세요." },
  payment_provider_conflict: { title: "결제 요청이 겹쳤어요", detail: "잠시 뒤 결제 상태를 다시 확인해 주세요." },
  admin_required: { title: "관리자 키가 맞지 않아요" },
  admin_not_configured: { title: "관리자 키가 아직 없어요", detail: "서버에 관리자 키를 먼저 넣어 주세요." },
  record_anonymized: { title: "내용이 삭제된 접수 건이에요" },
  masking_failed: { title: "연락처가 들어 있어 보내지 않았어요" },
  pii_not_allowed: { title: "연락처 같은 개인정보는 적을 수 없어요" },
  already_applied: { title: "이미 신청한 매물이에요", detail: "‘내 거래’에서 진행 상황을 볼 수 있어요." },
  own_listing: { title: "내가 올린 매물이에요" },
  listing_not_active: { title: "지금은 거래할 수 없는 매물이에요", detail: "이미 넘어갔거나 비공개로 바뀌었어요." },
  listing_already_agreed: { title: "다른 분과 먼저 합의한 매물이에요" },
  negotiation_exists: { title: "이미 진행 중인 협의가 있어요" },
  chat_blocked: { title: "차단된 대화예요" },
  application_required: { title: "먼저 신청이 수락돼야 해요" },
  login_required: { title: "로그인이 필요해요", detail: "이 기능은 로그인한 계정에서만 쓸 수 있어요." },
  already_claimed: { title: "이미 다른 계정에 연결된 점검이에요" },
  invalid_response: { title: "결과를 확인하지 못했어요", detail: "결과를 지어내지 않고 멈췄어요. 잠시 후 다시 시도해 주세요." },
};

/** V2ApiError를 화면에 그대로 띄울 결론·설명으로 바꾼다. 성공처럼 보이는 문구는 없다. */
export function describeV2Error(error: unknown): V2ErrorInfo {
  if (!(error instanceof V2ApiError)) {
    return {
      status: 0,
      code: "unknown",
      title: "잠시 문제가 생겼어요",
      detail: "다시 시도해 주세요. 결과를 지어내지 않았어요.",
      disconnected: false,
    };
  }
  const byCode = CODE_TITLE[error.code];
  if (error.status === 0) {
    return {
      status: 0,
      code: error.code,
      title: "연결하지 못했어요",
      detail: "인터넷 연결을 확인한 뒤 다시 시도해 주세요. 적은 내용은 이 화면에 그대로 있어요.",
      disconnected: true,
    };
  }
  if (error.code === "invalid_response") {
    return {
      status: error.status,
      code: error.code,
      title: CODE_TITLE.invalid_response.title,
      detail: CODE_TITLE.invalid_response.detail || "",
      disconnected: false,
    };
  }
  if (byCode) {
    return {
      status: error.status,
      code: error.code,
      title: byCode.title,
      detail: error.message || byCode.detail || "",
      disconnected: false,
    };
  }
  if (error.status === 401) {
    return {
      status: 401,
      code: error.code,
      title: "다시 연결해 주세요",
      detail: "세션이 없거나 만료됐어요. 다시 시도하면 새 세션으로 이어서 볼게요.",
      disconnected: false,
    };
  }
  if (error.status === 404) {
    return {
      status: 404,
      code: error.code,
      title: "찾을 수 없어요",
      detail:
        error.message && error.message !== "Not Found"
          ? error.message
          : "아직 준비되지 않은 기능이거나 주소가 바뀌었어요.",
      disconnected: false,
    };
  }
  if (error.status === 410) {
    return { status: 410, code: error.code, title: "공유 링크가 만료됐어요", detail: error.message, disconnected: false };
  }
  if (error.status === 422) {
    return {
      status: 422,
      code: error.code,
      title: "입력한 내용을 다시 확인해 주세요",
      detail: error.message || "형식이 올바르지 않아요.",
      disconnected: false,
    };
  }
  if (error.status === 429) {
    return {
      status: 429,
      code: error.code,
      title: "잠시 쉬었다가 다시 시도해 주세요",
      detail: error.message || "짧은 시간에 요청이 많았어요.",
      disconnected: false,
    };
  }
  if (error.status === 501) {
    return {
      status: 501,
      code: error.code,
      title: "아직 연결되지 않은 기능이에요",
      detail: error.message || "지금은 이 기능을 처리하지 않아요.",
      disconnected: false,
    };
  }
  if (error.status >= 500) {
    return {
      status: error.status,
      code: error.code,
      title: "잠시 문제가 생겼어요",
      detail: error.message || "다시 시도해 주세요.",
      disconnected: false,
    };
  }
  return {
    status: error.status,
    code: error.code,
    title: "요청을 처리하지 못했어요",
    detail: error.message || "다시 시도해 주세요.",
    disconnected: false,
  };
}
