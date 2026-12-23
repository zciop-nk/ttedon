"use client";
// 먼저 찾은 기회 패널 (F12-03 · E09). GET /api/opportunities — 양도·환불·가격 기회를
// 결정형 규칙으로 먼저 찾아 보여 준다. 서버가 찾은 기회 알림은 알림함에도 한 번만 저장된다.
import { useEffect, useState } from "react";
import { RowLink } from "@/components/td/flow";
import { SecHead } from "@/components/td/v41";
import { request } from "@/lib/api";
import { opportunityAmount, opportunityHeadline, opportunityTone, type OpportunityResult } from "@/lib/opportunity";

export function OpportunityPanel({ reloadKey = 0 }: { reloadKey?: number }) {
  const [data, setData] = useState<OpportunityResult | null>(null);
  useEffect(() => {
    const ac = new AbortController();
    request<OpportunityResult>("/api/opportunities", { signal: ac.signal })
      .then((x) => { if (!ac.signal.aborted) setData(x); })
      .catch(() => { /* 기회를 못 불러와도 화면은 그대로 보여 준다 */ });
    return () => ac.abort();
  }, [reloadKey]);
  if (!data || data.count === 0) return null;
  return <section className="mt-16" aria-label="먼저 찾은 기회">
    <SecHead num="02" title="먼저 찾은 기회" right={opportunityHeadline(data.counts)} />
    <div className="stack">
      {data.items.map((it) => <RowLink key={it.opportunity_id} href={it.href} chip={it.label} tone={opportunityTone(it.kind)}
        title={it.title} sub={it.message} end={opportunityAmount(it) || undefined} />)}
    </div>
    <p className="cap mt-8">{data.note}</p>
  </section>;
}
