/**
 * 가격 챙기기(/market/prices)와 이용 계획(/twin/plan)이 쓰는 서버 응답 타입과 문구.
 * 응답 모양은 backend/app/market/community.py · backend/app/twin/extensions.py 그대로다.
 */
import { API_BASE, ApiError, ensureSession, errorMessage } from "./api.ts";

export type PriceSample = {
  sample_id: string; industry: string; region: string; district: string | null; business_name: string | null;
  price: number; remaining_sessions: number | null; duration_days?: number | null; price_per_session: number | null;
  price_per_day?: number | null; price_per_month?: number | null;
  observed_on: string; source: string; source_url: string | null;
};
export type PriceReport = {
  report_id: string; industry: string; region: string; business_name: string | null; price: number;
  remaining_sessions: number | null; duration_days?: number | null; price_per_session: number | null;
  price_per_day?: number | null; observed_on: string; source: string;
  verification_status: string; included_in_stats: boolean;
};
export type PriceAlert = {
  alert_id: string; status: string; industry: string; region: string; target_price: number;
  direction: "below" | "above"; unit: "asking_price" | "price_per_session";
  last_checked_at: string | null; last_observed_price: number | null; triggered_price: number | null;
};
export type Vendor = {
  vendor_id: string; name: string; branch: string | null; industry: string; region: string; district: string;
  business_status: string; business_status_label: string; business_status_checked: boolean;
};

export type UsagePattern = {
  status: "ok" | "unknown"; message: string | null; basis: string | null; event_count: number;
  by_weekday: { weekday: number; label: string; count: number; share: number }[] | null;
  by_hour_band: { band: string; label: string; count: number; share: number }[] | null;
};
export type SpendWarnings = {
  warning_count: number; note: string;
  warnings: { pass_id: string; product_name: string; projected_unused_sessions: number | null; projected_unused_value: number | null; message: string | null }[];
};
export type Prepurchase = { level: "ok" | "warn" | "unknown"; messages: string[]; past_pace: { basis: string } | null };
export type PredictionMatch = {
  snapshot_count: number; matched_count: number; hit_count: number; mean_abs_error_sessions: number | null; note: string;
  items: { snapshot_id: string; pass_id: string; as_of: string; target_on: string; status: "pending" | "unknown" | "matched";
    predicted_used_sessions: number | null; actual_used_sessions?: number; hit?: boolean; message: string }[];
};
export type SchedulePlan = {
  plan_id: string; event_count: number; approval_status: string;
  events: { date: string; weekday: string; title: string; pass_id: string }[];
  breakdown: { pass_id: string; product_name?: string; remaining_sessions?: number | null; expires_on?: string | null; scheduled: number; reason: string | null }[];
};

const FAILURES: Record<string, string> = {
  duplicate_report: "같은 업체와 가격을 오늘 이미 남겼어요.",
  source_required: "가격을 어디서 봤는지 적어 주세요.",
  invalid_observed_on: "확인한 날은 오늘이나 그 전으로 골라 주세요.",
  invalid_source_url: "주소는 http:// 또는 https://로 시작해야 해요.",
  price_alert_not_found: "이미 지운 알림이에요. 목록을 새로 불러와 주세요.",
  invalid_business_number: "사업자번호는 숫자 10자리예요.",
  insufficient_data: "이용 기록이 적어 아직 예측할 수 없어요. 이용 횟수를 먼저 기록해 주세요.",
  invalid_expires_on: "끝나는 날은 내일이나 그 뒤로 골라 주세요.",
  plan_not_found: "일정 초안을 찾지 못했어요. 다시 만들어 주세요.",
  guardian_must_be_adult: "보호자는 성인이어야 해요.",
  owner_cannot_be_minor: "가족 대표는 미성년으로 바꿀 수 없어요.",
};
/** 서버 오류를 이용자 문장으로. 모르는 코드는 공통 문구를 쓴다. */
export function failText(error: unknown): string {
  const code = error instanceof ApiError ? error.data.error : undefined;
  return (code && FAILURES[code]) || errorMessage(error);
}

/** 제보 상태. 서버의 'verified'는 이용자가 고른 증빙 이름만 보므로 화면은 증빙을 보내지 않는다. */
export function reportStatus(status: string): string {
  if (status === "verified") return "시세에 포함";
  if (status === "flagged") return "다른 가격과 차이가 커서 제외";
  return "확인 대기 · 시세에 미포함";
}

export function alertCondition(a: Pick<PriceAlert, "direction" | "unit" | "target_price">): string {
  const what = a.unit === "price_per_session" ? "1회 가격이" : "전체 가격이";
  return `${what} ${a.target_price.toLocaleString("ko-KR")}원 ${a.direction === "below" ? "이하" : "이상"}일 때`;
}

export function alertStatus(a: Pick<PriceAlert, "status" | "last_observed_price" | "triggered_price" | "last_checked_at">): string {
  if (a.status === "triggered") return `목표 가격에 도달했어요${a.triggered_price == null ? "" : ` · ${a.triggered_price.toLocaleString("ko-KR")}원`}`;
  if (a.last_observed_price != null) return `지켜보는 중 · 지금 ${a.last_observed_price.toLocaleString("ko-KR")}원`;
  return a.last_checked_at ? "지켜보는 중 · 비교할 가격이 아직 없어요" : "지켜보는 중";
}

/** 일정에서 빠진 이용권의 이유. */
export function skipReason(reason: string | null): string {
  return ({
    no_remaining_sessions: "남은 횟수가 없어요",
    missing_sessions: "남은 횟수를 몰라요",
    expired: "이미 끝난 이용권이에요",
    no_slots_before_expiry: "끝나기 전에 넣을 날이 없어요",
  } as Record<string, string>)[reason ?? ""] ?? "넣을 일정이 없어요";
}

/** 일정 기간 안에 끝나는 이용권에서 일정대로 가도 남는 횟수. 기간 뒤에 끝나면 아직 단정하지 않는다. */
export function leftover(b: { remaining_sessions?: number | null; expires_on?: string | null; scheduled: number }, days: number, today: string): number {
  if (!b.scheduled || b.remaining_sessions == null || !b.expires_on) return 0;
  const end = new Date(Date.parse(`${today}T00:00:00Z`) + days * 864e5).toISOString().slice(0, 10);
  return b.expires_on <= end ? Math.max(0, b.remaining_sessions - b.scheduled) : 0;
}

/** 예측값은 소수라 '약'을 붙여 한 자리까지만 보여 준다. */
export const sessionsText = (n: number | null) => (n == null ? "횟수 미확인" : `약 ${Math.round(n * 10) / 10}회`);

/** 서버가 만든 파일을 받는다. 서버가 파일을 준 뒤에만 내려받기를 시작한다. */
export async function downloadFile(path: string, filename: string): Promise<void> {
  await ensureSession();
  const res = await fetch(`${API_BASE}${path}`, { credentials: "include", cache: "no-store" });
  if (!res.ok) throw new ApiError(res.status, await res.json().catch(() => ({})));
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
