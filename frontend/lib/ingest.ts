/**
 * 자동 수집(iOS 단축어 · Android 알림 리스너) — /settings/automation 화면용.
 * 데이터의 원본은 서버(backend/app/api/ingest.py)다. 여기에는 서버 호출, 화면 문구,
 * 표시용 계산만 둔다. 토큰 원문은 발급 응답에서 한 번만 받아 화면 메모리에만 둔다.
 */
import { API_BASE, ApiError, request } from "./api.ts";

export type IngestSource = "ios_sms" | "ios_email" | "ios_share" | "android_notification";
export type IngestToken = { token_id: string; label: string; created_at: string; daily_limit: number;
  revoked_at: string | null; last_used_at: string | null; last_used_on: string | null; last_source: IngestSource | null;
  total_events: number; used_today: number; remaining_today: number };
export type IngestTokensResponse = { tokens: IngestToken[]; default_daily_limit: number; max_daily_limit: number };
export type IngestTokenCreated = { token: string; token_id: string; label: string; created_at: string; daily_limit: number; note: string };
export type IngestExtracted = { amount: number | null; due_on: string | null; vendor: string | null };
export type IngestEvent = { event_id: string; source: IngestSource; sender_name: string; category: string; intent: string;
  ignored: boolean; reason: string; extracted: IngestExtracted; masked_text: string | null; occurred_at: string; received_at: string;
  received_on: string; timeline_id: string | null; timeline_entry_id: string | null };
export type IngestFollowUp = { kind: string; label: string; status: string };
export type IngestTimelineEntry = { entry_id: string; event_id: string; kind: string; label?: string; category: string; summary: string;
  amount: number | null; balance_after: number | null; due_on: string | null; occurred_at: string; evidence: string;
  requires_approval: boolean; auto_executed: boolean; follow_up: IngestFollowUp | null };
export type IngestLoan = { principal: number | null; repaid: number; balance: number | null; due_on: string | null;
  status: "candidate" | "active" | "repaid"; warning: boolean };
export type IngestTimeline = { timeline_id: string; sender_name: string; created_at: string; updated_at: string;
  entries: IngestTimelineEntry[]; loan: IngestLoan | null;
  counts: { total: number; pass_payment: number; refund_closure: number; loan: number } };
export type IngestEventResult = { event_id: string; duplicate: boolean; accepted: boolean; category: string; intent: string;
  ignored: boolean; reason: string; sender_name: string; occurred_at: string; received_at: string; extracted: IngestExtracted;
  masked_text: string | null; stored: boolean; timeline_id: string | null; timeline_entry_id: string | null;
  timeline: { timeline_id: string; sender_name: string; entry_count: number; loan: IngestLoan | null; warning: boolean; updated_at?: string | null } | null;
  auto_executed: boolean; approval_required: boolean; note: string; daily: { used: number; limit: number } };

const enc = encodeURIComponent;

export const ingestApi = {
  tokens: (signal?: AbortSignal) => request<IngestTokensResponse>("/api/ingest/tokens", { signal }),
  createToken: (body: { label?: string; daily_limit?: number }) =>
    request<IngestTokenCreated>("/api/ingest/tokens", { method: "POST", body: JSON.stringify(body) }),
  revokeToken: (tokenId: string) =>
    request<{ revoked: boolean; token_id: string; revoked_at: string }>(`/api/ingest/tokens/${enc(tokenId)}`, { method: "DELETE" }),
  events: (signal?: AbortSignal, limit = 20) =>
    request<{ events: IngestEvent[]; count: number }>(`/api/ingest/events?limit=${limit}`, { signal }),
  timelines: (signal?: AbortSignal) =>
    request<{ timelines: IngestTimeline[]; count: number }>("/api/ingest/timelines", { signal }),
};

/** 연결 확인용 샘플. 토큰마다 external_id가 고정돼 두 번 눌러도 한 번만 쌓인다(멱등). */
export function sampleEvent(tokenId: string, now: Date = new Date()) {
  return { source: "ios_share" as const, sender_name: "테스트", text: "50만 원 빌려줄 수 있어?",
    occurred_at: now.toISOString(), external_id: `connect-test-${tokenId}` };
}

/** 수신 토큰(Bearer)만으로 보내는 연결 확인. 세션 쿠키는 싣지 않는다. */
export async function sendTestEvent(token: string, tokenId: string, apiBase: string = API_BASE, now?: Date): Promise<IngestEventResult> {
  const res = await fetch(`${apiBase.replace(/\/+$/, "")}/api/ingest/event`, {
    method: "POST", credentials: "omit", cache: "no-store",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(sampleEvent(tokenId, now)),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data);
  return data as IngestEventResult;
}

// --- 표시 문구·계산 ---
export type BadgeTone = "forest" | "amber" | "coral" | "line";

export const SOURCE_LABELS: Record<IngestSource, string> = {
  ios_sms: "단축어 · 문자", ios_email: "단축어 · 이메일", ios_share: "단축어 · 공유/캡처", android_notification: "Android 알림",
};
export const CATEGORY_LABELS: Record<string, string> = {
  pass_payment: "이용권 결제 후보", refund_closure: "환불·폐업 신호", loan: "차용", general_ignore: "무시",
};
export const REASON_LABELS: Record<string, string> = {
  auth_code: "인증번호", ad_or_notice: "광고·날씨", not_relevant: "돈과 무관", empty: "빈 내용",
};
export const ENTRY_LABELS: Record<string, string> = {
  loan_candidate: "차용 후보", loan_due_update: "기한 업데이트", loan_repayment: "상환",
  loan_reask_warning: "미상환 경고", pass_payment: "이용권 결제 후보", refund_closure: "환불·폐업 신호",
};

export const formatWon = (n: number | null | undefined) => (n == null ? "금액 미확인" : `${n.toLocaleString("ko-KR")}원`);
export const formatDay = (day: string | null | undefined) => (day ? day : "기한 없음");

/** ISO 시각을 한국 시간(KST) '12월 23일 09:00' 꼴로. 서버·브라우저 시간대와 상관없이 같은 값. */
export function formatWhen(iso: string): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return iso;
  const d = new Date(t + 9 * 3600 * 1000);
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const mm = String(d.getUTCMinutes()).padStart(2, "0");
  return `${d.getUTCMonth() + 1}월 ${d.getUTCDate()}일 ${hh}:${mm}`;
}

export function timelineBadge(t: IngestTimeline): { label: string; tone: BadgeTone } {
  const loan = t.loan;
  if (loan) {
    if (loan.warning) return { label: "미상환 경고", tone: "coral" };
    if (loan.status === "repaid") return { label: "다 갚았어요", tone: "forest" };
    if (loan.status === "candidate") return { label: "차용 후보", tone: "amber" };
    return { label: "갚는 중", tone: "forest" };
  }
  if ((t.counts?.refund_closure ?? 0) > 0) return { label: "환불·폐업 신호", tone: "coral" };
  if ((t.counts?.pass_payment ?? 0) > 0) return { label: "이용권 결제 후보", tone: "amber" };
  return { label: "기록", tone: "line" };
}

export function loanProgress(loan: IngestLoan | null): number {
  if (!loan || loan.principal == null || loan.principal <= 0) return 0;
  return Math.max(0, Math.min(1, loan.repaid / loan.principal));
}

export function loanLine(loan: IngestLoan | null): string | null {
  if (!loan) return null;
  const parts = [loan.balance != null ? `잔액 ${formatWon(loan.balance)}` : loan.principal != null ? `원금 ${formatWon(loan.principal)}` : "원금 미확인"];
  if (loan.repaid > 0) parts.push(`갚은 돈 ${formatWon(loan.repaid)}`);
  if (loan.due_on) parts.push(`기한 ${loan.due_on}`);
  return parts.join(" · ");
}

export function categoryBadge(e: { category: string; ignored: boolean }): { label: string; tone: BadgeTone } {
  if (e.ignored) return { label: "무시", tone: "line" };
  if (e.category === "loan") return { label: "차용", tone: "amber" };
  if (e.category === "pass_payment") return { label: "이용권 결제 후보", tone: "forest" };
  if (e.category === "refund_closure") return { label: "환불·폐업 신호", tone: "coral" };
  return { label: "기록", tone: "line" };
}

export function tokenState(t: IngestToken): { label: string; tone: BadgeTone } {
  return t.revoked_at ? { label: "폐기됨", tone: "line" } : { label: "사용 중", tone: "forest" };
}
export const tokenUsage = (t: IngestToken) => `오늘 ${t.used_today} / ${t.daily_limit}번`;

/** 단축어 앱에 넣을 주소. 배포(Vercel 프록시)에서는 화면과 같은 주소의 /api로 들어간다. */
export function endpointFor(apiBase: string, pageOrigin?: string): string {
  const base = apiBase.replace(/\/+$/, "");
  const fallback = pageOrigin?.replace(/\/+$/, "");
  const isLocal = (u: string) => /^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(u);
  const root = fallback && isLocal(base) && !isLocal(fallback) ? fallback : base;
  return `${root}/api/ingest/event`;
}

export type GuideStep = { no: string; title: string; summary: string; lines: string[]; tip: string };

/** iOS 단축어 3스텝 — 받은 템플릿을 더하고, 트리거를 고르고, 떼돈에 연결한다. */
export function iosSteps(endpoint: string): GuideStep[] {
  return [
    { no: "01", title: "단축어에 떼돈 받을 곳 연결",
      summary: "단축어 앱 > 떼돈 > 내 단축어에서 ‘URL의 콘텐츠 가져오기’ 동작 하나로 보내요.",
      lines: [`주소 ${endpoint}`, "방법 POST · 요청 본문 JSON", "헤더 Authorization: Bearer <위에서 만든 수신 토큰>",
        "본문 sender_name·text·occurred_at·external_id에 단축어 변수를 넣어요"],
      tip: "토큰은 만든 직후 한 번만 보여요. 편집기 창을 닫기 전에 붙여 넣으세요." },
    { no: "02", title: "트리거 고르기",
      summary: "문자·이메일 수신 또는 뒷면 이중 탭·공유 시트 중 하나로 실행해요.",
      lines: ["메시지 수신 시 — 보낸 사람을 지정하면 그 사람 문자만", "이메일 수신 시", "뒷면 이중 탭 · 공유 시트 — 화면 캡처를 보낼 때",
        "카톡 앱 알림은 iOS 단축어 트리거로 열 수 없어요. 대화 화면을 캡처해 공유 시트로 보내세요."],
      tip: "기기에서 광고·인증번호·날씨는 먼저 거르고, 계좌번호·주민번호는 보내지 않아요." },
    { no: "03", title: "한 번 실행해 연결 확인",
      summary: "아래 ‘이 토큰으로 연결 확인’을 누르거나 단축어를 한 번 눌러 보세요.",
      lines: ["‘최근 받은 내용’에 방금 보낸 기록이 보이면 연결 끝", "사람별 누적 타임라인에 ‘차용 후보’가 쌓여요",
        "로그인 전에 만든 토큰은 24시간 뒤 사라져요. 로그인하면 계정에 남아요."],
      tip: "연결을 끊을 때는 토큰을 ‘폐기’하세요. 폐기한 토큰은 바로 거절돼요." },
  ];
}

export function shortcutBody(source: "ios_sms" | "ios_email" | "ios_share"): string {
  const sender = source === "ios_email" ? "[보낸 사람 이메일/이름]" : "[단축어 입력의 발신자]";
  const text = source === "ios_email" ? "[메일 제목 + 본문]" : source === "ios_share" ? "[공유 시트의 텍스트]" : "[단축어 입력의 본문]";
  return JSON.stringify({ source, sender_name: sender, text, occurred_at: "[현재 날짜 ISO 8601]", external_id: "[메시지 ID 또는 발신자+시각]" }, null, 2);
}

export const ANDROID_READY = ["네이티브 앱(WebView 껍데기 가능)", "NotificationListenerService", "Google Play 민감 권한 심사",
  "기기 안 1차 필터(돈 키워드·금액만 통과)", "삼성 절전 해제 안내"];
export const ANDROID_CANNOT = ["무음·알림 끄기", "실시간 대화 열람 중", "미리보기 꺼짐"];
export const ANDROID_FILTER_RULES = [
  { ok: true, text: "‘같을게·빌려·보냈어·승인·환불’처럼 돈 얘기와 금액이 있는 알림만 통과" },
  { ok: true, text: "이름·금액·기한·사건만 서버로 보내요" },
  { ok: false, text: "광고·날씨·인증번호는 기기에서 버려요" },
  { ok: false, text: "계좌번호·주민번호·카드번호는 보내지 않아요" },
] as const;
export const ANDROID_BODY_EXAMPLE = JSON.stringify({
  source: "android_notification", sender_name: "[알림에 보이는 보낸 사람]", text: "[필터를 통과한 알림 내용]",
  occurred_at: "[알림 시각 ISO 8601]", external_id: "[알림 키 또는 해시]",
}, null, 2);
