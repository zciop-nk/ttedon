/**
 * /check 유료 결제 초안 — 단건 '안심 양도 리포트' 플랜·청약철회 동의·비활성 결제 상태.
 *
 * - 플랜 가격(2,900 / 3,900 / 4,900원)은 백엔드 플랜 카탈로그(app/billing/service.py)의 가설 가격과 같다.
 * - 실제 결제(PG) 호출은 아직 연결하지 않는다(PAYMENT_WIRING_READY=false). 버튼은 항상 비활성이고
 *   가짜 결제 성공을 표시하지 않는다.
 * - 백엔드 unlock.payment_connected=false이면 '결제 심사 준비 중 (테스트/예정)'으로 안내한다.
 */

export type CheckoutPlanId = "report_single" | "seller_verified_link" | "transfer_package";

export type CheckoutPlan = {
  plan_id: CheckoutPlanId;
  name: string;
  price_krw: number;
  summary: string;
  includes: readonly string[];
};

export const CHECKOUT_PLANS: readonly CheckoutPlan[] = [
  {
    plan_id: "report_single",
    name: "단건 안심 리포트",
    price_krw: 2900,
    summary: "잠긴 점검 항목 전체와 PDF 저장",
    includes: ["잠금 해제된 전체 결과", "양도비·위약금 계산표", "PDF 저장"],
  },
  {
    plan_id: "seller_verified_link",
    name: "판매자 인증 링크",
    price_krw: 3900,
    summary: "양도 확인용 공개 링크",
    includes: ["떼돈 확인됨 공개 링크", "개인정보 자동 마스킹"],
  },
  {
    plan_id: "transfer_package",
    name: "양도 패키지",
    price_krw: 4900,
    summary: "리포트 + 인증 링크 + 명의 변경 체크리스트",
    includes: ["단건 리포트", "인증 링크", "명의 변경·입금 확인 체크리스트"],
  },
];

// 실제 PG 결제 호출 코드가 붙기 전까지 false — 이 화면에서는 어떤 경우에도 결제를 제출하지 않는다.
export const PAYMENT_WIRING_READY = false;

// 사업자 정보는 아직 입력되지 않았다. 정식 결제 전에 실제 값으로 채우고 이 자리에 고지한다.
export const BUSINESS_INFO_FIELDS = [
  { key: "company_name", label: "상호", value: null },
  { key: "representative", label: "대표자", value: null },
  { key: "business_number", label: "사업자등록번호", value: null },
  { key: "mail_order_number", label: "통신판매업 신고번호", value: null },
  { key: "address", label: "주소", value: null },
  { key: "contact", label: "연락처", value: null },
] as const;

export function findCheckoutPlan(planId: CheckoutPlanId): CheckoutPlan {
  return CHECKOUT_PLANS.find((p) => p.plan_id === planId) ?? CHECKOUT_PLANS[0];
}

export function initialCheckoutPlanId(priceKrw: number): CheckoutPlanId {
  const match = CHECKOUT_PLANS.find((p) => p.price_krw === priceKrw);
  return match ? match.plan_id : "report_single";
}

export type CheckoutViewState = {
  phase: "review_pending" | "wiring_pending";
  canSubmit: boolean;
  agreementRequired: boolean;
  badgeText: string;
  noticeTitle: string;
  noticeDetail: string;
  buttonLabel: string;
  helperText: string;
};

export function checkoutViewState(input: {
  paymentConnected: boolean;
  withdrawalAgreed: boolean;
}): CheckoutViewState {
  const agreementRequired = !input.withdrawalAgreed;
  const canSubmit = input.paymentConnected && input.withdrawalAgreed && PAYMENT_WIRING_READY;
  if (!input.paymentConnected) {
    return {
      phase: "review_pending",
      canSubmit: false,
      agreementRequired,
      badgeText: "결제 심사 준비 중",
      noticeTitle: "결제 심사 준비 중 (테스트/예정)",
      noticeDetail:
        "지금은 결제를 받지 않아요. 결제 버튼을 눌러도 결제 요청을 보내지 않고 돈이 빠지지 않아요.",
      buttonLabel: "결제 심사 준비 중 (테스트/예정)",
      helperText:
        "정식 결제 연동과 심사가 끝나기 전까지 결제는 진행되지 않고, 잠긴 항목은 그대로 잠겨 있어요.",
    };
  }
  return {
    phase: "wiring_pending",
    canSubmit,
    agreementRequired,
    badgeText: "결제 화면 연동 전",
    noticeTitle: "결제 화면 연동 전이라 아직 결제할 수 없어요",
    noticeDetail:
      "결제가 연결되어 있어도 이 초안 화면은 결제 요청을 보내지 않아요. 결제 성공으로 표시하지 않아요.",
    buttonLabel: "결제 화면 연동 준비 중",
    helperText: "실제 결제 화면이 붙기 전까지는 어떤 경우에도 결제 완료로 처리하지 않아요.",
  };
}
