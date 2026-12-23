"use client";
// 저장한 차용 약정 조건 고치기 (F05-02). PATCH /api/loans/{id}/terms — 바뀐 조건만, 화면이 읽은 버전과 함께 보낸다.
// 화면이 본 버전과 서버 버전이 다르면 409(stale)로 덮어쓰지 않는다.
import { useMemo, useState } from "react";
import { AmountField, DateField } from "@/components/ui/fields";
import { Fold } from "@/components/td/flow";
import { errorMessage, v15, type Loan } from "@/lib/api";
import { buildTermsPatch, draftFromLoan, type LoanTermsDraft } from "@/lib/loan-terms";

const KINDS: { value: LoanTermsDraft["interestKind"]; label: string }[] = [
  { value: "none_explicit", label: "무이자로 정함" },
  { value: "agreed", label: "이자 약속 있음" },
  { value: "unknown", label: "정하지 않음" },
];

export function LoanTerms({ loan, onChange }: { loan: Loan; onChange: () => void }) {
  const [draft, setDraft] = useState<LoanTermsDraft>(() => draftFromLoan(loan));
  const [synced, setSynced] = useState(loan.terms_version);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  // 다른 곳에서 조건이 바뀌어 버전이 오르면(저장 뒤 포함) 초안을 새 조건으로 맞춘다
  if (synced !== loan.terms_version) {
    setSynced(loan.terms_version);
    setDraft(draftFromLoan(loan));
  }

  const set = (patch: Partial<LoanTermsDraft>) => { setDraft((d) => ({ ...d, ...patch })); setMsg(""); setError(""); };
  const built = useMemo(() => buildTermsPatch(loan, draft), [loan, draft]);
  const agreed = draft.interestKind === "agreed";

  async function save() {
    if (busy || !built.patch) return;
    setBusy(true); setError(""); setMsg("");
    try {
      await v15.updateLoanTerms(loan.loan_id, built.patch);
      setMsg("약속 조건을 고쳤어요.");
      onChange();
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }

  return <Fold title="약속 조건 고치기" sub={`조건 ${loan.terms_version}번째 · 금액·날짜·이자·분할`}>
    <p className="sub">둘이 새로 정한 내용만 고쳐 주세요. 고치면 알림과 양쪽 확인은 새 조건으로 다시 시작돼요.</p>
    <AmountField id="lt-principal" className="mt-12" label="빌려준 금액" value={draft.principal}
      onChange={(v) => set({ principal: v })} disabled={busy} />
    <DateField id="lt-due" className="mt-8" label="갚기로 한 날" value={draft.dueOn}
      onChange={(v) => set({ dueOn: v })} disabled={busy} />
    <div className="field mt-12"><label>이자</label>
      <div className="seg" role="group" aria-label="이자">
        {KINDS.map((k) => <button key={k.value} type="button" disabled={busy} aria-pressed={draft.interestKind === k.value}
          onClick={() => set({ interestKind: k.value, ...(k.value !== "agreed" ? { rate: "" } : {}) })}>{k.label}</button>)}
      </div>
    </div>
    {agreed && <div className="field mt-12"><label htmlFor="lt-rate">연 이율 (%)</label>
      <input id="lt-rate" className="inp num" inputMode="decimal" value={draft.rate} disabled={busy} maxLength={5}
        placeholder="예: 5" onChange={(e) => set({ rate: e.target.value.replace(/[^\d.]/g, "") })} />
      <p className="help">연 20%까지 적을 수 있어요. 분할 상환 이자는 회차마다 남은 원금에 연이율 ÷ 12로 계산해요.</p></div>}
    {draft.interestKind !== "unknown" && <div className="field mt-12">
      <label htmlFor="lt-basis">{agreed ? "이자 약속의 근거" : "무이자로 정한 근거"}</label>
      <input id="lt-basis" className="inp" value={draft.basis} maxLength={200} disabled={busy}
        placeholder={agreed ? "예: 12월 20일 카톡으로 연 5% 약속" : "예: 차용증에 무이자로 적음"}
        onChange={(e) => set({ basis: e.target.value })} /></div>}
    <div className="field mt-12"><label htmlFor="lt-count">분할 상환 (회차)</label>
      <input id="lt-count" className="inp num" inputMode="numeric" value={draft.installmentCount} disabled={busy} maxLength={3}
        placeholder="비우면 한 번에 갚기" onChange={(e) => set({ installmentCount: e.target.value.replace(/\D/g, "") })} />
      <p className="help">2~120회. 정하면 회차별 날짜·원금·이자를 나눠 보여 드려요.</p></div>
    {error && <div className="td-err mt-12" role="alert">{error}</div>}
    {msg && <p className="guard mt-12" role="status">{msg}</p>}
    {built.error && !msg && <p className="cap mt-12">{built.error}</p>}
    <button type="button" className="btn sec mt-12" disabled={busy || !built.patch} onClick={save}>
      {busy ? "저장 중…" : "조건 저장하기"}</button>
  </Fold>;
}
