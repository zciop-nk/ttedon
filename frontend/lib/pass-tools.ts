/**
 * PRD 129 Track A 화면 도우미 — 복합 이용권 · 휴회·연장 · 업체 비교 · 증빙 검색·묶음.
 * 서버 응답 모양(backend/app/api/pass_tools.py)을 그대로 받고, 화면에 쓰는 순수 함수만 둔다.
 */

export type BalanceTone = "" | "forest" | "amber" | "coral" | "line";

export type PauseView = {
  pause_id: string;
  pass_id: string | null;
  kind: "pause" | "extension" | string;
  kind_label: string;
  status: "scheduled" | "active" | "ended" | "canceled" | "applied" | string;
  status_label: string;
  starts_on: string | null;
  ends_on: string | null;
  days: number;
  expires_on_before: string | null;
  expires_on_after: string | null;
  note: string;
  created_at: string | null;
  updated_at: string | null;
  ended_on: string | null;
  canceled_at: string | null;
  returned_days: number;
};

export type PauseState = {
  pass_id: string;
  as_of: string;
  paused: boolean;
  current: PauseView | null;
  scheduled: PauseView[];
  history: PauseView[];
  count: number;
  pause_days_total: number;
  extension_days_total: number;
  expires_on: string | null;
  rule: string;
};

export type PauseResult = { pause: PauseView; pass: unknown; state: PauseState };

export type HybridBalance = {
  pass_id: string;
  as_of: string;
  kind: "hybrid" | "count" | "period" | "unknown" | string;
  is_hybrid: boolean;
  product_name: string;
  business: { name: string; branch?: string | null };
  count: {
    total: number | null;
    used: number | null;
    remaining: number | null;
    exhausted: boolean | null;
    remaining_value: number | null;
    value_note: string | null;
  };
  period: {
    expires_on: string | null;
    days_left: number | null;
    active_days_left: number | null;
    expired: boolean | null;
    paused: boolean;
    pause: PauseView | null;
  };
  pace: {
    basis: "given" | "observed" | "unknown" | string;
    per_week: number | null;
    rate_per_day: number | null;
    exhaust_on: string | null;
    will_exhaust_before_expiry: boolean | null;
    projected_unused_sessions: number | null;
    note?: string | null;
  };
  required_per_week: number | null;
  limiting: { factor: "count" | "period" | "unknown" | string; label: string; detail: string };
  status: string;
  status_label: string;
  headline: string;
  conflicts: { code: string; message: string }[];
  rules: string[];
  rule_version: number;
  note: string;
};

export type HybridSummary = {
  as_of: string;
  count: number;
  hybrid_count: number;
  items: HybridBalance[];
  rules: string[];
  rule_version: number;
  note: string;
};

export type VendorPriceStats = {
  count: number;
  median: number | null;
  min: number | null;
  max: number | null;
  median_per_session: number | null;
  per_session_count: number;
  latest_observed_on: string | null;
  public_sample_count: number;
  verified_report_count: number;
  sufficient_for_rank: boolean;
};

export type VendorCompareVendor = {
  vendor_id: string;
  name: string;
  branch: string | null;
  industry: string | null;
  region: string | null;
  district: string | null;
  neighborhood: string | null;
  business_status: string;
  business_status_label: string;
  business_status_checked: boolean;
  price: VendorPriceStats;
  transfer: { listing_count: number; lowest_price: number | null; lowest_price_per_session: number | null };
  my_passes: { pass_id: string; product_name: string; price: number | null; remaining_sessions: number | null; expires_on: string | null }[];
  my_pass_count: number;
  rankable: boolean;
  badges: string[];
};

export type VendorCompare = {
  industry: string;
  as_of: string;
  filters: { region: string | null; district: string | null; neighborhood: string | null; vendor_ids: string[] | null };
  criteria: { key: string; label: string }[];
  count: number;
  vendors: VendorCompareVendor[];
  summary: {
    comparable_count: number;
    cheapest: { vendor_ids: string[]; median: number } | null;
    cheapest_per_session: { vendor_ids: string[]; median_per_session: number } | null;
    most_samples: { vendor_ids: string[]; sample_count: number } | null;
    most_listings: { vendor_ids: string[]; listing_count: number } | null;
    highlights: string[];
  };
  note: string;
};

export type SearchSnippet = { text: string; highlights: [number, number][] };

export type EvidenceSearchHit = {
  evidence_id: string;
  kind: string;
  kind_label: string;
  filename: string | null;
  status: string;
  status_label: string;
  pass_id: string | null;
  case_id: string | null;
  business_name: string | null;
  signed_on: string | null;
  amount: number | null;
  linked_pass: { pass_id: string; place: string; business_name: string; product_name: string } | null;
  text_source: "full_text" | "excerpt" | "none" | string;
  text_source_label: string;
  matched_terms: string[];
  matched_in: string[];
  match_count: number;
  score: number;
  snippets: SearchSnippet[];
  created_at: string | null;
  updated_at: string | null;
};

export type EvidenceSearchResult = {
  query: string;
  tokens: string[];
  count: number;
  total: number;
  limit: number;
  items: EvidenceSearchHit[];
  scope: { pass_id: string | null; kind: string | null; status: string | null };
  note: string;
};

export type EvidenceBundleItem = {
  index: number;
  evidence_id: string;
  kind: string;
  kind_label: string;
  filename: string | null;
  source: string | null;
  status: string;
  status_label: string;
  pass_id: string | null;
  case_id: string | null;
  scope_match: string | null;
  has_original: boolean;
  has_text: boolean;
  text_source: string;
  text_chars: number;
  created_at: string | null;
  file: string;
};

export type EvidenceBundle = {
  bundle_id: string;
  scope: "case" | "pass" | "custom" | string;
  scope_label: string;
  pass_id: string | null;
  case_id: string | null;
  title: string;
  filename: string;
  item_count: number;
  items: EvidenceBundleItem[];
  created_at: string;
  disclaimer: string;
  download_url: string;
};

export const BALANCE_KIND_LABEL: Record<string, string> = {
  hybrid: "복합 이용권",
  count: "횟수제",
  period: "기간제",
  unknown: "확인 필요",
};

export const PAUSE_PRESET_DAYS = [7, 14, 28, 56];

export function balanceKindLabel(kind: string): string {
  return BALANCE_KIND_LABEL[kind] ?? "이용권";
}

export function balanceTone(status: string): BalanceTone {
  if (status === "paused") return "amber";
  if (status === "active") return "forest";
  if (status === "exhausted" || status === "done") return "line";
  if (status === "expired" || status === "expired_with_remaining") return "coral";
  return "";
}

export function limitingTone(factor: string): BalanceTone {
  if (factor === "count") return "coral";
  if (factor === "period") return "amber";
  return "line";
}

export function remainingPct(remaining: number | null, total: number | null): number | null {
  if (remaining == null || total == null || total <= 0) return null;
  return Math.max(0, Math.min(100, Math.round((remaining / total) * 100)));
}

export function countText(value: number | null, unit: string): string {
  return value == null ? "확인 필요" : `${value.toLocaleString("ko-KR")}${unit}`;
}

export function pauseStatusTone(status: string): BalanceTone {
  if (status === "active") return "amber";
  if (status === "scheduled") return "forest";
  if (status === "applied") return "forest";
  if (status === "canceled") return "line";
  return "";
}

export function pauseRangeLabel(p: Pick<PauseView, "kind" | "starts_on" | "ends_on" | "days">): string {
  if (p.kind === "extension") return `만료일 +${p.days}일`;
  if (!p.starts_on || !p.ends_on) return `${p.days}일`;
  return `${p.starts_on} ~ ${p.ends_on} · ${p.days}일`;
}

/** 업체 비교 표의 칸 하나. 값이 없으면 지어내지 않고 "모인 가격 없음"/"없음"으로 적는다. */
export function vendorMetricText(v: VendorCompareVendor, key: string): string {
  switch (key) {
    case "business_status":
      return v.business_status_label;
    case "sample_count":
      return v.price.count > 0 ? `가격 ${v.price.count}건` : "모인 가격 없음";
    case "median_price":
      return v.price.median == null ? "모인 가격 없음" : `${v.price.median.toLocaleString("ko-KR")}원`;
    case "median_per_session":
      return v.price.median_per_session == null
        ? "모인 가격 없음"
        : `${v.price.median_per_session.toLocaleString("ko-KR")}원`;
    case "listing_count":
      return v.transfer.listing_count > 0 ? `${v.transfer.listing_count}건` : "없음";
    case "my_pass_count":
      return v.my_pass_count > 0 ? `${v.my_pass_count}장` : "없음";
    default:
      return "—";
  }
}

export function vendorTitle(v: Pick<VendorCompareVendor, "name" | "branch">): string {
  return `${v.name}${v.branch ? ` ${v.branch}` : ""}`;
}

/** 스니펫의 강조 구간([start, end])을 error 없이 자를 수 있게 정리한다. */
export function highlightParts(text: string, highlights: [number, number][]): { text: string; hit: boolean }[] {
  const ranges: [number, number][] = [];
  for (const [rawS, rawE] of [...(highlights ?? [])].sort((a, b) => a[0] - b[0])) {
    const s = Math.max(0, Math.min(text.length, rawS));
    const e = Math.max(s, Math.min(text.length, rawE));
    if (e <= s) continue;
    const last = ranges[ranges.length - 1];
    if (last && s <= last[1]) last[1] = Math.max(last[1], e);
    else ranges.push([s, e]);
  }
  const out: { text: string; hit: boolean }[] = [];
  let cursor = 0;
  for (const [s, e] of ranges) {
    if (s > cursor) out.push({ text: text.slice(cursor, s), hit: false });
    out.push({ text: text.slice(s, e), hit: true });
    cursor = e;
  }
  if (cursor < text.length) out.push({ text: text.slice(cursor), hit: false });
  return out.length ? out : [{ text, hit: false }];
}

export function bundleSummary(b: Pick<EvidenceBundle, "item_count" | "scope_label" | "created_at">): string {
  const date = (b.created_at ?? "").slice(0, 10);
  return `증빙 ${b.item_count}개 · ${b.scope_label}${date ? ` · ${date}` : ""}`;
}

export function safeDownloadName(name: string | null | undefined): string {
  const base = ((name ?? "").split(/[\\/]/).pop() ?? "").trim();
  const cleaned = base.replace(/[^\w.\-가-힣]+/g, "_").replace(/^_+|_+$/g, "");
  return cleaned || "ttedon-evidence.zip";
}
