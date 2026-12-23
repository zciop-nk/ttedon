"use client";
// A3l 빌려준 돈 상세 + A5 받은 돈 기록 + S13 양측 확인. /api/loans/{id} 조회, 상환 기록은 POST /repayments(취소는 /revoke),
// 양측 확인은 POST /confirmations, 알림·말투는 PUT /preference. 잔액과 약속일을 먼저, 세부 설정은 접어 둬요 (UX 지시서 7쪽).
// 상대가 링크로 보낸 답은 components/loan-share.tsx.
// 상대가 보낸 말·목표·말 꺼낼 문구 승인은 components/loan-talk.tsx.
import { AmountField, DateField } from "@/components/ui/fields";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { LoanGoal } from "@/components/loan-goal";
import { LoanInstallment } from "@/components/loan-installment";
import { LoanInterestTotal } from "@/components/loan-interest-total";
import { LoanRelation } from "@/components/loan-relation";
import { LoanShare } from "@/components/loan-share";
import { LoanTalk } from "@/components/loan-talk";
import { LoanTerms } from "@/components/loan-terms";
import { ProductShell } from "@/components/product-shell";
import { Fold, State } from "@/components/td/flow";
import { MoneyProgress } from "@/components/td/progress";
import { dLabel, daysUntil, won } from "@/components/td/promise-card";
import { Chip, Dec, Face, Kv } from "@/components/td/ui";
import { Button, Sheet } from "@/components/ui";
import { API_BASE, errorMessage, v15, type LoanInstallmentRow, type LoanView } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import { loanShare, whoConfirmed, type OwnerShare } from "@/lib/loan-share";
import { loanProgress } from "@/lib/money-progress";
import { TONES } from "@/lib/settings";
import { josa } from "@/lib/today";

const REMIND = { d3: "3일 전", d0: "당일", off: "끔" } as const;
const INTEREST: Record<string, string> = { none_explicit: "무이자로 약속", unknown: "확인 필요" };
const kst = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" });
type FormState = { amount: string; on: string; evidence: string; principalPart: string; interestPart: string; installmentNo: number | null };
const emptyForm = (on: string): FormState => ({ amount: "", on, evidence: "", principalPart: "", interestPart: "", installmentNo: null });

export function LoanDetail({ id }: { id: string }) {
  const [v, setV] = useState<LoanView | null>(null);
  const [shares, setShares] = useState<OwnerShare[] | null>(null);
  const [sharesFailed, setSharesFailed] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [form, setForm] = useState<FormState>(() => emptyForm(""));
  const [sheet, setSheet] = useState<"input" | "review" | "revoke" | null>(null);
  const [target, setTarget] = useState<LoanView["loan"]["repayments"][number] | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [balanceNote, setBalanceNote] = useState("");
  const lock = useRef(false);
  useEffect(() => {
    const abort = new AbortController();
    v15.loan(id, abort.signal).then((x) => { if (!abort.signal.aborted) { setV(x); setForm((f) => f.on ? f : { ...f, on: kst() }); } }).catch((e) => { if (!abort.signal.aborted) setError(errorMessage(e)); });
    // 상대가 링크로 한 답. 못 불러와도 약속은 그대로 보여요.
    loanShare.list(id, abort.signal).then((x) => { if (!abort.signal.aborted) { setShares(x); setSharesFailed(false); } }).catch(() => { if (!abort.signal.aborted) setSharesFailed(true); });
    return () => abort.abort();
  }, [id, reload]);
  // 실패하면 적은 값은 그대로 두고 이유만 보여 줘요.
  async function run(fn: () => Promise<unknown>, ok: string, clear = false) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError(""); setMsg(""); setBalanceNote("");
    try { await fn(); setMsg(ok); setSheet(null); if (clear) setForm(emptyForm(kst())); setReload((n) => n + 1); }
    catch (e) { setError(errorMessage(e)); }
    finally { lock.current = false; setBusy(false); }
  }
  // 상환·취소로 잔액을 실제로 계산하면 서버가 SSE balance.done을 보내요 (UI-12).
  // 받은 뒤 화면에 계산 결과를 함께 알려 줘요. 스트림을 열지 못해도 기록은 이미 저장됐어요.
  function watchBalance(caseId?: string) {
    if (!caseId || typeof EventSource === "undefined") return;
    try {
      const es = new EventSource(`${API_BASE}/api/loan-cases/${encodeURIComponent(caseId)}/stream`, { withCredentials: true });
      const stop = () => es.close();
      es.addEventListener("balance.done", (ev) => {
        stop();
        try {
          const data = JSON.parse((ev as MessageEvent).data) as { detail?: string };
          if (data.detail) setBalanceNote(data.detail);
        } catch { /* detail이 없어도 계산 완료는 받았어요 */ }
      });
      es.onerror = stop;
      window.setTimeout(stop, 8000);
    } catch { /* 스트림 실패는 무시하고 잔액은 다시 받아 와요 */ }
  }
  const L = v?.loan, lent = L?.role !== "borrower";
  const shell = (body: React.ReactNode, cta?: React.ReactNode) => <ProductShell current="/loans" back="/passes" title={L ? `${L.counterparty_ref}에게 ${lent ? "빌려준" : "빌린"} 돈` : "빌려준 돈"} cta={cta}>{body}</ProductShell>;
  if (!v || !L) return shell(error ? <State face="E14" title="약속을 불러오지 못했어요" alert action={<button type="button" className="btn pri" onClick={() => { setError(""); setReload((n) => n + 1); }}>다시 불러오기</button>}>{error}</State>
    : <p className="sub" role="status">약속을 불러오고 있어요.</p>);
  const d = daysUntil(L.due_on), p = loanProgress(v), done = p.state === "done", got = lent ? "받음" : "갚음";
  const agreed = L.interest.kind === "agreed";
  const today = kst();
  const pAmt = Number(form.principalPart.replace(/\D/g, "")) || 0;
  const iAmt = Number(form.interestPart.replace(/\D/g, "")) || 0;
  const amount = agreed || form.installmentNo != null ? pAmt + iAmt : Number(form.amount.replace(/\D/g, "")) || 0;
  const split = agreed || form.installmentNo != null;
  const principalReduction = split ? pAmt : L.interest.kind === "none_explicit" ? amount : 0;
  const problem = agreed
    ? !form.principalPart ? (form.interestPart ? "원금을 적어 주세요." : "") : form.interestPart === "" ? "이자를 적어 주세요. 없으면 0을 넣어 주세요." : amount <= 0 ? "금액을 적어 주세요." : v.balance != null && pAmt > v.balance ? `남은 원금 ${won(v.balance)}보다 많아요.` : ""
    : !form.amount ? "" : !amount ? "금액을 적어 주세요." : v.balance != null && amount > v.balance ? `남은 금액 ${won(v.balance)}보다 많아요.` : "";
  const interestOver = agreed && v.interest_remaining != null && iAmt > v.interest_remaining ? `남은 이자 ${won(v.interest_remaining)}보다 많아요. 이자 총액이 달라졌으면 먼저 고쳐 주세요.` : "";
  const live = L.repayments.filter((r) => r.status !== "reversed"), reversed = L.repayments.length - live.length;
  // 증빙 이름이 똑같은 기록이 둘이면 서버가 같은 입금인지 가릴 수 없어 완료를 막아요. 적을 때 미리 알려요.
  const sameEvidence = live.some((r) => r.evidence_ref === form.evidence.trim());
  const valid = amount > 0 && !problem && !interestOver && !!form.evidence.trim() && !sameEvidence && !!form.on && form.on <= today;
  const wait = p.state === "checking";
  // 내 확인과 상대가 링크로 한 확인을 나눠 봐요. 링크 답을 아직 모르면 누구 차례인지 정하지 않아요.
  const who = whoConfirmed(v.cases, shares ?? [], v.repayment_snapshot.version);
  const mine = wait && who.mine, theirs = wait && who.theirs, unknown = wait && !shares;
  const err = error && <div className="td-err mt-12" role="alert">{error}</div>;
  const revoke = (r: typeof live[number]) => { setError(""); setMsg(""); setTarget(r); setSheet("revoke"); };
  // 분할 계획의 회차를 고르면 금액·원금·이자·회차를 미리 채워 기록 시트를 연다
  const pickRow = (row: LoanInstallmentRow) => {
    setError(""); setMsg("");
    setForm((f) => ({ ...emptyForm(f.on || kst()), amount: String(row.total ?? row.principal), principalPart: String(row.principal), interestPart: row.interest == null ? "" : String(row.interest), installmentNo: row.installment_no }));
    setSheet("input");
  };
  const openInput = () => { setMsg(""); setError(""); setForm((f) => ({ ...emptyForm(f.on || kst()), on: f.on || kst() })); setSheet("input"); };

  const records = <>
    <h2 className="lbl-s">{lent ? "받은 기록" : "갚은 기록"}</h2>
    {live.length ? live.map((r) => <div className="kv" key={r.repayment_id}><span className="k">{formatDate(r.on)}<small style={{ display: "block", fontSize: 13 }}>{r.evidence_ref}</small></span>
      <span className="v num">+{r.amount.toLocaleString("ko-KR")}원<br /><button type="button" className="link" style={{ color: "var(--ink-3)" }} aria-label={`${formatDate(r.on)} ${won(r.amount)} 기록 취소`} onClick={() => revoke(r)}>기록 취소</button></span></div>)
      : <p className="sub">아직 기록이 없어요. 증빙이 있는 금액만 잔액에서 빼요.</p>}
    {reversed > 0 && <p className="cap mt-4">취소한 기록 {reversed}건은 계산에서 뺐어요.</p>}
  </>;
  const settings = !done && <div className="folds">
    <Fold title="알림과 말투" sub={v.preference.reminder ? `${REMIND[v.preference.reminder]}${v.preference.tone ? ` · ${TONES.find((t) => t.value === v.preference.tone)?.label}` : ""}` : "아직 정하지 않았어요"} id="tone">
      <h3 className="lbl-s" style={{ marginTop: 0 }}>언제 알려 드릴까요?</h3>
      <div className="seg" role="group" aria-label="상환 알림">
        {(["d3", "d0", "off"] as const).map((r) => <button key={r} type="button" disabled={busy} aria-pressed={v.preference.reminder === r}
          onClick={() => run(() => v15.preference(L.loan_id, r, v.preference.tone, v.preference.version), r === "off" ? "이 약속의 알림을 껐어요." : `상환 ${REMIND[r]}에 알려 드릴게요.`)}>{REMIND[r]}</button>)}
      </div>
      {v.preference.reminder && <><h3 className="lbl-s">어떤 말투로 쓸까요?</h3><div className="seg" role="group" aria-label="이 약속 말투">
        {TONES.map((t) => <button key={t.value} type="button" disabled={busy} aria-pressed={v.preference.tone === t.value}
          onClick={() => run(() => v15.preference(L.loan_id, v.preference.reminder!, t.value, v.preference.version), `말투를 ‘${t.label}’로 바꿨어요.`)}>{t.label}</button>)}
      </div></>}
      <LoanRelation loanId={L.loan_id} onSaved={() => setReload((n) => n + 1)} />
    </Fold>
    <LoanShare v={v} shares={shares} failed={sharesFailed} onChange={() => setReload((n) => n + 1)} />
    <LoanTalk v={v} onChange={() => setReload((n) => n + 1)} />
    <LoanGoal loanId={L.loan_id} onChange={() => setReload((n) => n + 1)} />
    <LoanTerms loan={L} onChange={() => setReload((n) => n + 1)} />
  </div>;
  const history = !!v.cases?.length && <div className={done ? "folds" : ""}><Fold title="지난 확인 기록" sub={`${v.cases.length}건`}>
    <ul className="tl">{v.cases.map((c) => <li key={c.case.case_id}><span className={`dot ${c.case.decision === "HOLD" ? "hold" : "done"}`} /><div>
      <b>{c.case.summary}</b><span>{new Date(c.case.created_at).toLocaleString("ko-KR", { timeZone: "Asia/Seoul", dateStyle: "medium", timeStyle: "short" })} · <Dec d={c.case.decision} />{c.meta.invalidated ? " · 이후 무효" : ""}</span></div></li>)}</ul></Fold></div>;
  const sheets = <div className="sj">
    <Sheet open={sheet === "input" || sheet === "review"} title={sheet === "review" ? "이대로 저장할까요?" : lent ? "받은 돈 기록하기" : "갚은 돈 기록하기"} onClose={() => { if (!busy) setSheet(null); }}
      footer={sheet === "review" ? <><Button variant="outline" disabled={busy} onClick={() => setSheet("input")}>고치기</Button><Button disabled={busy} onClick={() => run(async () => { const saved = await v15.repay(L.loan_id, { amount, on: form.on, evidence_ref: form.evidence.trim(), ...(split ? { principal_applied: pAmt, interest_applied: iAmt } : {}), ...(form.installmentNo != null ? { installment_no: form.installmentNo } : {}) }); watchBalance(saved.case?.case?.case_id); return saved; }, `${won(amount)}을 기록했어요.`, true)}>{busy ? "저장 중…" : "저장"}</Button></>
        : <Button className="sj-btn--block" disabled={!valid} onClick={() => { setError(""); setSheet("review"); }}>검토하고 저장</Button>}>
      <div className="td">{sheet === "review" ? <>
        <Kv k={lent ? "받은 금액" : "갚은 금액"} v={won(amount)} />{split && <><Kv k="원금" v={won(pAmt)} /><Kv k="이자" v={won(iAmt)} /></>}{form.installmentNo != null && <Kv k="회차" v={`${form.installmentNo}회차`} />}<Kv k={lent ? "받은 날" : "갚은 날"} v={form.on && formatDate(form.on)} /><Kv k="증빙 위치" v={form.evidence} />
        <Kv k={agreed ? "저장하면 남는 원금" : "저장하면 남는 돈"} v={v.balance != null ? won(Math.max(v.balance - principalReduction, 0)) : "확인 필요"} small={agreed ? (v.interest_remaining == null ? "이자 총액은 아직 안 정했어요" : `남는 이자 ${won(v.interest_remaining - iAmt)}`) : undefined} /></> : <>
        {agreed ? <>
          <AmountField id="rcv-p" label="원금" value={form.principalPart} onChange={(a) => setForm({ ...form, principalPart: a })} error={problem || undefined}
            help={<>남은 원금 {won(v.balance)} {!!v.balance && <button type="button" className="link" onClick={() => setForm({ ...form, principalPart: v.balance!.toLocaleString("ko-KR") })}>전부 넣기</button>}</>} />
          <AmountField id="rcv-i" className="mt-8" label="이자" value={form.interestPart} onChange={(a) => setForm({ ...form, interestPart: a })} error={interestOver || undefined}
            help={<>{v.interest_remaining == null ? "받은 이자가 없으면 0을 넣어 주세요." : `남은 이자 ${won(v.interest_remaining)}. 없으면 0을 넣어 주세요.`} 합계 <b>{won(amount)}</b></>} />
          {form.installmentNo != null && <p className="cap mt-8">{form.installmentNo}회차로 기록해요.</p>}
        </> : form.installmentNo != null ? <p className="sub">{form.installmentNo}회차 금액 <b>{won(amount)}</b>{form.installmentNo != null && <button type="button" className="link" onClick={() => setForm({ ...emptyForm(form.on || kst()), on: form.on || kst() })}>회차 지정 해제</button>}</p> : <AmountField id="rcv" label={lent ? "받은 금액" : "갚은 금액"} value={form.amount} onChange={(a) => setForm({ ...form, amount: a })} error={problem || undefined}
          help={<>남은 금액 {won(v.balance)} {!!v.balance && <button type="button" className="link" onClick={() => setForm({ ...form, amount: v.balance!.toLocaleString("ko-KR") })}>전부 넣기</button>}</>} />}
        {!agreed && form.installmentNo != null && <p className="cap mt-8">{form.installmentNo}회차로 기록해요.</p>}
        <DateField id="rcvon" className="mt-8" label={lent ? "받은 날" : "갚은 날"} value={form.on} max={today} onChange={(d) => setForm({ ...form, on: d })} />
        <div className="field mt-16"><label htmlFor="ev">증빙 위치</label><input id="ev" className="inp" value={form.evidence} placeholder="예: 은행 앱 이체 내역 1/10" maxLength={200} onChange={(e) => setForm({ ...form, evidence: e.target.value })} />
          {sameEvidence ? <p className="td-err mt-4" role="alert">같은 이름의 증빙이 이미 있어요. 날짜를 붙여 구분해 주세요.</p> : <p className="help">어디서 확인할 수 있는지만 적어 주세요. 계좌번호는 적지 않아도 돼요.</p>}</div></>}
        {err}</div>
    </Sheet>
    <Sheet open={sheet === "revoke"} title="이 기록을 취소할까요?" onClose={() => { if (!busy) setSheet(null); }}
      footer={<><Button variant="outline" disabled={busy} onClick={() => setSheet(null)}>그대로 두기</Button><Button disabled={busy || !target} onClick={() => target && run(async () => { const saved = await v15.revokeRepayment(L.loan_id, target.repayment_id); watchBalance(saved.case?.case?.case_id); return saved; }, "기록을 취소하고 남은 금액을 다시 계산했어요.")}>{busy ? "취소 중…" : "기록 취소하기"}</Button></>}>
      <div className="td">{target && <><Kv k={formatDate(target.on)} v={won(target.amount)} small={target.evidence_ref} /><p className="sub mt-8">남은 금액에 다시 더해요. {done ? "완료 표시도 풀려요. " : ""}취소했다는 이력은 남아요.</p></>}{err}</div>
    </Sheet>
  </div>;

  // 끝. 돈을 다 받고 양쪽이 확인한 뒤에만 기쁜 표정이 나와요.
  if (done) return shell(<>
    <div style={{ width: 168, margin: "16px auto 0" }}><Face k="E22" /></div>
    <div className="center"><h2 className="h-xl mt-16">{lent ? "제 돈이 제자리에." : "약속을 지켰어요."}</h2>{v.relation_label && <Chip tone="line">{v.relation_label}</Chip>}<p className="p dim">{L.counterparty_ref}에게 {lent ? "빌려준" : "빌린"} {won(L.principal)}, 양쪽이 확인했어요.</p></div>
    <div className="mt-20"><MoneyProgress p={p} label="상환" got={got} base="원금" compact /></div>
    {msg && <p className="guard mt-16" role="status">{msg}</p>}
    {balanceNote && <p className="sub mt-8" role="status">남은 금액을 다시 계산했어요. {balanceNote}</p>}
    <div className="mt-20"><Kv k="알림" v="더 보내지 않아요" /></div>
    {records}{history}{sheets}
  </>, <Link className="btn sec" href="/records">처리 기록 보기</Link>);

  return shell(<>
    <div className="mt-8"><Chip tone={wait ? "amber" : d != null && d <= 7 ? "coral" : "forest"}>{wait ? "양쪽 확인 전" : d != null && d < 0 ? "예정일 지남" : p.state === "partial" ? `일부 ${got}` : "약속한 날 전"}</Chip>{v.relation_label && <> <Chip tone="line">{v.relation_label}</Chip></>}</div>
    <div className="mt-12"><MoneyProgress p={p} label={`아직 ${lent ? "받을" : "갚을"} ${agreed ? "원금" : "돈"}`} got={got} base="원금" /></div>
    {msg && <p className="guard mt-16" role="status">{msg}</p>}
    {balanceNote && <p className="sub mt-8" role="status">남은 금액을 다시 계산했어요. {balanceNote}</p>}
    {!sheet && err}
    {wait && <section className="today" aria-label="양쪽 확인"><h3 style={{ marginTop: 0 }}>양쪽이 확인하면 끝나요.</h3>
      <p>{unknown ? (sharesFailed ? "상대가 링크로 답했는지 불러오지 못했어요. 아래 ‘상대에게 확인받기’에서 다시 불러와 주세요." : "상대의 답을 확인하고 있어요.") : theirs ? `${josa(L.counterparty_ref, "이", "가")} 링크에서 맞다고 확인했어요. 내 확인만 남았어요.` : mine ? `내 확인은 끝났어요. ${josa(L.counterparty_ref, "이", "가")} 맞다고 하면 눌러 주세요. 상대 확인도 내가 전해 들은 내용으로 기록돼요.` : `${agreed && v.interest_total ? `원금 ${won(L.principal)}과 이자 ${won(v.interest_total)}` : won(L.principal)}을 모두 ${lent ? "받은" : "갚은"} 게 맞는지 먼저 확인해 주세요.`}</p></section>}
    <div className="mt-16">
      <Kv k="갚기로 한 날" v={L.due_on ? `${formatDate(L.due_on)} · ${dLabel(d)}` : "확인 필요"} />
      <Kv k="이자" v={agreed ? `연 ${L.interest.annual_rate_pct}%` : INTEREST[L.interest.kind] ?? "확인 필요"} small={[agreed && v.interest_remaining != null ? `남은 이자 ${won(v.interest_remaining)}` : "", L.interest.basis_ref].filter(Boolean).join(" · ") || undefined} />
      <Kv k="알림" v={v.preference.reminder ? REMIND[v.preference.reminder] : "아직 안 정함"} />
    </div>
    {records}
    <div className="mt-16"><LoanInstallment loan={L} onPick={pickRow} />
      {agreed && L.status === "active" && <LoanInterestTotal key={L.terms_version} v={v} onSaved={() => { setError(""); setMsg("이자 총액을 저장했어요."); setReload((n) => n + 1); }} />}</div>
    {settings}{history}{sheets}
  </>, wait ? <button type="button" className="btn pri" disabled={busy || unknown} onClick={() => run(() => v15.confirmLoan(L.loan_id, mine ? "counterparty" : "owner", v.repayment_snapshot), mine || theirs ? "양쪽 확인이 끝났어요." : "내 확인을 기록했어요. 상대 확인이 남았어요.")}>{busy ? "기록 중…" : mine ? "상대도 맞다고 했어요" : "네, 맞아요"}</button>
    : L.status === "active" ? <button type="button" className="btn pri" onClick={openInput}>{lent ? "받은 돈 기록하기" : "갚은 돈 기록하기"}</button> : undefined);
}
