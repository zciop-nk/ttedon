/**
 * 기간제 이용권 하루 단가 비교(F07-04) — GET /api/market/unit-price 응답 타입과 문구.
 * 응답 모양은 backend/app/market/community.py unit_price() 그대로다.
 */
export type UnitComparison = {
  own: number | null;
  status: "not_computed" | "insufficient_data" | "sample_too_small" | "ok" | string;
  market_median: number | null;
  sample_count: number;
  market_min?: number | null;
  market_max?: number | null;
  position?: "below_median" | "above_median" | "at_median" | null;
  diff_from_median?: number | null;
  diff_from_median_pct?: number | null;
  ratio_permitted?: boolean;
  note?: string;
};

export type UnitPriceResult = {
  status: "ok" | "insufficient_input" | string;
  as_of: string;
  input: {
    price: number;
    expires_on: string | null;
    days_left: number | null;
    remaining_sessions: number | null;
    filters: { industry: string | null; region: string | null; district?: string | null; neighborhood?: string | null };
  };
  unit_prices: { price_per_day: number | null; price_per_session: number | null; price_per_month: number | null };
  market: {
    sample_count?: number;
    price_per_day?: { sample_count: number; median: number | null; min: number | null; max: number | null };
    price_per_session?: { sample_count: number; median: number | null; min: number | null; max: number | null };
  };
  comparison: { price_per_day: UnitComparison; price_per_session: UnitComparison };
  calculation_basis?: Record<string, string>;
  note: string;
};

const won = (n: number) => `${n.toLocaleString("ko-KR")}원`;

/** 비교 한 줄. 표본 3건 미만이면 중앙값만 참고로 말하고 비율·순위는 단정하지 않는다. */
export function unitCompareText(c: UnitComparison): string {
  if (c.status === "not_computed" || c.own == null) return "계산할 수 없어요";
  if (c.status === "insufficient_data" || c.market_median == null) return "비교할 표본이 아직 없어요";
  if (c.status === "sample_too_small") {
    return `참고 중앙값 ${won(c.market_median)} · 표본 ${c.sample_count}건(3건부터 비율 비교)`;
  }
  const pct = c.diff_from_median_pct ?? 0;
  if (c.position === "below_median") return `시세 ${won(c.market_median)}보다 ${Math.abs(pct)}% 싸요`;
  if (c.position === "above_median") return `시세 ${won(c.market_median)}보다 ${Math.abs(pct)}% 비싸요`;
  return `시세 중앙값 ${won(c.market_median)}과 같아요`;
}

/** 입력한 가격·기간을 단위 가격 비교 주소로 만든다. 비어 있는 선택 값은 넣지 않는다. */
export function unitPriceQuery(input: {
  price: number;
  expiresOn?: string;
  durationDays?: string;
  remainingSessions?: string;
  industry?: string;
  region?: string;
}): string {
  const q = new URLSearchParams({ price: String(input.price) });
  if (input.expiresOn) q.set("expires_on", input.expiresOn);
  else if (input.durationDays?.trim()) q.set("duration_days", input.durationDays.trim());
  if (input.remainingSessions?.trim()) q.set("remaining_sessions", input.remainingSessions.trim());
  if (input.industry?.trim()) q.set("industry", input.industry.trim());
  if (input.region?.trim()) q.set("region", input.region.trim());
  return q.toString();
}
