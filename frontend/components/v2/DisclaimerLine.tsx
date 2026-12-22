import type { ReactNode } from "react";
import { Icon } from "@/components/ui/Icon";

/**
 * DisclaimerLine — 추정 vs 확인 근거 고지 1줄.
 * 확인(계약서 문구에서 읽음)과 추정(문구가 없어 계산)을 배지와 문장으로 구분해 함께 보여 준다.
 */
export function DisclaimerLine({
  text,
  children,
  confirmedCount,
  estimatedCount,
}: {
  /** 서버가 준 고지 문장 또는 화면 문장 */
  text?: string;
  children?: ReactNode;
  confirmedCount?: number;
  estimatedCount?: number;
}) {
  const showCounts = typeof confirmedCount === "number" || typeof estimatedCount === "number";
  const body =
    text ??
    (children as string | undefined) ??
    "확인은 계약서 문구에서 읽은 내용, 추정은 문구가 없어 계산한 값이에요. 법률 자문이나 거래 보증이 아니에요.";
  return (
    <p className="v2-disclaimer" role="note">
      <Icon name="question" size={16} />
      <span>
        {showCounts && (
          <span className="v2-disclaimer__counts">
            <span className="v2-basis v2-basis--confirmed">확인 {confirmedCount ?? 0}건 · 문구에서 확인</span>
            <span className="v2-basis v2-basis--estimated">추정 {estimatedCount ?? 0}건 · 문구가 없어 추정</span>
          </span>
        )}
        <span className="v2-disclaimer__text">{body}</span>
      </span>
    </p>
  );
}
