"use client";
// 차용: 상대가 보낸 말 붙여 넣기(POST /api/loans/{id}/messages) · 목표(기한 중요/일정 유연) · 말 꺼낼 문구 승인/거절.
// 대화에서는 상환일 변경 요청과 날짜만 뽑아요. 금액·이자는 약속 조건으로 쓰지 않아요. 승인은 모의 보낸 편지함에만 저장해요.
import { useEffect, useState } from "react";
import { CopyButton } from "@/components/submit-guide";
import { RelationHint } from "@/components/relation-hint";
import { Fold } from "@/components/td/flow";
import { Dec, Guard } from "@/components/td/ui";
import { Sheet } from "@/components/ui";
import { DECISION_LABEL } from "@/lib/copy";
import { PREVIEW_HELP, PREVIEW_NOTICE, PREVIEW_STICKERS, PREVIEW_TITLE } from "@/lib/preview-copy";
import { errorMessage, p0b, v15, type LoanArtifact, type LoanView } from "@/lib/api";

const REC: Record<string, string> = { retain_due_on: "기존 상환일 유지로 답하기", review_amendment: "날짜 변경 합의 검토" };
const GOAL = { deadline_matters: "기한이 중요해요", flexible: "일정은 유연해요" } as const;

export function LoanTalk({ v, onChange }: { v: LoanView; onChange: () => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const [arts, setArts] = useState<LoanArtifact[]>([]);
  const [preview, setPreview] = useState<LoanArtifact | null>(null);
  const lastMessage = (v.cases ?? []).find((c) => c.meta.kind === "message" && !c.meta.invalidated);
  const artifactIds = (v.cases ?? []).flatMap((c) => c.case.artifact_ids ?? []).join(",");
  useEffect(() => {
    const ac = new AbortController();
    Promise.all(artifactIds.split(",").filter(Boolean).map((id) => v15.loanArtifact(id, ac.signal).catch(() => null)))
      .then((list) => { if (!ac.signal.aborted) setArts(list.filter((a): a is LoanArtifact => !!a && ["pending_approval", "mock_sent"].includes(a.status))); });
    return () => ac.abort();
  }, [artifactIds]);
  async function go(fn: () => Promise<unknown>, ok: (r: unknown) => string) {
    if (busy) return;
    setBusy(true); setErr(""); setNote("");
    try { const r = await fn(); setNote(ok(r)); setText(""); onChange(); } catch (e) { setErr(errorMessage(e)); } finally { setBusy(false); }
  }
  // 관계만 저장하고, 붙여 넣은 글은 그대로 둬요.
  async function pickRelation(value: string) {
    if (busy) return;
    setBusy(true); setErr("");
    try { await p0b.setLoanRelation(v.loan.loan_id, value); setNote("관계를 저장했어요."); onChange(); } catch (e) { setErr(errorMessage(e)); } finally { setBusy(false); }
  }
  const goal = v.preference.goal ?? null, wait = arts.filter((a) => a.status === "pending_approval");
  return <>
    <Fold title="상대가 보낸 말" sub={wait.length ? `준비한 답장 ${wait.length}건을 봐 주세요` : "날짜를 바꾸자는 말이 왔나요?"} open={wait.length > 0 || !!note || !!err}>
    <h3 className="lbl-s" style={{ marginTop: 0 }}>나는 이 약속이</h3>
    <div className="seg" role="group" aria-label="차용 목표">
      {(Object.keys(GOAL) as (keyof typeof GOAL)[]).map((k) => <button key={k} type="button" disabled={busy} aria-pressed={goal === k}
        onClick={() => go(() => v15.loanGoal(v.loan.loan_id, v.preference.reminder, goal === k ? null : k, v.preference.version, v.preference.tone), () => goal === k ? "목표를 지웠어요." : `목표를 '${GOAL[k]}'로 저장했어요.`)}>{GOAL[k]}</button>)}
    </div>
    <p className="help">고른 목표만 판단에 써요. 고르지 않으면 추천을 만들지 않아요.</p>
    <div className="field mt-16"><label htmlFor="loan-msg">받은 말 붙여 넣기</label>
      <textarea id="loan-msg" className="inp" rows={3} maxLength={500} value={text} disabled={busy} placeholder="예: 2월 25일로 갚는 날짜를 바꿀 수 있을까?" onChange={(e) => setText(e.target.value)} />
      <p className="help">상환일을 바꾸자는 요청과 날짜만 읽어요. 금액·이자 말은 약속 조건을 바꾸지 않아요.</p></div>
    {!v.relation_label && <RelationHint text={text} disabled={busy} onPick={pickRelation} />}
    <div className="btn-row mt-12">
      <button type="button" className="btn sec sm" disabled={busy || !text.trim()} onClick={() => go(() => v15.loanMessage(v.loan.loan_id, text.trim()), (r) => {
        const c = r as { case: { decision: string; summary: string } };
        return `${DECISION_LABEL[c.case.decision as keyof typeof DECISION_LABEL] ?? ""} · ${c.case.summary}`;
      })}>{busy ? "읽는 중…" : "살펴보기"}</button>
      {lastMessage?.meta.event_id && <button type="button" className="btn sec sm" disabled={busy || !text.trim()}
        onClick={() => go(() => v15.loanMessage(v.loan.loan_id, text.trim(), lastMessage.meta.event_id), () => "앞의 말을 정정해서 같은 카드를 고쳤어요.")}>앞의 말 정정</button>}
    </div>
    {lastMessage && <p className="sub mt-8">최근에 살펴본 결과 <Dec d={lastMessage.case.decision} /> {lastMessage.case.summary}{lastMessage.meta.recommendation ? ` · 추천: ${REC[lastMessage.meta.recommendation] ?? lastMessage.meta.recommendation}` : ""}</p>}
    {note && <Guard icon="check">{note}</Guard>}
    {err && <div className="td-err mt-12" role="alert">{err}</div>}
    <h3 className="lbl-s">준비한 문구</h3>
    {arts.length ? arts.map((a) => <div key={a.artifact_id} className="card tight mt-8">
      <b>{a.title}</b><p className="sub mt-8" style={{ whiteSpace: "pre-wrap" }}>{a.body}</p>
      {a.status === "mock_sent" ? <div className="btn-row mt-12"><CopyButton text={a.body} label="문구 복사하기" />
        <button type="button" className="btn sec sm" onClick={() => setPreview(a)}>{PREVIEW_TITLE}</button></div> : <div className="btn-row mt-12">
        <button type="button" className="btn sec sm" disabled={busy} onClick={() => go(() => v15.loanArtifactAct(a.artifact_id, "decline"), () => "이 문구는 쓰지 않을게요.")}>안 쓸래요</button>
        <button type="button" className="btn pri sm" disabled={busy} onClick={() => go(() => v15.loanArtifactAct(a.artifact_id, "approve"), () => "승인했어요. 실제로 보내지 않고 모의 보낸 편지함에만 저장했어요.")}>승인</button>
        <button type="button" className="btn sec sm" onClick={() => setPreview(a)}>{PREVIEW_TITLE}</button>
      </div>}</div>)
      : <p className="sub">아직 없어요. 약속한 날이 다가오거나 상대의 말을 넣으면 여기에 준비해 둘게요.</p>}
    </Fold>
    <Sheet open={!!preview} title={PREVIEW_TITLE} onClose={() => setPreview(null)}
      footer={<button type="button" className="btn sec sj-btn--block" onClick={() => setPreview(null)}>닫기</button>}>
      {preview && <div className="td">
        <p className="sub">{PREVIEW_NOTICE}</p>
        <div className="card tight mt-12">
          <b>{preview.title}</b>
          <p className="sub mt-8" style={{ whiteSpace: "pre-wrap" }}>{preview.body}</p>
        </div>
        <h3 className="lbl-s">스티커로 답하기</h3>
        <div className="btn-row" role="group" aria-label="상대가 고를 수 있는 스티커 (미리보기)">
          {PREVIEW_STICKERS.map((s) => <button key={s} type="button" className="btn sec sm" disabled>{s}</button>)}
        </div>
        <p className="help">{PREVIEW_HELP}</p>
      </div>}
    </Sheet>
  </>;
}
