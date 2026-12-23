// B18 운영 분석 · B09 공유 유입 · B10 실험 — /admin/analytics 화면의 표·비율 문구.
import type {
  AdminAnalyticsDaily,
  AdminDailyRow,
  AdminExperiments,
  AdminPartners,
  AdminShareFunnel,
} from "./v2-api.ts";

const WEEKDAY = ["일", "월", "화", "수", "목", "금", "토"];

/** "2026-12-23" → "12-23 (수)" */
export function dayLabel(date: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (!m) return date;
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  if (Number.isNaN(d.getTime())) return date;
  return `${m[2]}-${m[3]} (${WEEKDAY[d.getUTCDay()]})`;
}

export function formatRate(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(1)}%`;
}

export function formatMetric(value: number | null | undefined, key: string): string {
  const n = typeof value === "number" && Number.isFinite(value) ? value : 0;
  const text = n.toLocaleString("ko-KR");
  return key.endsWith("_krw") ? `${text}원` : text;
}

/** 일별 표의 행 라벨을 붙여 최신 날짜가 위로 오게 뒤집는다(화면용). */
export function dailyRowsNewestFirst(daily: AdminAnalyticsDaily): (AdminDailyRow & { label: string })[] {
  return [...daily.daily].reverse().map((row) => ({ ...row, label: dayLabel(row.date) }));
}

/** 요약 카드에 쓸 핵심 합계 — 서버가 준 metrics 순서를 유지한다. */
export function summaryCards(daily: AdminAnalyticsDaily): { key: string; label: string; value: string }[] {
  return daily.metrics.map((m) => ({
    key: m.key,
    label: m.label,
    value: formatMetric(daily.totals?.[m.key], m.key),
  }));
}

export function shareFunnelSummary(funnel: AdminShareFunnel): { label: string; value: string }[] {
  return [
    { label: "공유 링크", value: `${funnel.share_count}개 (열림 ${funnel.active_share_count})` },
    { label: "유입 클릭", value: formatMetric(funnel.counts.click, "click") },
    { label: "무료 확인", value: formatMetric(funnel.counts.free, "free") },
    { label: "유료 잠금해제", value: formatMetric(funnel.counts.paid, "paid") },
    { label: "클릭→무료", value: formatRate(funnel.conversion.click_to_free) },
    { label: "무료→유료", value: formatRate(funnel.conversion.free_to_paid) },
    { label: "클릭→유료", value: formatRate(funnel.conversion.click_to_paid) },
  ];
}

export function experimentRows(experiments: AdminExperiments): { experiment: string; variant: string; assigned: string; exposed: string; converted: string; rate: string }[] {
  const rows: { experiment: string; variant: string; assigned: string; exposed: string; converted: string; rate: string }[] = [];
  for (const exp of experiments.experiments) {
    for (const g of exp.groups) {
      rows.push({
        experiment: exp.experiment,
        variant: g.variant,
        assigned: formatMetric(g.assigned, "assigned"),
        exposed: formatMetric(g.exposed, "exposed"),
        converted: formatMetric(g.converted, "converted"),
        rate: formatRate(g.conversion_rate),
      });
    }
  }
  return rows;
}

export function partnerRows(partners: AdminPartners): { offer: string; clicks: string; bookings: string; rate: string }[] {
  return partners.offers.map((o) => ({
    offer: [o.vendor_name, o.title].filter(Boolean).join(" · ") || o.offer_id,
    clicks: formatMetric(o.clicks, "clicks"),
    bookings: formatMetric(o.bookings, "bookings"),
    rate: formatRate(o.conversion_rate),
  }));
}

export function analyticsPeriodLabel(daily: AdminAnalyticsDaily): string {
  return `${daily.from} ~ ${daily.to} · 최근 ${daily.days}일 (${daily.timezone})`;
}
