"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { request, wave, type Goal, type LoanView } from "@/lib/api";
import type { Case, Pass } from "@/lib/types";
import { calendarEntries, ledgerSummary } from "@/lib/refund-calendar";
import { passSummary } from "@/lib/pass-summary";

function today() {
  return new Date(Date.now() + 9 * 3600000).toISOString().slice(0,10);
}
const won = (n:number) => n.toLocaleString("ko-KR") + "원";

export function MoneySummary({passes, loans, cases}:{passes:Pass[]; loans:LoanView[]; cases:Case[]}) {
  const [date,setDate] = useState(today);
  const [pace,setPace] = useState<Record<string,string>>({});
  const [goals,setGoals] = useState<Goal[] | null>(null);
  const [error,setError] = useState("");
  const [refund,setRefund] = useState<ReturnType<typeof ledgerSummary> | null>(null);
  const [failed,setFailed] = useState(false);
  const [busy,setBusy] = useState(false);
  useEffect(() => {
    const ac = new AbortController();
    const timer = setInterval(() => setDate(today()),60000);
    wave.refundChecks(ac.signal).then(r => {
      if (!ac.signal.aborted) setRefund(ledgerSummary(calendarEntries(r.checks)));
    }).catch(() => { if (!ac.signal.aborted) setFailed(true); });
    wave.goals(ac.signal).then(setGoals).catch(() => {
      if (!ac.signal.aborted) setError("맡긴 일 목록을 불러오지 못했어요.");
    });
    return () => { ac.abort(); clearInterval(timer); };
  },[]);
  const {total,rows,review} = passSummary(passes,date,pace);
  const active = loans.filter(v => v.loan.status === "active" && v.loan.role === "lender");
  const due = rows.filter(r => r.days !== null && r.days <= 7);
  async function prepare(id:string) {
    setBusy(true);
    setError("");
    try {
      const goal = await request<Goal>("/api/goals", { method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({case_id:id, start_paused:true}) });
      setGoals(old => [goal,...(old ?? []).filter(g => g.goal_id !== goal.goal_id)]);
    } catch {
      setError("준비 상태를 확인할 수 없어요. 맡긴 일에서 먼저 확인해 주세요.");
    } finally { setBusy(false); }
  }
  return <section className="my-4 rounded-2xl bg-slate-50 p-4 text-slate-900" aria-label="내 돈 요약">
    <h2 className="text-lg font-bold">내 돈 한눈에</h2>
    <p className="mt-2">남은 횟수권 가치 · {rows.length ? won(total) : "계산 가능한 이용권 없음"}</p>
    <p>빌려준 돈 잔액 · {active.some(v => v.balance == null) ? "확인 필요" : won(active.reduce((s,v) => s + (v.balance ?? 0),0))}</p>
    <Link href="/refunds" className="mt-2 block rounded-xl bg-white p-3">
      {refund ? <>
        <p>환불 예정 잔액 · {won(refund.due)}{refund.unknownDue ? " + 금액 미정 건" : ""}</p>
        <p>입금 확인 기록 · {won(refund.received)}</p>
        <small>직접 기록한 수령액이에요. 은행 입금 대조는 하지 않았어요.</small>
      </> : failed ? "환불 달력에서 내역 다시 확인하기" : "환불 내역을 확인하고 있어요"}
    </Link>
    <p className="my-2 text-sm">결제액을 횟수로 나눈 참고값이에요. 환불액은 달라질 수 있어요. 만료일 당일까지 포함해요.</p>
    {review > 0 && <p>만료 또는 정보 확인 필요 {review}건은 합계에서 뺐어요.</p>}
    <div role="status">{due.length > 0 && <strong>오늘부터 7일 안에 {due.length}건이 끝나요.</strong>}</div>
    {rows.map(r => {
      const p = passes.find(x => x.pass_id === r.id)!;
      const goal = goals?.find(g => g.pass_id === r.id);
      const candidates = cases.filter(c => c.pass_id === r.id && c.decision === "ACTION" && (!c.latest_case_id || c.latest_case_id === c.case_id));
      return <div className="mt-3 rounded-xl bg-white p-3" key={r.id}>
        <strong>{p.business.name} · {p.contract.product_name}</strong>
        <p>{r.remaining}회 남음 · {won(r.value)}</p>
        {r.days === null ? <p>만료일 확인 필요</p> : <>
          <label>{r.days}일 남음 · 평소 이용 횟수
            <select className="mt-1 block w-full rounded-lg border p-2" value={pace[r.id] ?? ""}
              onChange={e => setPace({...pace,[r.id]:e.target.value})}>
              <option value="">주당 횟수 선택</option>
              {Array.from({length:8},(_,i) => <option key={i} value={i}>주 {i}회</option>)}
            </select>
          </label>
          <p aria-live="polite">{r.plan && (r.plan.unused ? "이대로라면 " + r.plan.unused + "회(" + won(r.plan.atRisk) + ")가 남을 수 있어요. 연장 조건을 확인해 보세요." : "이 속도면 모두 이용할 수 있어요.")}</p>
        </>}
        {goal ? <Link className="link" href={"/goals/"+encodeURIComponent(goal.goal_id)}>{goal.needs_approval ? "승인할 내용 확인" : "맡긴 일 보기"} · {goal.progress.done}/{goal.progress.total}</Link> :
          goals && candidates.length === 1 && <button type="button" className="btn sec mt-2" disabled={busy} onClick={() => prepare(candidates[0].case_id)}>환불 관리 준비하기 (일시정지)</button>}
      </div>;
    })}
    {error && <p role="alert">{error}</p>}
    <Link className="link mt-3 inline-block" href="/goals">맡긴 일 전체 보기</Link>
  </section>;
}
