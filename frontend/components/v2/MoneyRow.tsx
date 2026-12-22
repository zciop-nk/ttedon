import type { ReactNode } from "react";
import { formatKrw } from "@/lib/v2-format";

/**
 * MoneyRow — B안 차용(B-1): 라벨 + 우측 정렬 tabular-nums 금액 + 근거 배지(확인/추정/모름).
 * - 금액은 항상 오른쪽 끝, 기준·근거는 같은 행에 둔다.
 * - 값이 null이면 0원으로 바꾸지 않고 "계산할 수 없어요"(또는 지정한 문구)를 보여 준다.
 */
export type EvidenceBasis = "confirmed" | "estimated" | "unknown";

export const BASIS_LABEL: Record<EvidenceBasis, string> = {
  confirmed: "확인",
  estimated: "추정",
  unknown: "모름",
};

export const BASIS_NOTE: Record<EvidenceBasis, string> = {
  confirmed: "계약서 문구에서 확인한 내용이에요",
  estimated: "문구가 없거나 단순 계산한 추정이에요",
  unknown: "확인하지 못했어요",
};

export function BasisTag({ basis, label }: { basis: EvidenceBasis; label?: string }) {
  return (
    <span className={`v2-basis v2-basis--${basis}`} data-basis={basis}>
      {label ?? BASIS_LABEL[basis]}
    </span>
  );
}

export function MoneyRow({
  label,
  sub,
  amountKrw,
  basis,
  note,
  size = "md",
  nullText = "계산할 수 없어요",
  amountLabel,
}: {
  label: ReactNode;
  sub?: ReactNode;
  /** 금액(원). null·undefined면 지어내지 않고 nullText를 보여 준다 */
  amountKrw: number | null | undefined;
  basis?: EvidenceBasis;
  note?: ReactNode;
  size?: "md" | "lg";
  nullText?: string;
  /** 금액이 무슨 뜻인지 스크린리더에 덧붙일 때 (예: "희망가") */
  amountLabel?: string;
}) {
  const hasAmount = typeof amountKrw === "number" && Number.isFinite(amountKrw);
  return (
    <div className={`v2-mrow v2-mrow--${size}`} data-basis={basis}>
      <div className="v2-mrow__main">
        <div className="v2-mrow__label">
          <span>{label}</span>
          {basis && <BasisTag basis={basis} />}
        </div>
        {sub && <div className="v2-mrow__sub">{sub}</div>}
      </div>
      <div className="v2-mrow__amount v2-num">
        {hasAmount ? (
          <>
            {amountLabel && <span className="v2-sr">{amountLabel} </span>}
            {formatKrw(amountKrw)}
          </>
        ) : (
          <span className="v2-mrow__none">{nullText}</span>
        )}
      </div>
      {note && <div className="v2-mrow__note">{note}</div>}
    </div>
  );
}
