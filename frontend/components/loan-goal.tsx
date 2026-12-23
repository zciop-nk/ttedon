"use client";
// 차용 장기 목표(05-07): '빌려준 돈 끝까지 받기' 맡기기·진행·취소. 완료는 서버의 양측 확인 완료 판정만.
import { useEffect, useState } from "react";
import { Button, Sheet } from "@/components/ui";
import { Fold, TaskTimeline, type StepState } from "@/components/td/flow";
import { errorMessage, request } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import { GOAL_STATUS } from "@/lib/goal";

type Step = { kind: string; title: string; status: string; result: Record<string, unknown> };
type LG = { goal_id: string; loan_id: string; status: string; plan_version: number; next_check_on: string | null; steps: Step[]; replan_reasons: { reason: string }[] };
// 맡긴 일 상태 이름은 이용권·차용 모두 lib/goal.ts 한 곳에서 씁니다.
const STATUS: Record<string, string> = Object.fromEntries(Object.entries(GOAL_STATUS).map(([k, v]) => [k, v.label]));
const STEP: Record<string, string> = { done: "완료", waiting_external: "기다림", blocked: "멈춤", pending: "대기" };

export function LoanGoal({ loanId, onChange }: { loanId: string; onChange?: () => void }) {
  const [g, setG] = useState<LG | null>(null);
  const [stop, setStop] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => {
    const ac = new AbortController();
    request<LG[]>("/api/loan-goals", { signal: ac.signal }).then((all) => setG(all.find((x) => x.loan_id === loanId && x.status !== "cancelled") ?? null)).catch(() => {});
    return () => ac.abort();
  }, [loanId]);
  async function go(path: string, body?: unknown) {
    setBusy(true); setErr("");
    try { setG(await request<LG>(path, { method: "POST", ...(body ? { body: JSON.stringify(body) } : {}) })); onChange?.(); }
    catch (e) { setErr(errorMessage(e)); } finally { setBusy(false); }
  }
  if (!g) return <Fold title="떼돈에게 끝까지 맡기기" sub="갚기로 한 날부터 양쪽 확인까지">
    <p className="sub">약속한 날이 다가오거나 돈이 들어오면 다음 할 일을 챙겨 드려요. 상대에게 할 말은 먼저 보여 드리고, 실제로 보내지 않아요.</p>
    <button type="button" className="btn sec mt-12" disabled={busy} onClick={() => go("/api/loan-goals", { loan_id: loanId })}>{busy ? "맡기는 중…" : "끝까지 맡기기"}</button>
    {err && <p className="td-err mt-8" role="alert">{err}</p>}
  </Fold>;
  const final = g.status === "completed" || g.status === "cancelled";
  const state = (x: string): StepState => x === "done" ? "done" : x === "waiting_external" ? "wait" : x === "blocked" ? "fail" : "next";
  const steps = g.steps.map((s) => ({ key: s.kind, state: state(s.status), title: s.title, detail: STEP[s.status] }));
  return <Fold title="떼돈이 맡은 일" sub={`${STATUS[g.status] ?? "확인하는 중"}${g.next_check_on ? ` · 다음 확인 ${formatDate(g.next_check_on)}` : ""}`} open>
    <TaskTimeline groups={[{ title: "끝낸 일", steps: steps.filter((s) => s.state === "done") }, { title: "기다리는 일", steps: steps.filter((s) => s.state === "wait" || s.state === "fail") }, { title: "다음에 할 일", steps: steps.filter((s) => s.state === "next") }]} />
    {g.replan_reasons.length > 0 && <p className="sub">다음 계획을 바꿨어요 · {g.replan_reasons[g.replan_reasons.length - 1].reason}</p>}
    {!final && <div className="btn-row mt-12">
      <button type="button" className="btn sec sm" disabled={busy} onClick={() => setStop(true)}>그만 맡기기</button>
      <button type="button" className="btn ghost sm" disabled={busy} onClick={() => go(`/api/loan-goals/${encodeURIComponent(g.goal_id)}/advance`)}>{busy ? "확인 중…" : "지금 다시 확인"}</button>
    </div>}
    {err && <p className="td-err mt-8" role="alert">{err}</p>}
    <div className="sj"><Sheet open={stop} title="그만 맡길까요?" onClose={() => setStop(false)}
      footer={<><Button variant="outline" onClick={() => setStop(false)}>계속 맡기기</Button><Button disabled={busy} onClick={async () => { await go(`/api/loan-goals/${encodeURIComponent(g.goal_id)}/cancel`); setStop(false); }}>그만 맡기기</Button></>}>
      <p>이제 날짜를 확인하거나 할 말을 준비하지 않아요. 기록은 그대로 남고, 언제든 다시 맡길 수 있어요.</p></Sheet></div>
  </Fold>;
}
