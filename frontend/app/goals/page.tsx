"use client";
// 맡긴 일. 진행 중인 일과 끝난 일을 서버 상태 그대로 보여요 (GET /api/goals · /api/loan-goals).
// v4.1: 상태 범례(챙기는 중·내 확인 필요·답변 대기·완료·보류) → 상태별 묶음 → 다음 행동 버튼 56px.
import Link from "next/link";
import { ProductShell } from "@/components/product-shell";
import { Failed, Loading, useServer } from "@/components/td/state";
import { State } from "@/components/td/flow";
import { Chip, SCENE } from "@/components/td/ui";
import { Sticker } from "@/components/td/v41";
import { TdIcon } from "@/components/td/icon";
import { api, request, wave, type Goal } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import { goalStatus } from "@/lib/goal";
import { passTag, placeOf } from "@/lib/today";
import type { Pass } from "@/lib/types";

type LoanGoal = { goal_id: string; loan_id: string; title: string; status: string; next_check_on: string | null };
type Data = { goals: Goal[]; loans: LoanGoal[]; passes: Pass[] };
const over = (s: string) => s === "completed" || s === "cancelled";

type Row = { key: string; href: string; title: string; status: string; mine: boolean; st: ReturnType<typeof goalStatus>; done: number; total: number; who: string; next: string | null };
type GroupKey = "running" | "mine" | "wait" | "done" | "hold";
const GROUPS: { key: GroupKey; label: string }[] = [
  { key: "running", label: "챙기는 중" }, { key: "mine", label: "내 확인 필요" }, { key: "wait", label: "답변 대기" }, { key: "done", label: "완료" }, { key: "hold", label: "보류" },
];
const groupOf = (r: Row): GroupKey => r.mine ? "mine" : over(r.status) ? "done"
  : r.status === "waiting_external" ? "wait" : r.status === "on_hold" || r.status === "paused" ? "hold" : "running";

export default function Goals() {
  const { data, error, reload } = useServer<Data>(async (signal) => {
    const [goals, loans, passes] = await Promise.all([wave.goals(signal), request<LoanGoal[]>("/api/loan-goals", { signal }), api.passes(signal).catch(() => [] as Pass[])]);
    return { goals, loans, passes };
  });
  const shell = (b: React.ReactNode) => <ProductShell current="/goals" title="맡긴 일">{b}</ProductShell>;
  if (error) return shell(<Failed message={error} onRetry={reload} />);
  if (!data) return shell(<Loading>맡긴 일을 불러오고 있어요.</Loading>);
  const rows: Row[] = [...data.goals.map((g) => {
    const p = data.passes.find((x) => x.pass_id === g.pass_id), st = goalStatus(g.status);
    return { key: g.goal_id, href: `/goals/${encodeURIComponent(g.goal_id)}`, title: g.title, status: g.status, mine: g.needs_approval, st, done: g.progress.done, total: g.progress.total,
      who: p ? [placeOf(p), passTag(p, data.passes)].filter(Boolean).join(" · ") : "", next: g.next_check_on };
  }), ...data.loans.map((g) => ({ key: g.goal_id, href: `/loans/${encodeURIComponent(g.loan_id)}`, title: g.title, status: g.status, mine: false, st: goalStatus(g.status), done: 0, total: 0, who: "빌려준 돈", next: g.next_check_on }))];
  const on = rows.filter((r) => !over(r.status)), off = rows.filter((r) => over(r.status));
  if (!rows.length) return shell(<State face={SCENE.wait} title="지금은 두 손이 비어 있어요" action={<Link className="btn pri" href="/passes">맡길 약속 고르기</Link>}>
    약속을 골라 “끝까지 챙겨 줘”라고 맡기면, 요청서 준비부터 입금 확인까지 이어서 챙길게요.</State>);

  const mineCount = on.filter((r) => r.mine).length, waitCount = on.filter((r) => r.status === "waiting_external").length;
  const grouped = GROUPS.map((g) => ({ ...g, rows: rows.filter((r) => groupOf(r) === g.key) })).filter((g) => g.rows.length);
  const body = (r: Row) => <>
    <span className="top"><Chip tone={r.mine ? "coral" : r.st.tone}>{r.mine ? "내 확인 필요" : r.st.label}</Chip>{r.next && !over(r.status) && <span className="cap num">다음 확인 {formatDate(r.next)}</span>}</span>
    <b>{r.title}</b>{r.who && <span className="sub">{r.who}</span>}
    {r.total > 0 && <span className="steps" aria-label={`${r.total}단계 중 ${r.done}단계 끝남`}>{Array.from({ length: r.total }, (_, i) => <i key={i} className={i < r.done ? "on" : ""} />)}<em className="num">{r.done}/{r.total}</em></span>}
  </>;
  return shell(<>
    <div className="row between" style={{ alignItems: "flex-start", gap: 12 }}>
      <p className="p" style={{ margin: 0 }}>오늘 챙길 일 <b className="num">{on.length}건</b>{waitCount > 0 && <> · 답변 대기 <b className="num">{waitCount}건</b></>}</p>
      <Link className="btn sec sm" style={{ width: "auto", flex: "none" }} href="/passes"><TdIcon name="plus" />맡기기</Link>
    </div>
    {mineCount > 0 && <div style={{ marginTop: 14 }}><Sticker tone="sun">내가 할 건 하나</Sticker></div>}
    <div className="v41-guide" aria-label="맡긴 일 상태">
      {GROUPS.map((g) => <span key={g.key} className={g.key === "mine" ? "coral" : g.key === "wait" || g.key === "hold" ? "amber" : g.key === "running" ? "mint" : ""}>{g.label}{rows.filter((r) => groupOf(r) === g.key).length > 0 && <b className="num" style={{ marginLeft: 4 }}>{rows.filter((r) => groupOf(r) === g.key).length}</b>}</span>)}
    </div>
    {grouped.map((g) => <section key={g.key} className="v41-task-group" aria-label={g.label}>
      <h2 className={`v41-task-label ${g.key === "mine" ? "mine" : g.key === "wait" || g.key === "hold" ? "hold" : ""}`}>{g.label} <span className="cnt num">{g.rows.length}</span></h2>
      {g.rows.map((r, i) => g.key === "mine"
        ? <div className="task mine" key={r.key}>
          <span className="top"><span className="cap num">{String(i + 1).padStart(2, "0")}</span><Chip tone="coral">승인만 남았어요</Chip></span>
          <b>{r.title}</b>{r.who && <span className="sub">{r.who}</span>}
          <Link className="btn pri sm mt-12" style={{ width: "auto" }} href={r.href}>요청서 확인하기</Link>
        </div>
        : <Link className="task" href={r.href} key={r.key}>{body(r)}</Link>)}
    </section>)}
    {on.length === 0 && off.length > 0 && <p className="p mt-16">맡긴 일을 모두 끝냈어요. 새로 맡길 약속이 있으면 아래에서 골라 주세요.</p>}
    <div className="mt-24"><Link className="rowlink" href="/passes"><span className="t"><b>다른 약속도 맡기기</b><span>약속을 고르면 맡길 수 있어요</span></span><TdIcon name="right" /></Link></div>
  </>);
}
