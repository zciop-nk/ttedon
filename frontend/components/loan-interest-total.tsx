"use client";
// 이자 총액 정하기 (F05-03). 이자가 있는 약속은 총액이 정해져야 다 갚았는지 판단할 수 있어요.
// 나눠 갚기로 정했으면 서버가 계산한 합계를 쓰고, 둘이 다르게 정했으면 여기서 고쳐요.
import { useRef, useState } from "react";
import { AmountField } from "@/components/ui/fields";
import { Fold } from "@/components/td/flow";
import { won } from "@/components/td/promise-card";
import { errorMessage, v15, type LoanView } from "@/lib/api";

export function LoanInterestTotal({ v, onSaved }: { v: LoanView; onSaved: () => void }) {
  const total = v.interest_total ?? null;
  const [value, setValue] = useState(total == null ? "" : String(total));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const filled = /\d/.test(value), amount = Number(value.replace(/\D/g, "")) || 0;
  async function save() {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    try { await v15.setInterestTotal(v.loan.loan_id, amount, v.loan.terms_version); onSaved(); }
    catch (e) { setError(errorMessage(e)); } finally { lock.current = false; setBusy(false); }
  }
  return <Fold title="이자 총액" sub={total == null ? "아직 정하지 않았어요" : won(total)} open={total == null}>
    <p className="sub">{total == null ? "이자가 모두 얼마인지 적어야, 다 갚았을 때 약속을 끝낼 수 있어요." : "일찍 갚거나 둘이 다르게 정했으면 고쳐 주세요. 고치면 먼저 받은 확인은 다시 받아야 해요."}</p>
    <AmountField id="int-total" className="mt-12" label="둘이 정한 이자 총액" value={value} disabled={busy} error={error || undefined}
      onChange={(x) => { setValue(x); setError(""); }} help="이자를 받지 않기로 했으면 0을 적어 주세요." />
    <button type="button" className="btn sec mt-12" disabled={busy || !filled || amount === total} onClick={save}>{busy ? "저장 중…" : "이자 총액 저장"}</button>
  </Fold>;
}
