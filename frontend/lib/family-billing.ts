// F08-02 가족 구독 연결 버튼 게이트 — PG 미연결이면 버튼을 잠그고 사유를 보여 준다.
export type FamilyConnectGate = {
  allowed: boolean;
  payment_connected: boolean;
  payment_test_mode: boolean;
  billing_provider: string;
  missing_env: string[];
  reason_code: string;
  reason: string;
  action: string;
  note: string;
};

export type FamilySubscriptionLite = {
  subscription_id: string;
  plan_id: string;
  plan_name?: string | null;
  status: string;
  next_billing_on?: string | null;
};

/** 같은 가족에 이미 연결된 구독을 빼고, 활성 가족 구독(subscription_family)만 고른다. */
export function connectableFamilySubscriptions(
  subs: FamilySubscriptionLite[],
  connectedSubscriptionId?: string | null,
): FamilySubscriptionLite[] {
  return subs.filter(
    (s) =>
      s.plan_id === "subscription_family" &&
      s.status === "active" &&
      (!connectedSubscriptionId || s.subscription_id !== connectedSubscriptionId),
  );
}

export type FamilyConnectButtonState = {
  disabled: boolean;
  label: string;
  reason: string;
  subscriptionId: string | null;
  showUpgradeLink: boolean;
};

export function familyConnectButtonState(
  gate: FamilyConnectGate | null | undefined,
  candidates: FamilySubscriptionLite[],
): FamilyConnectButtonState {
  if (!gate) {
    return {
      disabled: true,
      label: "가족 구독 연결",
      reason: "지금은 연결 가능 여부를 확인하지 못했어요.",
      subscriptionId: null,
      showUpgradeLink: false,
    };
  }
  if (gate.reason_code === "already_connected") {
    return {
      disabled: true,
      label: "가족 구독 연결됨",
      reason: gate.reason || "이미 가족 구독이 연결돼 있어요.",
      subscriptionId: null,
      showUpgradeLink: false,
    };
  }
  if (!gate.allowed) {
    return {
      disabled: true,
      label: "가족 구독 연결",
      reason: gate.reason || "지금은 가족 구독을 연결할 수 없어요.",
      subscriptionId: null,
      showUpgradeLink: false,
    };
  }
  if (candidates.length === 0) {
    return {
      disabled: true,
      label: "가족 구독 연결",
      reason: "연결할 활성 가족 구독이 없어요. 먼저 가족 구독을 시작해 주세요.",
      subscriptionId: null,
      showUpgradeLink: true,
    };
  }
  const name = candidates[0].plan_name || "가족 구독";
  return {
    disabled: false,
    label: "가족 구독 연결",
    reason: candidates.length > 1 ? `활성 가족 구독 ${candidates.length}개 중 ${name}을 연결해요` : `${name}을 연결해요`,
    subscriptionId: candidates[0].subscription_id,
    showUpgradeLink: false,
  };
}

export function familyConnectErrorText(status: number, detail: unknown): string {
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  if (status === 503) return "실제 결제(PG)가 연결되기 전에는 가족 구독을 연결할 수 없어요.";
  return "가족 구독을 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.";
}
