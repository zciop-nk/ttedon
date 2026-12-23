// E12 전화 업무 동의 관리 — /settings/phone-consents 화면의 입력 검증·표시 문구.
// 실제 전화 발신 기능은 없고, 동의와 요약 기록만 남긴다.
import type { PhoneConsent, PhoneConsentList } from "./v2-api.ts";

export const PHONE_CONSENT_MAX = {
  purpose: 200,
  summary: 1000,
  targetLabel: 80,
  revokeReason: 200,
} as const;

export type PhoneConsentForm = {
  purpose: string;
  summary: string;
  targetLabel: string;
  consentGiven: boolean;
};

export const EMPTY_PHONE_CONSENT_FORM: PhoneConsentForm = {
  purpose: "",
  summary: "",
  targetLabel: "",
  consentGiven: false,
};

/** 서버로 보내기 전에 화면에서 먼저 확인한다. 문제가 없으면 null. */
export function validatePhoneConsentForm(form: PhoneConsentForm): string | null {
  const purpose = form.purpose.trim();
  const summary = form.summary.trim();
  const target = form.targetLabel.trim();
  if (!purpose) return "전화 업무 목적을 적어 주세요.";
  if (purpose.length > PHONE_CONSENT_MAX.purpose) return `목적은 ${PHONE_CONSENT_MAX.purpose}자 이하여야 해요.`;
  if (!summary) return "전화로 확인할 내용 요약을 적어 주세요.";
  if (summary.length > PHONE_CONSENT_MAX.summary) return `요약은 ${PHONE_CONSENT_MAX.summary}자 이하여야 해요.`;
  if (target.length > PHONE_CONSENT_MAX.targetLabel) return `대상은 ${PHONE_CONSENT_MAX.targetLabel}자 이하여야 해요.`;
  if (!form.consentGiven) return "동의를 확인해 주세요. 동의 없이는 기록할 수 없어요.";
  return null;
}

export function phoneConsentPayload(form: PhoneConsentForm): {
  purpose: string;
  summary: string;
  consent_given: boolean;
  target_label: string | null;
} {
  const target = form.targetLabel.trim();
  return {
    purpose: form.purpose.trim(),
    summary: form.summary.trim(),
    consent_given: form.consentGiven === true,
    target_label: target || null,
  };
}

export function isPhoneConsentRevoked(consent: PhoneConsent): boolean {
  return Boolean(consent.revoked_at);
}

export function phoneConsentStatusLabel(consent: PhoneConsent): string {
  return isPhoneConsentRevoked(consent) ? "철회됨" : "동의함";
}

export type PhoneConsentSummary = {
  total: number;
  active: number;
  revoked: number;
  chainValid: boolean;
  chainLabel: string;
};

export function phoneConsentSummary(list: PhoneConsentList): PhoneConsentSummary {
  const revoked = list.consents.filter(isPhoneConsentRevoked).length;
  return {
    total: list.count,
    active: list.active_count ?? list.count - revoked,
    revoked: list.revoked_count ?? revoked,
    chainValid: list.audit_chain_valid === true,
    chainLabel: list.audit_chain_valid === true ? "기록이 바뀌지 않았어요" : "기록이 바뀌었는지 확인이 필요해요",
  };
}

export function shortHash(hash: string | null | undefined): string {
  if (!hash) return "—";
  return hash.length <= 12 ? hash : `${hash.slice(0, 12)}…`;
}

export function recordedAtLabel(iso: string | null | undefined): string {
  if (!iso) return "시각 모름";
  return iso.slice(0, 16).replace("T", " ");
}

export function revokeConfirmText(consent: PhoneConsent): string {
  return [
    `'${consent.purpose}' 동의를 철회할까요?`,
    "",
    "· 철회한 동의로는 전화 업무를 진행하지 않아요",
    "· 기록과 감사 로그는 그대로 남고, 철회 시각이 표시돼요",
    "· 실제 전화 발신 기능은 원래 없어요",
  ].join("\n");
}
