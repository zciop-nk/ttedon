"use client";
// 분할 상환 계획 (F05-03). GET /api/loans/{id}/installment-plan — 회차별 날짜·원금·이자·합계와 기록 여부.
// 회차 이자는 서버가 결정형 규칙(남은 원금 × 연이율 ÷ 12)으로 계산한다. 화면에서 다시 계산하지 않는다.
import { useEffect, useState } from "react";
import { Fold } from "@/components/td/flow";
import { errorMessage, v15, type Loan, type LoanInstallmentPlan, type LoanInstallmentRow } from "@/lib/api";
import { formatDate } from "@/lib/copy";

const won = (n: number) => `${n.toLocaleString("ko-KR")}원`;

export function LoanInstallment({ loan, onPick }: { loan: Loan; onPick: (row: LoanInstallmentRow) => void }) {
  const [plan, setPlan] = useState<LoanInstallmentPlan | null>(null);
  const [error, setError] = useState("");
  const count = loan.installment_count ?? null;
  useEffect(() => {
    if (count == null) return;
    const ac = new AbortController();
    v15.loanInstallmentPlan(loan.loan_id, ac.signal)
      .then((p) => { if (!ac.signal.aborted) { setPlan(p); setError(""); } })
      .catch((e) => { if (!ac.signal.aborted) setError(errorMessage(e)); });
    return () => ac.abort();
  }, [loan.loan_id, loan.repayment_version, count]);

  if (count == null) return null;
  return <Fold title="분할 상환 계획" sub={plan ? `${plan.installment_count}회 · ${plan.paid_count}회 기록됨` : `${count}회`}>
    {error && <div className="td-err mt-12" role="alert">{error}</div>}
    {!plan && !error && <p className="sub" role="status">분할 금액을 계산하고 있어요.</p>}
    {plan && <>
      <p className="sub">{plan.interest_kind === "agreed"
        ? `연 ${plan.annual_rate_pct}% 약정 · 이자 합계 ${plan.total_interest == null ? "미확인" : won(plan.total_interest)}${plan.total_amount == null ? "" : ` · 총 ${won(plan.total_amount)}`}`
        : plan.note}</p>
      <ul className="mt-12">
        {plan.rows.map((row) => <li key={row.installment_no} className="ev">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 12 }}>
            <b>{row.installment_no}회차 · {formatDate(row.due_on)}</b>
            <b className="num">{row.total == null ? "—" : won(row.total)}</b>
          </div>
          <p className="sub mt-4">원금 {won(row.principal)}{row.interest == null ? " · 이자 미확인" : ` · 이자 ${won(row.interest)}`}</p>
          {row.status === "paid" ? <p className="cap mt-4">기록됨</p>
            : loan.status === "active" ? <button type="button" className="link mt-8"
              onClick={() => onPick(row)}>이 회차 기록하기</button> : null}
        </li>)}
      </ul>
      <p className="cap mt-8">{plan.note}</p>
    </>}
  </Fold>;
}
