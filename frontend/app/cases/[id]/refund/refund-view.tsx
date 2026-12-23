"use client";
// H9 환불 받았는지 확인 + A12 다음 행동 + A13 카드 할부 항변 안내 (v1.5 · S17).
// GET·PUT /api/cases/{id}/refund-plan, POST /api/cases/{id}/refund-check (받았어요/일부/못 받았어요/나중에),
// POST /api/cases/{id}/re-request (다시 요청서 초안만 만들어요 — 보내는 건 사건 화면에서 직접 모의 발송).
import Link from "next/link";
import { useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed, Loading, useAction, useServer } from "@/components/td/state";
import { Fold, State } from "@/components/td/flow";
import { TdIcon } from "@/components/td/icon";
import { MoneyProgress } from "@/components/td/progress";
import { Chip, Face, Kv, man } from "@/components/td/ui";
import { Button, Sheet } from "@/components/ui";
import { AmountField, DateField } from "@/components/ui/fields";
import { api, ApiError, errorMessage, getCase, v15, wave, type RefundCheck, type RefundReply } from "@/lib/api";
import { NOT_ADDITIVE_NOTE, REPLY_LABEL, latestSuccessor, newRequestId, partialProblem, refundViewFor } from "@/lib/refund";
import { formatDate } from "@/lib/copy";
import { EVIDENCE_LABEL, refundProgress } from "@/lib/money-progress";
import { placeOf } from "@/lib/today";
import type { Case, Pass } from "@/lib/types";

type Data = { c: Case | null; plan: RefundCheck | null; pass?: Pass; successor: string | null };

export function RefundScreen({ id }: { id: string }) {
  const { data, setData, error, reload } = useServer<Data>(async (signal) => {
    const [c, plan, passes, cases] = await Promise.all([
      getCase(id, signal),
      // 사건이 없으면 getCase가 404로 알려 줘요. 여기 404는 "예정일을 아직 안 적음"이에요.
      wave.refundPlan(id, signal).catch((e) => { if (e instanceof ApiError && e.status === 404) return null; throw e; }),
      api.passes(signal).catch(() => [] as Pass[]),
      // 정정 공지로 대체됐는지 보려고 사건 목록도 읽어요. 못 읽으면 대체 여부만 모르는 채로 보여요.
      v15.cases(signal).catch(() => [] as Case[]),
    ]);
    return { c, plan, pass: passes.find((p) => p.pass_id === c?.pass_id), successor: latestSuccessor(id, cases) };
  });
  const { busy, run } = useAction();
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");
  const [date, setDate] = useState("");
  const [amount, setAmount] = useState("");
  const [picked, setPicked] = useState<"partial" | "received" | null>(null);
  const [draftReady, setDraftReady] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [sheet, setSheet] = useState<"answer" | "date" | null>(null);

  async function refresh() {
    const plan = await wave.refundPlan(id).catch(() => data?.plan ?? null);
    setData((d) => d && { ...d, plan });
  }
  const act = (key: string, job: () => Promise<string>) => { setMsg(""); setFail(""); return run(key, async () => {
    try { setMsg(await job()); } catch (e) {
      setFail(errorMessage(e));
      if (e instanceof ApiError && e.status === 409) await refresh(); // 서버 상태가 바뀌었으면 최신으로
    }
  }); };
  // 한 번 기록하는 동안은 같은 요청 id(두 번 눌러도 한 번), 기록이 끝나면 새 id(같은 금액의 다음 입금도 따로 셈)
  const [requestId, setRequestId] = useState(newRequestId);
  const answer = (reply: RefundReply) => act(reply, async () => {
    const n = reply === "partial" ? Number(amount.replace(/[^\d]/g, "")) : undefined;
    await wave.answerRefund(id, reply, n, requestId);
    setRequestId(newRequestId());
    await refresh();
    setPicked(null); setAmount(""); setSheet(null);
    return reply === "received" ? "다 받은 걸로 기록했어요. 이 약속은 해결됐어요."
      : reply === "partial" ? "받은 돈은 기록했어요. 남은 돈은 계속 챙길게요."
      : reply === "not_received" ? "아직 못 받은 걸로 기록했어요. 아래에서 다음 행동을 골라 주세요."
      : "3일 뒤에 다시 여쭤볼게요.";
  });
  const replan = () => act("plan", async () => {
    const plan = await wave.saveRefundPlan(id, date);
    setData((d) => d && { ...d, plan }); setDate(""); setSheet(null);
    return `다음 확인일을 ${formatDate(plan.expected_refund_on)}로 적었어요. 그날이 지나면 여쭤볼게요.`;
  });
  const reRequest = () => act("re", async () => {
    try { await wave.reRequest(id); } catch (e) { if (!(e instanceof ApiError && e.data.error === "pending_draft")) throw e; }
    setDraftReady(true);
    return "날짜만 오늘로 바꾼 요청서를 준비했어요. 내용을 보고 직접 승인해 주세요.";
  });

  const shell = (body: React.ReactNode, cta?: React.ReactNode) => <ProductShell current="/cases" back={`/cases/${encodeURIComponent(id)}`} title="환불 확인" cta={cta}>{body}</ProductShell>;
  if (error) return shell(<Failed message={error} onRetry={reload} />);
  if (!data) return shell(<Loading>환불 확인을 불러오고 있어요.</Loading>);
  if (!data.c) return shell(<><Loading>사건을 아직 확인하고 있어요.</Loading><button type="button" className="btn ghost sm mt-12" onClick={reload}>다시 불러오기</button></>);
  const c = data.c, plan = data.plan, v = refundViewFor(plan, data.successor);
  const name = data.pass ? placeOf(data.pass) : "이 이용권";
  if (c.decision !== "ACTION" && !plan) return shell(<State face="E14" title="이 사건은 환불을 챙기지 않아요" action={<Link className="btn sec" href={`/cases/${encodeURIComponent(id)}`}>사건으로 돌아가기</Link>}>요청서를 준비한 사건에서만 환불 예정일을 적을 수 있어요.</State>);
  // #68 계약: 일부 수령 뒤에는 남은 금액(remaining_amount)까지만 '이번에 받은 금액'으로 적을 수 있어요.
  const partialLimit = plan?.remaining_amount ?? plan?.expected_refund_amount ?? null;
  const problem = picked === "partial" ? partialProblem(amount, partialLimit) : null;
  const steps = v.stage === "not_received" || v.stage === "partial" ? plan?.next_steps_detail ?? [] : [];
  const today = new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" });
  const p = refundProgress(plan);
  const paid = (plan?.history ?? []).filter((h) => h.received_amount != null).reverse();
  const openSheet = (k: "answer" | "date") => { setFail(""); setMsg(""); setPicked(null); setSheet(k); };
  const chip = { asking: ["예정일 지남", "coral"], partial: ["일부 받음", "forest"], not_received: ["아직 못 받음", "coral"], later: ["다시 확인 예정", ""], scheduled: ["기다리는 중", ""], none: ["예정일 없음", "amber"], superseded: ["정정으로 대체됨", ""], received: ["다 받음", "forest"] }[v.stage] as [string, "coral" | "forest" | "amber" | ""];
  const status = <>{msg && <p className="guard mt-16" role="status">{msg}</p>}{fail && !sheet && <div className="td-err mt-12" role="alert">{fail}</div>}</>;
  const record = paid.length > 0 && <><h2 className="lbl-s">받은 기록</h2>
    {paid.map((h, i) => <div className="kv" key={i}><span className="k">{formatDate(new Date(h.at).toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" }))}</span><span className="v num">+{h.received_amount!.toLocaleString("ko-KR")}원{h.received_total != null && <small>누적 {h.received_total.toLocaleString("ko-KR")}원</small>}</span></div>)}</>;

  // 끝. 기쁜 표정은 금액을 확인한 뒤에만 나와요.
  if (v.stage === "received") return shell(<>
    <div style={{ width: 168, margin: "16px auto 0" }}><Face k="E22" /></div>
    <div className="center"><h2 className="h-xl mt-16">제 돈이 제자리에.</h2>
      <p className="p dim">{name} 환불{plan?.received_amount != null ? ` ${plan.received_amount.toLocaleString("ko-KR")}원을` : "을"} 모두 받았어요.</p></div>
    <div className="mt-20"><MoneyProgress p={p} label="받은 환불금" compact /></div>
    {status}
    <div className="mt-20"><Kv k="떼돈이 맡은 일" v="끝났어요" small="같은 소식은 더 알리지 않아요" /></div>
    {record}
  </>, <Link className="btn sec" href="/records">처리 기록 보기</Link>);

  const locked = v.stage === "superseded";
  const cta = locked ? <Link className="btn pri" href={`/cases/${encodeURIComponent(data.successor ?? id)}${data.successor ? "/refund" : ""}`}>최신 사건에서 확인하기</Link>
    : !plan ? <button type="button" className="btn pri" onClick={() => openSheet("date")}>환불 예정일 적기</button>
    : v.canAnswer ? <><button type="button" className="btn pri" onClick={() => openSheet("answer")}>{v.stage === "asking" ? "받았는지 알려 주기" : "입금 기록하기"}</button>
        <button type="button" className="btn text" onClick={() => openSheet("date")}>다음 확인일 바꾸기</button></>
    : <button type="button" className="btn sec" onClick={() => openSheet("date")}>다음 확인일 바꾸기</button>;

  return shell(<>
    <div className="who mt-8">{name}</div>
    <Chip tone={chip[1]}>{chip[0]}</Chip>
    <div className="mt-12"><MoneyProgress p={p} label="남은 환불 예정액" /></div>
    {v.stage === "partial" && <div style={{ width: 64, marginTop: 16 }}><Face k="E07" /></div>}
    <h2 className="h-lg mt-20">{v.stage === "asking" ? "환불 받으셨나요?" : v.title}</h2>
    <p className="sub">{v.sub}</p>
    {status}

    {plan && <div className="mt-16">
      <Kv k={plan.status === "later" ? "다시 여쭤볼 날" : "다음 확인"} v={formatDate(p.next_check_at ?? plan.expected_refund_on)} small={plan.history.length > 0 && plan.history[0].expected_refund_on && plan.history[0].expected_refund_on !== plan.expected_refund_on ? `처음 약속 ${formatDate(plan.history[0].expected_refund_on)}` : (p.next_check_at ?? plan.expected_refund_on ?? "9999") < new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" }) ? "약속한 날이 지났어요" : undefined} />
      {/* 금액은 서버 값 그대로. 화면에서 더하거나 빼지 않아요. */}
      <Kv k="금액 성격" v="남은 횟수만큼의 금액" small="실제로 돌려받는 금액은 다를 수 있어요" />
      <Kv k="증빙" v={EVIDENCE_LABEL[p.evidence_status]} />
    </div>}
    {record}
    <p className="help mt-12">계좌는 보지 않아요. 직접 알려 주신 금액만 기록해요.</p>

    {steps.length > 0 && <div className="folds"><Fold title="아직 못 받았다면" sub="다음에 할 수 있는 일" open={v.stage === "not_received"}>
      {steps.map((s) => <div key={s.step} className="ev">
        <b>{s.step}. {s.title}</b><p className="sub">{s.detail}</p>
        {s.kind === "re_request" ? (draftReady
          ? <Link className="link" href={`/cases/${encodeURIComponent(id)}`}>사건에서 요청서 확인<TdIcon name="right" /></Link>
          : <button type="button" className="link" disabled={!!busy || !s.available} onClick={reRequest}>{busy === "re" ? "준비하는 중…" : s.action}<TdIcon name="right" /></button>)
          : <button type="button" className="link" aria-expanded={open === s.kind} onClick={() => setOpen(open === s.kind ? null : s.kind)}>{s.action}<TdIcon name="down" /></button>}
        {open === s.kind && s.kind === "card_installment" && <div className="guard"><div>
          카드 할부로 결제했고 가게가 약속을 지키지 않으면, 카드사에 남은 할부금 청구를 멈춰 달라고 요청할 수 있어요.
          {plan?.installment_dispute && <> 남은 할부 {plan.installment_dispute.remaining_count}회 · {man(plan.installment_dispute.remaining_amount)}{plan.installment_dispute.next_billing_on ? ` · 다음 청구 ${formatDate(plan.installment_dispute.next_billing_on)}` : ""}.</>}
          {" "}{NOT_ADDITIVE_NOTE} 카드사에는 직접 연락해 주세요. 저는 대신 연락하지 않아요.</div></div>}
        {open === s.kind && s.kind === "consumer_agency" && <div className="guard"><div>
          1372 소비자상담센터에서 상담을 받을 수 있어요. 계약서·결제 내역·가게와 주고받은 기록을 준비하면 좋아요. 상담 신청은 직접 해 주세요.</div></div>}
      </div>)}</Fold></div>}

    {plan?.installment_dispute && !steps.length && <div className="folds"><Fold title="카드 할부가 남아 있어요" sub={`${plan.installment_dispute.remaining_count}회 · ${man(plan.installment_dispute.remaining_amount)}`}><p className="sub">{NOT_ADDITIVE_NOTE}</p></Fold></div>}
    {!!plan?.history.length && <div className="folds"><Fold title="지난 답" sub={`${plan.history.length}번`}>
      <ul className="tl">{[...plan.history].reverse().map((h, i) => <li key={i}><span className={`dot ${h.response === "received" ? "done" : "hold"}`} /><div>
        <b>{REPLY_LABEL[h.response]}{h.received_amount != null ? ` · ${man(h.received_amount)}` : ""}{h.response !== "received" && h.remaining_amount != null ? ` · 남은 ${man(h.remaining_amount)}` : ""}</b>
        <span>{new Date(h.at).toLocaleString("ko-KR", { timeZone: "Asia/Seoul", dateStyle: "medium", timeStyle: "short" })}{h.expected_refund_on ? ` · 예정일 ${formatDate(h.expected_refund_on)}` : ""}</span></div></li>)}</ul></Fold></div>}

    <div className="sj">
      <Sheet open={sheet === "date"} title={plan ? "다음 확인일 바꾸기" : "환불 예정일 적기"} onClose={() => { if (!busy) setSheet(null); }}
        footer={<><Button variant="outline" disabled={!!busy} onClick={() => setSheet(null)}>닫기</Button><Button disabled={!!busy || !date} onClick={replan}>{busy === "plan" ? "저장 중…" : "이 날짜로 저장"}</Button></>}>
        <div className="td"><DateField id="due" label="가게가 약속한 환불 날짜" value={date} disabled={!!busy} onChange={setDate}
          help={date && date < today ? "지난 날짜예요. 저장하면 다음 점검 때 바로 여쭤봐요." : "그날이 지나면 받았는지 여쭤볼게요. 이미 받은 금액 기록은 그대로 남아요."} />
          {fail && <div className="td-err mt-12" role="alert">{fail}</div>}</div>
      </Sheet>
      <Sheet open={sheet === "answer"} title="받은 돈이 있나요?" onClose={() => { if (!busy) setSheet(null); }}
        footer={picked === "partial" ? <><Button variant="outline" disabled={!!busy} onClick={() => setPicked(null)}>이전</Button><Button disabled={!!busy || !!problem} onClick={() => answer("partial")}>{busy === "partial" ? "저장 중…" : "이 금액으로 기록"}</Button></>
          : picked === "received" ? <><Button variant="outline" disabled={!!busy} onClick={() => setPicked(null)}>이전</Button><Button disabled={!!busy} onClick={() => answer("received")}>{busy === "received" ? "저장 중…" : "네, 다 받았다고 기록"}</Button></> : undefined}>
        <div className="td">
          {picked === "partial" ? <>
            <AmountField id="amt" label="이번에 받은 금액" value={amount} disabled={!!busy} onChange={setAmount} error={amount && problem ? problem : undefined}
              help={`남은 금액 ${partialLimit != null ? `${partialLimit.toLocaleString("ko-KR")}원` : "확인 필요"}${paid.length ? " · 지난번에 받은 돈은 빼고 적어 주세요" : ""}`} /></>
            : picked === "received" ? <p className="p">{name} 환불을 끝난 일로 기록하고, 같은 소식은 더 알리지 않아요. 이 기록은 되돌릴 수 없어요.</p>
            : (["received", "partial", "not_received", "later"] as const).filter((r) => r === "partial" || r !== plan?.status).map((r) =>
              <button key={r} type="button" className="rowlink" disabled={!!busy} onClick={() => r === "received" || r === "partial" ? setPicked(r) : answer(r)}>
                <span className="t"><b>{busy === r ? "기록하는 중…" : REPLY_LABEL[r]}</b>
                  <span>{r === "received" ? "이 일을 끝난 일로 기록해요" : r === "partial" ? "받은 금액을 적고 남은 돈은 계속 챙겨요" : r === "not_received" ? "다음에 할 수 있는 일을 알려 드려요" : "확인 안 된 건 못 받은 것과 달라요"}</span></span><TdIcon name="right" /></button>)}
          {fail && <div className="td-err mt-12" role="alert">{fail}</div>}
        </div>
      </Sheet>
    </div>
  </>, cta);
}

