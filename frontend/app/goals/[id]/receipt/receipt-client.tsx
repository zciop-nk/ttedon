"use client";
/**
 * /goals/[id]/receipt — 성과 영수증 (UI04-10, v4.1 · 문서형 에디토리얼).
 * GET /api/goals/{id} 의 실제 기록(단계·도구·요청서·기록)만 종이에 적는다.
 * 금액은 성격이 달라 합산하지 않고, 없는 금액을 지어내지 않는다(합산 금지 원칙).
 */
import Link from "next/link";
import { useEffect, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed } from "@/components/td/state";
import { State } from "@/components/td/flow";
import { DocNote, DocRow } from "@/components/td/v41-doc";
import { Paper, Seal } from "@/components/td/v41";
import { wave, type Goal } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import { goalReceiptNumbers } from "@/lib/v41-screens";

type Load = { kind: "loading" } | { kind: "ready"; goal: Goal } | { kind: "error"; message: string };

const STATUS_TEXT: Record<string, string> = {
  completed: "완료", cancelled: "그만둠", paused: "잠시 멈춤", on_hold: "보류", running: "챙기는 중",
  waiting_external: "답변 대기", pending: "계획 준비", waiting_approval: "내 확인 필요",
};

export function GoalReceiptClient({ id }: { id: string }) {
  const [state, setState] = useState<Load>({ kind: "loading" });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    wave.goal(id, abort.signal)
      .then((goal) => { if (!abort.signal.aborted) setState({ kind: "ready", goal }); })
      .catch((e) => { if (!abort.signal.aborted) setState({ kind: "error", message: e instanceof Error ? e.message.slice(0, 80) : "불러오지 못했어요" }); });
    return () => abort.abort();
  }, [id, tick]);

  const shell = (body: React.ReactNode) => <ProductShell current="/goals" back={`/goals/${encodeURIComponent(id)}`} title="성과 영수증">{body}</ProductShell>;

  if (state.kind === "loading") return shell(<p className="sub" role="status">성과 영수증을 불러오고 있어요.</p>);
  if (state.kind === "error") return shell(<Failed message="맡긴 일을 불러오지 못했어요. 잠시 후 다시 시도해 주세요." onRetry={() => { setState({ kind: "loading" }); setTick((n) => n + 1); }} />);
  if (!state.goal) return shell(<State face="E14" title="이 맡긴 일을 찾지 못했어요" action={<Link className="btn pri" href="/goals">맡긴 일로 가기</Link>}>지웠거나 다른 계정의 기록일 수 있어요.</State>);

  const g = state.goal;
  const n = goalReceiptNumbers(g as Parameters<typeof goalReceiptNumbers>[0]);
  const asOf = g.completed_at ?? g.updated_at ?? g.created_at ?? null;
  const statusText = STATUS_TEXT[g.status] ?? g.status;
  const docNo = `GOAL-${g.goal_id}-${asOf ? asOf.slice(0, 10).replace(/-/g, "") : "00000000"}`;

  return shell(<>
    <Paper aria-label="성과 영수증">
      <span className="v41-doc-kicker">떼돈 성과 영수증</span>
      <h1 className="v41-doc-title">{g.title}</h1>
      <p className="v41-doc-no">문서 번호 <span className="num">{docNo}</span>{asOf ? ` · 기준일 ${formatDate(asOf)}` : ""}</p>
      <div className="v41-doc-ledger">
        <DocRow k="상태" v={statusText} />
        <DocRow k="끝낸 단계" v={`${n.stepsDone} / ${n.stepsTotal}단계`} small={n.stepsTotal === 0 ? "아직 기록된 단계가 없어요" : undefined} />
        <DocRow k="확인 도구" v={n.toolsUsed === 0 ? "기록 없음" : `${n.toolsUsed}번 시도 · ${n.toolsOk}번 확인`} small={n.toolsFailed > 0 ? `확인하지 못한 기록 ${n.toolsFailed}건` : undefined} />
        <DocRow k="요청서" v={`${n.draftsPrepared}건 준비 · ${n.draftsApproved}건 승인`} />
        <DocRow k="지나온 기록" v={`${n.historyCount}건`} small={n.replans > 0 ? `계획을 ${n.replans}번 바꿨어요` : undefined} />
        <DocRow k="만든 날" v={g.created_at ? formatDate(g.created_at) : "미기재"} />
      </div>
      <div className="v41-doc-foot">
        <p className="v41-doc-fine">확인된 금액은 성격이 달라 하나로 더하지 않아요. ‘내 돈’ 요약에서 이용권·차용·환불을 분야별로 따로 봐 주세요.</p>
        <span className="v41-doc-stamp">
          <Seal small={asOf ? formatDate(asOf).replace(/\s/g, "") : undefined}>{n.finished ? "완료 확인" : "진행 기록"}</Seal>
        </span>
      </div>
    </Paper>
    <DocNote face={n.finished ? "E23" : "E16"}>
      {n.finished ? "끝까지 챙긴 기록만 적었어요. 승인한 요청서와 기록은 맡긴 일 화면에 그대로 남아요." : "아직 진행 중이에요. 완료되면 완료 도장이 찍히고 숫자가 마무리돼요."}
    </DocNote>

    <div className="btn-row mt-20">
      <Link className="btn sec" href={`/goals/${encodeURIComponent(g.goal_id)}`}>맡긴 일 보기</Link>
      <Link className="btn sec" href="/twin">내 돈 요약 보기</Link>
    </div>
    <button type="button" className="btn text mt-8" onClick={() => window.print()}>인쇄·PDF로 저장</button>
    <p className="cap mt-8">이 영수증은 저장된 기록만으로 만들었어요. 모의 발송함에 저장한 요청서는 실제로 보낸 것이 아니에요.</p>
  </>);
}
