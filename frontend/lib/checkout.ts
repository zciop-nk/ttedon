/**
 * /check 유료 결제 — 단건 '안심 양도 리포트' 플랜·청약철회 동의·결제 버튼 상태.
 *
 * - 플랜 가격(2,900 / 3,900 / 4,900원)은 백엔드 플랜 카탈로그(app/billing/service.py)의 가설 가격과 같다.
 * - 실제 결제는 백엔드 PG 어댑터(BILLING_PROVIDER=toss|portone)가 키까지 채워진 뒤에만 진행한다.
 *   서버가 알려 주는 unlock.payment_connected=false(키 미설정)면 버튼을 비활성화하고 이유를 안내한다
 *   (결제 요청을 보내지 않으므로 돈이 빠지지 않는다).
 * - 청약철회 제한 고지 동의는 필수다. 문구와 버전은 백엔드 WITHDRAWAL_CONSENT_WORDING/VERSION 과
 *   글자까지 같아야 하며, 다르면 서버가 422 invalid_consent_version 으로 거절한다.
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

// 결제 흐름 코드(POST payments → checkout → PG SDK → confirm → unlock)가 붙어 있다.
export const PAYMENT_WIRING_READY = true;

// 청약철회 제한 고지 — 백엔드 app/billing/service.py 의 WITHDRAWAL_CONSENT_VERSION / _WORDING 과 같은 값.
export const WITHDRAWAL_CONSENT_VERSION = "2026-12-23.v1";
export const WITHDRAWAL_CONSENT_WORDING =
  "나는 이 상품이 결제 즉시 제공이 시작되는 디지털 콘텐츠이며, 콘텐츠를 열람한 경우 청약철회가 제한된다는 사실을 확인했습니다. (전자상거래 등에서의 소비자보호에 관한 법률 제17조 제2항 제5호)";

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

export type WithdrawalConsentRecord = {
  agreed: true;
  wording_version: string;
  agreed_at: string;
};

/**
 * 청약철회 제한 고지 동의를 서버로 보낼 값으로 만든다. 동의하지 않았으면 null.
 * 시각은 브라우저 시계(ISO 8601)를 참고값으로 보내고, 서버가 쓴 시각(withdrawn_consent_at)이 기준이 된다.
 */
export function buildWithdrawalConsent(input: {
  agreed: boolean;
  now: Date;
  version?: string;
}): WithdrawalConsentRecord | null {
  if (!input.agreed) return null;
  return {
    agreed: true,
    wording_version: input.version ?? WITHDRAWAL_CONSENT_VERSION,
    agreed_at: input.now.toISOString(),
  };
}

export type CheckoutViewState = {
  phase: "review_pending" | "consent_required" | "ready";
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
  if (!input.withdrawalAgreed) {
    return {
      phase: "consent_required",
      canSubmit: false,
      agreementRequired: true,
      badgeText: "동의 필요",
      noticeTitle: "청약철회 안내에 동의해 주세요",
      noticeDetail:
        "위 청약철회 안내를 확인하고 체크해야 결제를 진행할 수 있어요. 동의하지 않으면 결제 버튼이 열리지 않아요.",
      buttonLabel: "청약철회 동의 후 결제하기",
      helperText:
        "리포트는 결제를 확인하는 즉시 화면에서 열리는 디지털 콘텐츠예요. 결제 전에는 돈이 빠지지 않아요.",
    };
  }
  return {
    phase: "ready",
    canSubmit: PAYMENT_WIRING_READY,
    agreementRequired: false,
    badgeText: "결제 가능",
    noticeTitle: "결제할 준비가 됐어요",
    noticeDetail:
      "결제 버튼을 누르면 선택한 리포트의 결제창이 열려요. 결제를 마쳐야 잠긴 항목이 열리고, 결제 전에는 돈이 빠지지 않아요.",
    buttonLabel: "결제하기",
    helperText:
      "결제창을 닫거나 결제에 실패하면 돈이 빠지지 않고 잠긴 항목은 그대로 남아요. 다시 시도할 수 있어요.",
  };
}
