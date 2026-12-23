/**
 * 중복 구매 경고(F12-05) — POST /api/passes/duplicate-check 응답 타입과 문구.
 * 응답 모양은 backend/app/passes/duplicate.py check() 그대로다.
 */
export type DuplicateWarning = {
  pass_id: string;
  business_name: string;
  product_name: string;
  industry: string | null;
  industry_match: boolean | null;
  business_match: boolean;
  remaining_sessions: number | null;
  remaining_known: boolean;
  expires_on: string | null;
  overlap_days: number | null;
  severity: "warn" | "caution";
  code: string;
  message: string;
};

export type DuplicateCheckResult = {
  as_of: string;
  candidate: {
    industry: string;
    industry_normalized: string;
    business_name: string | null;
    start_on: string;
    expires_on: string | null;
  };
  level: "warn" | "caution" | "ok";
  warning: boolean;
  strong_warning: boolean;
  warnings: DuplicateWarning[];
  messages: string[];
  rules: string[];
  checked_passes: number;
  note: string;
};

export type DuplicateTone = "forest" | "amber" | "coral";

export function duplicateTone(level: string): DuplicateTone {
  if (level === "warn") return "coral";
  if (level === "caution") return "amber";
  return "forest";
}

export function duplicateLevelLabel(level: string): string {
  if (level === "warn") return "겹치는 이용권이 있어요";
  if (level === "caution") return "확인해 볼 점이 있어요";
  return "겹치는 이용권이 없어요";
}

export const DUPLICATE_INDUSTRIES = ["필라테스", "요가", "헬스", "골프", "수영", "댄스", "학원", "뷰티"] as const;
