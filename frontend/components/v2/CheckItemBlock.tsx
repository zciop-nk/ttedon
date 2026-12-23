import type { CheckItem } from "@/lib/v2-api";
import { BasisTag, type EvidenceBasis } from "./MoneyRow";
import { SignalBadge } from "./SignalBadge";

/**
 * CheckItemBlock — /check 무료 미리보기와 /r/[token] 공유 점검서가 함께 쓰는 점검 항목 1건.
 * - 잠긴 항목(locked)은 서버가 내용을 싣지 않으므로 블러 자리와 "잠금 해제 후 확인할 수 있어요"만 보여 준다.
 * - 열린 항목은 결론 → 설명 → 근거 배지(확인/추정) → 원문 발췌(형광펜) 순서(영수증 리듬 C-3).
 */
const LEVEL_LABEL: Record<CheckItem["level"], string> = {
  red: "위험",
  amber: "확인 필요",
  green: "양호",
};

function basisOf(verification: CheckItem["verification"]): EvidenceBasis {
  return verification === "confirmed" ? "confirmed" : "estimated";
}

export function CheckItemBlock({ item }: { item: CheckItem }) {
  if (item.locked) {
    return (
      <div className="v2-item">
        <div className="v2-item__top">
          <span className="v2-item__label">{item.label}</span>
          <SignalBadge level={item.level} label={LEVEL_LABEL[item.level]} />
          <BasisTag basis={basisOf(item.verification)} />
        </div>
        <div className="v2-locked">
          <span className="v2-locked__bar" aria-hidden="true" />
          <span className="v2-locked__bar" aria-hidden="true" />
          <span className="v2-locked__bar" aria-hidden="true" />
          <p className="v2-locked__msg">잠금 해제 후 확인할 수 있어요</p>
        </div>
      </div>
    );
  }
  return (
    <div className="v2-item">
      <div className="v2-item__top">
        <span className="v2-item__label">{item.label}</span>
        <SignalBadge level={item.level} label={LEVEL_LABEL[item.level]} />
      </div>
      <h3 className="v2-item__headline">{item.headline}</h3>
      {item.summary && <p className="v2-item__summary">{item.summary}</p>}
      <p className="v2-item__basis">
        <BasisTag basis={basisOf(item.verification)} />
        <span>{item.basis_note ?? (item.verification === "confirmed" ? "계약서 문구에서 확인" : "계약서에 없어 추정")}</span>
      </p>
      {item.evidence.map((ev, i) => (
        <blockquote key={`${ev.clause_id}-${i}`} className="v2-quote">
          <span className="v2-quote__tag">
            조항 {ev.clause_id.replace(/^c(?=\d+$)/, "")}
            {ev.title ? ` · ${ev.title}` : ""}
          </span>
          <mark>{ev.quote}</mark>
        </blockquote>
      ))}
    </div>
  );
}
