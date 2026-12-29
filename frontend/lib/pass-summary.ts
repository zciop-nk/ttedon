import { forecast } from "./pass-forecast.ts";

type Item = {
  pass_id: string;
  contract: { total_sessions: number | null; expires_on?: string | null; price: number | null };
  payment: { amount: number };
  usage: { used_sessions: number | null };
  resolutions?: { settles_all?: boolean }[];
};

function dateDay(s?: string | null) {
  if (!s || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return null;
  const ms = Date.parse(s);
  return Number.isFinite(ms) && new Date(ms).toISOString().slice(0,10) === s ? ms / 86400000 : null;
}

export function passSummary(passes: Item[], today: string, pace: Record<string,string>) {
  const day = dateDay(today);
  const seen = new Set<string>();
  const rows = [];
  let review = 0;
  let total = 0;
  for (const p of passes) {
    if (seen.has(p.pass_id)) continue;
    seen.add(p.pass_id);
    if (p.resolutions?.some(r => r.settles_all)) continue;
    const {price, total_sessions, expires_on} = p.contract;
    const used = p.usage.used_sessions;
    if (total_sessions == null || used == null || price !== p.payment.amount) {
      review++;
      continue;
    }
    const end = dateDay(expires_on);
    const days = end == null || day == null ? null : end - day + 1;
    const weekly = pace[p.pass_id] ?? "";
    const info = forecast({ amount:String(price), total:String(total_sessions), used:String(used),
      days:days != null && days > 0 && weekly ? String(days) : "", weekly:days != null && days > 0 ? weekly : "" });
    if ("error" in info) { review++; continue; }
    if (!info.remaining) continue;
    if (days !== null && days <= 0) { review++; continue; }
    total += info.value;
    rows.push({id:p.pass_id, days, ...info});
  }
  rows.sort((a,b) => (a.days ?? Infinity) - (b.days ?? Infinity));
  return { rows, review, total };
}
