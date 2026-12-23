/**
 * 차용 약정 조건 수정(F05-02) 폼 도우미. 화면 값(문자열) ↔ PATCH /api/loans/{id}/terms 본문.
 * 바뀐 조건만 보내고, 서버가 요구하는 expected_terms_version(화면이 읽은 버전)을 함께 보낸다.
 */
export type LoanTermsLike = {
  principal: number | null;
  due_on: string | null;
  interest: { kind: string; annual_rate_pct: number | null; basis_ref: string | null };
  installment_count?: number | null;
  terms_version: number;
};

export type LoanTermsDraft = {
  principal: string;
  dueOn: string;
  interestKind: "none_explicit" | "agreed" | "unknown";
  rate: string;
  basis: string;
  installmentCount: string;
};

export type TermsPatch = {
  expected_terms_version: number;
  principal?: number;
  due_on?: string;
  interest_kind?: "none_explicit" | "agreed" | "unknown";
  interest_basis?: string | null;
  annual_rate_pct?: number | null;
  installment_count?: number | null;
};

const digits = (s: string) => s.replace(/\D/g, "");

export function draftFromLoan(loan: LoanTermsLike): LoanTermsDraft {
  const kind = loan.interest.kind;
  return {
    principal: loan.principal == null ? "" : String(loan.principal),
    dueOn: loan.due_on ?? "",
    interestKind: kind === "agreed" || kind === "unknown" ? kind : "none_explicit",
    rate: loan.interest.annual_rate_pct == null ? "" : String(loan.interest.annual_rate_pct),
    basis: loan.interest.basis_ref ?? "",
    installmentCount: loan.installment_count == null ? "" : String(loan.installment_count),
  };
}

/** 폼 한 곳의 첫 문제를 돌려준다. 문제가 없으면 빈 문자열. */
export function draftError(d: LoanTermsDraft): string {
  if (!digits(d.principal) || Number(digits(d.principal)) <= 0) return "빌려준 금액을 1원 이상 적어 주세요.";
  if (!d.dueOn) return "갚기로 한 날을 골라 주세요.";
  if (d.interestKind === "agreed") {
    const rate = Number(d.rate);
    if (!d.rate.trim() || !Number.isFinite(rate) || rate <= 0 || rate > 20) return "연 이율은 0보다 크고 20% 이하로 적어 주세요.";
    if (!d.basis.trim()) return "이자 약속의 근거를 적어 주세요.";
  }
  if (d.interestKind === "none_explicit" && !d.basis.trim()) return "무이자로 정한 근거를 적어 주세요.";
  if (d.installmentCount.trim()) {
    const n = Number(d.installmentCount.trim());
    if (!Number.isInteger(n) || n < 2 || n > 120) return "분할 상환은 2~120회예요.";
  }
  return "";
}

/** 바뀐 조건만 담은 PATCH 본문. 바뀐 게 없으면 error에 이유가 든다. */
export function buildTermsPatch(loan: LoanTermsLike, d: LoanTermsDraft): { patch: TermsPatch | null; error: string } {
  const err = draftError(d);
  if (err) return { patch: null, error: err };
  const patch: TermsPatch = { expected_terms_version: loan.terms_version };
  const principal = Number(digits(d.principal));
  if (principal !== loan.principal) patch.principal = principal;
  if (d.dueOn !== (loan.due_on ?? "")) patch.due_on = d.dueOn;
  const installment = d.installmentCount.trim() ? Number(d.installmentCount.trim()) : null;
  if (installment !== (loan.installment_count ?? null)) patch.installment_count = installment;

  const rate = d.interestKind === "agreed" ? Number(d.rate) : null;
  const basis = d.interestKind === "unknown" ? null : d.basis.trim();
  const currentKind = loan.interest.kind;
  const kindChanged = d.interestKind !== currentKind;
  const rateChanged = rate !== loan.interest.annual_rate_pct;
  const basisChanged = basis !== (loan.interest.basis_ref ?? null);
  if (kindChanged || rateChanged || basisChanged) {
    patch.interest_kind = d.interestKind;
    patch.interest_basis = basis;
    patch.annual_rate_pct = rate;
  }
  const keys = Object.keys(patch).filter((k) => k !== "expected_terms_version");
  if (keys.length === 0) return { patch: null, error: "바뀐 조건이 없어요." };
  return { patch, error: "" };
}
