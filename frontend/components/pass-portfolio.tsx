"use client";
// P0-04 여러 이용권 함께 보기 — GET /api/award/pass-portfolio. 순서는 서버가 정한 그대로예요.
// 목록을 다 읽지 않고도 '뭐부터 쓸지' 알 수 있게, 접힌 제목에 결론을 먼저 적어요. 이용권이 두 장 이상일 때만 보여요.
import { useEffect, useState } from "react";
import { AvailabilityEditor } from "@/components/availability-editor";
import { Fold } from "@/components/td/flow";
import { Chip } from "@/components/td/ui";
import { award, type PassPortfolio } from "@/lib/api";
import { downloadIcs, icsFileName, wonKrw } from "@/lib/award";
import { easyDates, formatDate } from "@/lib/copy";
import { passTag } from "@/lib/today";
import type { Pass } from "@/lib/types";

const CAL: Record<string, string> = {
  google_calendar: "Google 캘린더 일정과 겹치는지 확인했어요.", not_connected: "캘린더를 연결하지 않아서 내 일정과 겹치는지는 몰라요.",
  stub_not_real: "연습용 일정으로 확인했어요. 실제 내 일정이 아니에요.", reauth_required: "Google 연결이 끝나서 일정을 확인하지 못했어요. 설정에서 다시 연결해 주세요.",
  error: "캘린더를 읽지 못해 일정과 겹치는지 몰라요.",
};

export function PassPortfolio({ passes = [] }: { passes?: Pass[] }) {
  const [d, setD] = useState<PassPortfolio | null>(null);
  useEffect(() => {
    const ac = new AbortController();
    award.portfolio(ac.signal).then(setD).catch(() => setD(null));
    return () => ac.abort();
  }, []);
  if (!d || d.pass_count < 2) return null;
  // 문을 닫았거나 다 썼거나 만료된 이용권은 "뭐부터 쓸지"에서 빼요.
  const rows = d.passes.filter((p) => !p.unusable_reason).sort((a, b) => a.recommended_order - b.recommended_order), first = rows[0];
  if (rows.length < 2) return null;
  const tagOf = (id: string) => { const x = passes.find((q) => q.pass_id === id); return x ? passTag(x, passes) : ""; };
  const place = (p: typeof first) => `${p.business.name}${p.business.branch ? ` ${p.business.branch}` : ""}`;
  const name = (p: typeof first) => { const t = tagOf(p.pass_id); return t ? `${place(p)} (${t})` : place(p); };
  return <div className="folds" style={{ marginTop: 24 }}><Fold title="어떤 이용권부터 쓸까요?" sub={`${name(first)}부터 챙기면 좋아요`}>
    <ol className="rank">{rows.map((p) => <li key={p.pass_id}>
      <b>{place(p)}</b>{tagOf(p.pass_id) && <span className="cap"> {tagOf(p.pass_id)}</span>} {p.first_to_watch && <Chip tone="forest">먼저</Chip>}
      <p className="sub mt-4">{p.remaining_sessions == null ? "남은 횟수 확인 필요" : `${p.remaining_sessions}회 남음`} · {p.expires_on ? `${formatDate(p.expires_on)}까지` : "만료일 확인 필요"}</p>
      {p.conflicts.filter((c) => c.type !== "expiry_collision").map((c, i) => <p key={i} className="sub mt-4" style={{ color: "var(--red)" }}>{easyDates(c.message)}</p>)}
      <details className="rec-detail"><summary>다 못 쓸 것 같다면</summary><ul className="plain">{p.alternatives.map((a) => <li key={a.kind}><b>{a.label}</b> · {a.contract_clause_found ? "계약서에 있어요" : "계약서에 없어서 가게에 물어봐야 해요"}
        {a.estimated_value != null && <span className="cap"> · 남은 횟수 값 {wonKrw(a.estimated_value)}(단순 환산, 실제 환불액 아님)</span>}</li>)}</ul></details></li>)}</ol>
    {d.conflicts.filter((c) => c.type === "expiry_collision").map((c, i) => <p key={i} className="guard amber mt-12">{easyDates(c.message)}</p>)}
    <p className="cap mt-12">{CAL[d.calendar.source] ?? d.calendar.note}</p>
    <AvailabilityEditor />
    {d.ics_drafts.length > 0 && <><h3 className="lbl-s">캘린더에 넣을 파일</h3>
      <p className="sub">내려받아 직접 넣어 주세요. 자동으로 등록하지 않아요.</p>
      {d.ics_drafts.slice(0, 4).map((x) => <button key={x.uid} type="button" className="btn sec sm mt-8" onClick={() => downloadIcs(icsFileName(x.pass_id, x.kind, x.date), x.ics)}>{formatDate(x.date)} {x.label}</button>)}</>}
  </Fold></div>;
}
