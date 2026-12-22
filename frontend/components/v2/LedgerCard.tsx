import type { ReactNode } from "react";

/**
 * LedgerCard — C안 차용(C-1~C-3): 장부 괘선 · 영수증 리듬 · 확인 도장.
 * A안 팔레트(포레스트 #174C40 / 종이 #FCFCF9) 안에서만 쓴다.
 * - 위·아래 2px 실선, 머리(문서 번호·기준일) → 항목 → 합계(이중 괘선) → 발급 정보(점선 절취선)
 * - 도장(seal)은 상태 의미가 있을 때만 1개. 금액·입력창 위에 겹치지 않게 머리 오른쪽에 둔다.
 */
export type LedgerSealProps = {
  /** 짧은 상태 문구: "떼돈 확인" 등 */
  text: string;
  /** 기준일 (예: "2026년 12월 22일") */
  date?: string;
  tone?: "brand" | "due";
  size?: "md" | "sm";
};

export function LedgerSeal({ text, date, tone = "brand", size = "md" }: LedgerSealProps) {
  return (
    <div
      className={`v2-seal v2-seal--${size}`}
      data-tone={tone}
      role="img"
      aria-label={`확인 도장: ${text}${date ? ` · ${date}` : ""}`}
    >
      <span className="v2-seal__in" aria-hidden="true">
        <span className="v2-seal__text">{text}</span>
        {date && <span className="v2-seal__date">{date}</span>}
      </span>
    </div>
  );
}

export function LedgerCard({
  eyebrow,
  title,
  docNo,
  meta,
  seal,
  children,
  total,
  footer,
  closeMark = "— 떼돈 —",
  plain = false,
}: {
  /** 문서 종류 꼬리표 (예: "안심 점검 결과") */
  eyebrow?: ReactNode;
  title?: ReactNode;
  /** 문서 번호 (예: "chk-…") */
  docNo?: string;
  /** 기준일·발급 정보 등 짧은 꼬리표 */
  meta?: ReactNode;
  seal?: LedgerSealProps;
  children: ReactNode;
  /** 합계·요약 행 (이중 괘선 위) */
  total?: ReactNode;
  /** 절취선 아래 발급 정보·고지 */
  footer?: ReactNode;
  closeMark?: string;
  plain?: boolean;
}) {
  return (
    <section className={`v2-ledger${plain ? " v2-ledger--plain" : ""}`} aria-label={typeof title === "string" ? title : "장부"}>
      {(eyebrow || title || docNo || meta || seal) && (
        <header className="v2-ledger__head">
          <div className="v2-ledger__headmain">
            {eyebrow && <p className="v2-ledger__doctitle">{eyebrow}</p>}
            {title && <h2 className="v2-ledger__title">{title}</h2>}
            {(docNo || meta) && (
              <div className="v2-ledger__meta">
                {docNo && <span>문서번호 {docNo}</span>}
                {meta}
              </div>
            )}
          </div>
          {seal && <LedgerSeal {...seal} />}
        </header>
      )}
      <div className="v2-ledger__body">{children}</div>
      {total && <div className="v2-ledger__total">{total}</div>}
      {footer && <footer className="v2-ledger__foot">{footer}</footer>}
      {closeMark && <p className="v2-ledger__close" aria-hidden="true">{closeMark}</p>}
    </section>
  );
}
