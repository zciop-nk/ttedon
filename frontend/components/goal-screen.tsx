"use client";
// 맡긴 일 상세 (후속 고도화 04·05). 모든 진행 상태는 GET /api/goals/{id}의 서버 단계 상태 그대로예요(화면이 꾸미지 않음).
// 끝낸 일 → 내가 할 일 → 기다리는 일 → 다음. 도구·계획 버전 같은 기술 기록은 맨 아래 '상세 실행 기록'에만 있어요.
// 승인은 여기서 하지 않고 사건의 요청서 검토 화면으로 보내요. 다시 확인·멈춤·재개·취소만 이 화면에서 해요.
import Link from "next/link";
import { useState } from "react";
import { WorkAccess } from "./work-access";
import { GoalControls } from "./goal-controls";
import { GoalTools } from "./goal-tools";
import { ReplyFollowups } from "./reply-followups";
import { ProductShell } from "@/components/product-shell";
import { Fold, Lead, PlanDiff, RowLink, TaskTimeline, type FlowStep, type StepState } from "@/components/td/flow";
import { TdIcon } from "@/components/td/icon";
import { Failed, Loading, useServer } from "@/components/td/state";
import { Button, Sheet } from "@/components/ui";
import { api, errorMessage, wave, type Goal, type GoalStep } from "@/lib/api";
import { easyDates, formatDate } from "@/lib/copy";
import { isPending } from "@/lib/presentation";
import { STEP_MARK, TOOL_LABEL, goalStatus, stepSummary, stepTitle } from "@/lib/goal";

const when = (iso: string) => new Date(iso).toLocaleString("ko-KR", { timeZone: "Asia/Seoul", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
const isPast = (day: string) => day < new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" });
const stateOf = (s: GoalStep["status"]): StepState => s === "done" ? "done" : s === "waiting_approval" ? "mine" : s === "running" ? "running" : s === "waiting_external" ? "wait"
  : s === "failed" || s === "blocked" ? "fail" : s === "skipped" || s === "cancelled" ? "skip" : "next";
const LEFT = ["pending", "running", "waiting_approval", "waiting_external", "blocked", "failed"];

export function GoalScreen({ id }: { id: string }) {
  const { data, setData, error, reload } = useServer<Goal>(async (signal) => {
    const g = await wave.goal(id, signal);
    if (!g.needs_approval) return g;
    // 요청서를 이미 다 보고 왔는데 '내가 볼 차례'로 남지 않게, 서버에 지금 상태를 한 번 확인시켜요.
    const drafts = await api.drafts(g.case_ids[g.case_ids.length - 1], signal).catch(() => null);
    return drafts?.length && !drafts.some(isPending) ? wave.goalAction(id, "advance").catch(() => g) : g;
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [fail, setFail] = useState("");
  const [ask, setAsk] = useState<"pause" | "cancel" | null>(null);
  async function act(action: "advance" | "pause" | "resume" | "cancel") {
    setBusy(action); setFail("");
    try { setData(await wave.goalAction(id, action)); } catch (e) { setFail(errorMessage(e)); } finally { setBusy(null); setAsk(null); }
  }
  const shell = (body: React.ReactNode, cta?: React.ReactNode) => <ProductShell current="/goals" back="/goals" title="맡긴 일" cta={cta}>{body}</ProductShell>;
  if (error) return shell(<Failed message={error} onRetry={reload} />);
  if (!data) return shell(<Loading>맡긴 일을 불러오고 있어요.</Loading>);
  const g = data, st = goalStatus(g.status);
  const caseId = g.case_ids[g.case_ids.length - 1], caseHref = `/cases/${encodeURIComponent(caseId)}`;
  const final = g.status === "completed" || g.status === "cancelled";
  const stopped = g.status === "paused" || g.status === "on_hold";
  const steps = g.steps.map((s): FlowStep & { state: StepState } => ({ key: s.step_id, state: stateOf(s.status), title: stepTitle(s),
    detail: [s.error, stepSummary(s.kind, s.result), s.status === "failed" || s.status === "blocked" ? STEP_MARK[s.status].label : null].filter(Boolean).join(" · ") || undefined }));
  const by = (...x: StepState[]) => steps.filter((s) => x.includes(s.state));
  const last = g.replan_reasons[g.replan_reasons.length - 1];
  const before = g.plan_history?.[g.plan_history.length - 1];
  const titles = (kinds: string[]) => kinds.map((k) => stepTitle({ kind: k, title: k })).join(" → ") || "남은 일 없음";

  const cta = final ? undefined : g.needs_approval ? <Link className="btn pri" href={`${caseHref}?view=drafts`}>요청서 검토하러 가기</Link>
    : g.status === "paused" ? <button type="button" className="btn pri" disabled={!!busy} onClick={() => act("resume")}>{busy === "resume" ? "이어 가는 중…" : "다시 이어 가기"}</button>
    : <button type="button" className="btn sec" disabled={!!busy} onClick={() => act("advance")}>{busy === "advance" ? "확인하고 있어요…" : "지금 다시 확인하기"}</button>;

  return shell(<>
    <Lead face={st.face} chip={st.label} tone={st.tone} title={g.title}>{st.line}{g.next_action?.kind === "resolve_blocker" && <b> {g.next_action.label}</b>}{g.next_check_on && !final && (isPast(g.next_check_on) ? <> 약속한 <b>{formatDate(g.next_check_on)}</b>이 지났어요.</> : <> 다음 확인은 <b>{formatDate(g.next_check_on)}</b>이에요.</>)}</Lead>
    {fail && <div className="td-err mt-12" role="alert">{fail}</div>}

    {last && !final && <><h2 className="lbl-s">다음 계획을 바꿨어요</h2>
      <PlanDiff was={before ? titles(before.steps.filter(([, s]) => LEFT.includes(s)).map(([k]) => k)) : "이전 계획"}
        now={titles(g.steps.filter((s) => LEFT.includes(s.status)).map((s) => s.kind))} why={easyDates(last.reason)} />
      <div className="btn-row mt-8"><button type="button" className="btn sec sm" disabled={!!busy} onClick={() => setAsk("cancel")}>여기서 그만두기</button>
        <button type="button" className="btn sec sm" disabled={!!busy || g.status === "paused"} onClick={() => act("advance")}>{busy === "advance" ? "확인 중…" : "계속 챙기기"}</button></div></>}

    <TaskTimeline groups={[{ title: "내가 할 일", steps: by("mine") }, { title: "막힌 일", steps: by("fail") },
      { title: "떼돈이 진행 중인 일", steps: by("running") },
      { title: "답을 기다리는 일", steps: by("wait") },
      { title: "다음 행동", steps: by("next") }, { title: "끝낸 일", steps: by("done") }, { title: "이번에는 건너뛴 일", steps: by("skip") }]} />

    <h2 className="lbl-s">더 보기</h2>
    <RowLink href={caseHref} title="어떤 일 때문인지 보기" sub="확인 결과와 근거" />
    {(g.kind === "refund_recovery" || !g.kind) && <RowLink href={`${caseHref}/refund`} title="환불 진행 보기" sub="예정일과 받은 금액" />}
    <RowLink href={`/goals/${encodeURIComponent(g.goal_id)}/receipt`} title="성과 영수증 보기" sub="끝낸 단계·확인 도구·요청서 기록" />
    <div className="folds">
      {(g.kind === "refund_recovery" || !g.kind) && <ReplyFollowups goalId={g.goal_id} caseId={caseId} />}
      <WorkAccess goal={g} reload={reload} />
      <GoalControls g={g} update={setData} />
      <GoalTools goalId={g.goal_id} version={g.version} status={g.status} onChanged={reload} />
      <Fold title="지나온 기록" sub={`${g.history.length}건`}>
        <ul className="plain">{g.history.slice().reverse().slice(0, 12).map((h, i) => <li key={i}>{h.message} <span className="cap">{when(h.at)}</span></li>)}</ul></Fold>
      <Fold title="상세 실행 기록" sub="떼돈이 쓴 도구와 계획 버전">
        <p className="sub">계획 {g.plan_version}판 · 단계 {g.progress.total}개 중 {g.progress.done}개 지나감(건너뜀 포함) · {when(g.updated_at)} 확인</p>
        <p className="sub">{g.planner.kind === "deep_agents" ? `하위 에이전트 검토에 AI를 ${g.planner.model_calls}번 썼어요.` : "규칙과 확인 도구로 진행했어요. AI 호출은 쓰지 않았어요."}</p>
        <GoalReport g={g} />
        <ul className="plain mt-8">{g.steps.map((s) => <li key={s.step_id}><b>{s.title}</b> · {STEP_MARK[s.status]?.label ?? s.status}
          {s.evidence.length > 0 && <span className="cap"> · {s.evidence.map((e) => `${TOOL_LABEL[e.tool] ?? e.tool}${e.ok ? "" : "(실패)"}`).join(", ")}</span>}</li>)}</ul>
        {g.replan_reasons.map((r) => <p key={r.version} className="cap">{r.version}판으로 바뀐 이유 · {r.reason} ({when(r.at)})</p>)}
      </Fold>
    </div>
    {!final && <div className="btn-row mt-16">
      {stopped ? g.status === "on_hold" && <button type="button" className="btn text" disabled={!!busy} onClick={() => act("resume")}>{busy === "resume" ? "이어 가는 중…" : "다시 이어 가기"}</button>
        : <button type="button" className="btn text" disabled={!!busy} onClick={() => setAsk("pause")}><TdIcon name="pause" />잠시 멈추기</button>}
      <button type="button" className="btn text" style={{ color: "var(--ink-3)" }} disabled={!!busy} onClick={() => setAsk("cancel")}>맡긴 일 취소</button>
    </div>}
    <div className="sj"><Sheet open={!!ask} title={ask === "pause" ? "잠시 멈출까요?" : "맡긴 일을 그만둘까요?"} onClose={() => { if (!busy) setAsk(null); }}
      footer={<><Button variant="outline" disabled={!!busy} onClick={() => setAsk(null)}>돌아가기</Button><Button disabled={!!busy} onClick={() => ask && act(ask)}>{busy ? "처리 중이에요" : ask === "pause" ? "멈추기" : "그만두기"}</Button></>}>
      <div className="td"><p className="p">{ask === "pause" ? "다시 시작할 때까지 확인·알림·요청서 준비를 모두 쉬어요. 지금까지 한 일은 남아요." : "이제 확인하거나 요청서를 준비하지 않아요. 지금까지의 기록은 남아요. 되돌릴 수 없지만 새로 맡길 수 있어요."}</p></div>
    </Sheet></div>
  </>, cta);
}

function GoalReport({ g }: { g: Goal & { report?: Record<"completed" | "skipped" | "calls" | "success" | "failures" | "replans", number> } }) {
  const r = g.report;
  return r ? <p className="sub">끝냄 {r.completed} · 건너뜀 {r.skipped} · 실패 {r.failures} · 도구 {r.calls}번 중 {r.success}번 성공 · 계획 바꿈 {r.replans}번</p> : null;
}
