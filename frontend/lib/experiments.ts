// B10 전환 실험 — 실제 화면(점검 결제 패널·공유 확인서)에 배정군별 문구·순서를 적용한다.
// 배정은 서버가 sha256(실험+대상)으로 고정한다. API가 실패하면 A안으로 조용히 진행한다(화면을 막지 않는다).

export const CHECKOUT_EXPERIMENT = "check_checkout";
export const SHARE_CTA_EXPERIMENT = "share_report_cta";

export type ExperimentVariant = "A" | "B";

export type CheckoutCopy = {
  variant: ExperimentVariant;
  heading: string;
  ctaNote: string;
  highlight: "price" | "locked";
};

/** 점검 결제 패널 문구. A는 잠긴 항목 수 강조, B는 가격·결제 버튼 강조. */
export function checkoutCopy(variant: ExperimentVariant, priceKrw: number, lockedCount: number): CheckoutCopy {
  const price = `${priceKrw.toLocaleString("ko-KR")}원`;
  if (variant === "B") {
    return {
      variant: "B",
      heading: `${price}으로 잠긴 ${lockedCount}건을 모두 확인해요`,
      ctaNote: `결제가 확인되면 잠긴 항목 ${lockedCount}건이 바로 열리고, 리포트를 열기 전 5분 안에는 전액 환불할 수 있어요.`,
      highlight: "price",
    };
  }
  return {
    variant: "A",
    heading: `잠긴 항목 ${lockedCount}건을 모두 열어 보세요`,
    ctaNote: "결제가 확인되면 잠긴 항목이 모두 열려요. 리포트를 열기 전에는 전액 환불할 수 있어요.",
    highlight: "locked",
  };
}

export type ShareCtaCopy = { variant: ExperimentVariant; label: string; note: string };

/** 공유 확인서 아래의 '내 계약서도 무료로 점검하기' 문구. */
export function shareCtaCopy(variant: ExperimentVariant): ShareCtaCopy {
  if (variant === "B") {
    return {
      variant: "B",
      label: "내 계약서도 30초 만에 무료 점검",
      note: "성명·연락처·계좌·결제번호는 자동으로 가려요.",
    };
  }
  return {
    variant: "A",
    label: "내 계약서도 무료로 점검하기",
    note: "계약서 문구를 정해진 기준으로 대조해 위험 조항을 알려 드려요.",
  };
}

export function pickVariant(value: unknown): ExperimentVariant {
  return value === "B" ? "B" : "A";
}

/** 배정 응답이 없거나 실패했을 때도 화면이 쓸 기본값(A). */
export function variantFromAssignment(assignment: { variant?: unknown } | null | undefined): ExperimentVariant {
  return pickVariant(assignment?.variant);
}
