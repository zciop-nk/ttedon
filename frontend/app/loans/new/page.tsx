"use client";
// LOAN 빌려준 돈 등록 (v1.5 · 직접 입력). POST /api/loans. 상대 이름 대신 별칭만 적어요(실명·연락처 저장 안 함).
// 이자 약정(연 이율·근거)과 분할 상환 횟수(F05-03)를 적고, 나눠 갚는 금액은 서버 미리보기로 확인해요.
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Lead } from "@/components/td/flow";
import { ChatImport } from "@/components/chat-import";
import { REL } from "@/components/loan-relation";
import { RelationHint } from "@/components/relation-hint";
import { errorMessage, p0b, v15, type LoanInstallmentPlan } from "@/lib/api";
import { readChat, takeTalk } from "@/lib/talk";
import { AmountField, DateField } from "@/components/ui/fields";

const won = (n: number) => `${n.toLocaleString("ko-KR")}원`;

export default function NewLoan() {
  const router = useRouter();
  const [who, setWho] = useState("");
  const [relation, setRelation] = useState(""); // 고르지 않으면 저장하지 않아요
  const [amount, setAmount] = useState("");
  const [due, setDue] = useState("");
  const [interest, setInterest] = useState<"none_explicit" | "agreed" | "unknown">("none_explicit");
  const [rate, setRate] = useState("");
  const [basis, setBasis] = useState("");
  const [count, setCount] = useState("");
  const [preview, setPreview] = useState<LoanInstallmentPlan | null>(null);
  const [previewErr, setPreviewErr] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const [chat, setChat] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [heard, setHeard] = useState<string[] | null>(null);
  const lock = useRef(false);
  // 말로 등록하기에서 넘어온 값. 한 번만 채우고, 저장은 아래 버튼으로 직접 해요.
  useEffect(() => { const t = setTimeout(() => { const r = takeTalk("loan"); if (!r) return; setWho(r.loan.who); setAmount(r.loan.amount); setDue(r.loan.due); setInterest(r.loan.interest); setHeard(r.found); }, 0); return () => clearTimeout(t); }, []);
  const wonAmount = Number(amount.replace(/\D/g, "")) || 0;
  const rateNum = Number(rate);
  const countNum = count ? Number(count) : null;
  const rateOk = interest !== "agreed" || (!!rate.trim() && Number.isFinite(rateNum) && rateNum > 0 && rateNum <= 20);
  const countOk = countNum == null || (Number.isInteger(countNum) && countNum >= 2 && countNum <= 120);
  const basisOk = interest === "unknown" || !!basis.trim();
  const ok = who.trim() && wonAmount > 0 && due && basisOk && rateOk && countOk;

  const resetPreview = () => { setPreview(null); setPreviewErr(""); };
  // 다 붙여 넣은 뒤에 한 번 읽어요(치는 도중의 숫자를 금액으로 굳히지 않게).
  // 카톡에서 찾은 값은 비어 있는 칸에만 넣어요. 이미 적은 값은 바꾸지 않아요.
  function fromChat(t: string) {
    const r = readChat(t, new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" }));
    if (r.amount && !amount) setAmount(r.amount);
    if (r.due && !due) setDue(r.due);
    if ((r.amount && !amount) || (r.due && !due)) resetPreview();
  }
  async function showPreview() {
    if (previewing || !ok || countNum == null) return;
    setPreviewing(true); setPreviewErr("");
    try {
      setPreview(await v15.installmentPlanPreview({
        principal: wonAmount, due_on: due, interest_kind: interest,
        ...(interest !== "unknown" ? { interest_basis: basis.trim() } : {}),
        ...(interest === "agreed" ? { annual_rate_pct: rateNum } : {}),
        installment_count: countNum,
      }));
    } catch (e) { setPreviewErr(errorMessage(e)); } finally { setPreviewing(false); }
  }

  async function save() {
    if (lock.current || !ok) return;
    lock.current = true; setBusy(true); setError("");
    try {
      const r = await v15.createLoan({
        counterparty_ref: who.trim(), principal: wonAmount, due_on: due, interest_kind: interest,
        ...(interest !== "unknown" ? { interest_basis: basis.trim() } : {}),
        ...(interest === "agreed" ? { annual_rate_pct: rateNum } : {}),
        ...(countNum != null ? { installment_count: countNum } : {}),
        funded: true,
      });
      // 약속은 이미 저장됐어요. 관계 저장이 안 되면 약속 화면에서 다시 고를 수 있어요.
      if (relation) await p0b.setLoanRelation(r.loan.loan_id, relation).catch(() => {});
      router.push(`/loans/${encodeURIComponent(r.loan.loan_id)}`);
    } catch (e) { setError(errorMessage(e)); lock.current = false; setBusy(false); }
  }
  return <ProductShell current="/passes" back="/register" title="빌려준 돈 등록"
    cta={<button type="button" className="btn pri" disabled={busy || !ok} onClick={save}>{busy ? "저장하고 있어요…" : "약속 저장하기"}</button>}>
    <Lead title="둘이 정한 약속을 적어 주세요.">돈은 옮기지 않고, 적어 주신 약속만 챙겨요.</Lead>
    {heard && <div className="guard mt-8" role="status"><div><b>{heard.length ? `${heard.join(", ")} 칸을 채워 뒀어요.` : "말에서 찾은 값이 없어요."}</b> 맞는지 보고 빈칸을 채워 주세요. 아직 저장하지 않았어요.</div></div>}
    {error && <div className="td-err mt-12" role="alert">{error}</div>}
    <ChatImport text={chat} onText={setChat} onDone={fromChat} />
    <section className="loan-part"><h2 className="lbl-s">상대와 금액</h2>
    <div className="field mt-16"><label htmlFor="who">누구에게 빌려줬나요?</label><input id="who" className="inp" maxLength={40} placeholder="예: 친구 B" value={who} onChange={(e) => setWho(e.target.value)} />
      <p className="help">실명·연락처 대신 알아볼 수 있는 별칭만 적어 주세요.</p></div>
    <div className="field mt-12"><label id="rel-q">어떤 사이인가요? (선택)</label><div className="opts" role="group" aria-labelledby="rel-q">
      {REL.filter((r) => r.value !== "unknown").map((r) => <button key={r.value} type="button" className="opt" aria-pressed={relation === r.value} onClick={() => setRelation(relation === r.value ? "" : r.value)}>{r.label}</button>)}</div>
      {!relation && <RelationHint text={`${who}\n${chat}`} disabled={busy} onPick={setRelation} />}</div>
    <AmountField id="amt" className="mt-12" label="빌려준 금액" placeholder="예: 1,000,000" value={amount} onChange={(a) => { setAmount(a); resetPreview(); }} />
    </section>
    <section className="loan-part"><h2 className="lbl-s">상환 약속</h2>
    <DateField id="due" className="mt-12" label="갚기로 한 날" value={due} onChange={(d) => { setDue(d); resetPreview(); }} min="2000-01-01" help="이미 지난 날도 적을 수 있어요." />
    <div className="field mt-12"><label>이자</label><div className="seg" role="group" aria-label="이자">
      <button type="button" aria-pressed={interest === "none_explicit"} onClick={() => { setInterest("none_explicit"); resetPreview(); }}>무이자로 정함</button>
      <button type="button" aria-pressed={interest === "agreed"} onClick={() => { setInterest("agreed"); resetPreview(); }}>이자 약속 있음</button>
      <button type="button" aria-pressed={interest === "unknown"} onClick={() => { setInterest("unknown"); resetPreview(); }}>정하지 않음</button></div></div>
    {interest === "agreed" && <div className="field mt-12"><label htmlFor="rate">연 이율 (%)</label>
      <input id="rate" className="inp num" inputMode="decimal" value={rate} maxLength={5} placeholder="예: 5"
        onChange={(e) => { setRate(e.target.value.replace(/[^\d.]/g, "")); resetPreview(); }} />
      <p className="help">연 20%까지 적을 수 있어요. 분할하면 회차마다 남은 원금 × 연이율 ÷ 12로 이자를 계산해요.</p></div>}
    {interest !== "unknown" && <div className="field mt-12"><label htmlFor="basis">{interest === "agreed" ? "이자 약속의 근거" : "무이자로 정한 근거"}</label>
      <input id="basis" className="inp" maxLength={200} placeholder={interest === "agreed" ? "예: 12월 20일 카톡으로 연 5% 약속" : "예: 차용증, 12월 14일 카톡"} value={basis} onChange={(e) => { setBasis(e.target.value); resetPreview(); }} /></div>}
    </section>
    <section className="loan-part"><h2 className="lbl-s">분할 상환 (선택)</h2>
    <div className="field mt-12"><label htmlFor="count">나눠 갚을 회차</label>
      <input id="count" className="inp num" inputMode="numeric" value={count} maxLength={3} placeholder="비우면 한 번에 갚기"
        onChange={(e) => { setCount(e.target.value.replace(/\D/g, "")); resetPreview(); }} />
      <p className="help">2~120회. 정하면 회차별 날짜·원금·이자를 나눠 보여 드려요.</p></div>
    {countNum != null && <button type="button" className="btn sec mt-12" disabled={!ok || previewing} onClick={showPreview}>{previewing ? "계산하는 중…" : "분할 금액 미리 보기"}</button>}
    {previewErr && <div className="td-err mt-12" role="alert">{previewErr}</div>}
    {preview && <div className="mt-12">
      <p className="sub">{preview.interest_kind === "agreed"
        ? `이자 합계 ${preview.total_interest == null ? "미확인" : won(preview.total_interest)} · 총 ${preview.total_amount == null ? "미확인" : won(preview.total_amount)}`
        : preview.note}</p>
      <ul>{preview.rows.map((row) => <li key={row.installment_no} className="kv">
        <span className="k">{row.installment_no}회차 · {row.due_on}</span>
        <span className="v num">{row.total == null ? `${won(row.principal)} + 이자 미확인` : won(row.total)}</span></li>)}</ul>
      <p className="cap mt-8">저장 전에 보여 드리는 계산이에요. 실제 저장하면 이 조건으로 약속을 만든어요.</p>
    </div>}
    </section>
  </ProductShell>;
}
