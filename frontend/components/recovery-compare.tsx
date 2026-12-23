"use client";
// 03-02 경로별 회수 가능액 비교 · 03-06 시간 비용 제안. GET /api/cases/{id}/recovery-comparison.
// 경로마다 금액은 더하지 않고, 모르는 금액은 0으로 채우지 않는다.
import { useEffect, useState } from "react";
import { p0b, type RecoveryComparison } from "@/lib/api";

const man = (n: number | null | undefined) => n == null ? "모름" : `${n.toLocaleString("ko-KR")}원`;

export function RecoveryCompare({ caseId }: { caseId: string }) {
  const [d, setD] = useState<RecoveryComparison | null>(null);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    const ac = new AbortController();
    p0b.recoveryComparison(caseId, ac.signal).then(setD).catch((e) => {
      if (!(e instanceof DOMException && e.name === "AbortError")) setGone(true);
    });
    return () => ac.abort();
  }, [caseId]);
  if (gone || !d) return null;
  return <section aria-label="경로별 회수 가능액 비교">
    <p className="sub">{d.sum_note}</p>
    <div className="mt-8">
      {d.routes.map((r) => <div key={r.route} className="ev">
        <div className="row between" style={{ gap: 8 }}>
          <b style={{ fontSize: 15 }}>{r.label}</b>
          <span className="num" style={{ fontWeight: 700 }}>{r.value_kind === "sessions" && r.remaining_sessions != null ? `남은 ${r.remaining_sessions}회` : r.known ? man(r.amount) : "모름"}</span>
        </div>
        <p className="cap mt-8">{r.in_case ? "요청서를 준비했어요" : "따로 이용할 수 있어요"} · 예상 {r.time_cost.minutes}분</p>
        {r.reason && <p className="cap mt-4">{r.reason}</p>}
        {r.excluded_reason && <p className="cap mt-4">{r.excluded_reason}</p>}
        <p className="cap mt-4">{r.basis}</p>
      </div>)}
    </div>
    <p className="cap mt-8">{d.time_cost.message}</p>
  </section>;
}
