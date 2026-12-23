import assert from "node:assert/strict";
import { test } from "node:test";
import {
  EMPTY_PHONE_CONSENT_FORM,
  isPhoneConsentRevoked,
  phoneConsentPayload,
  phoneConsentStatusLabel,
  phoneConsentSummary,
  recordedAtLabel,
  revokeConfirmText,
  shortHash,
  validatePhoneConsentForm,
} from "./phone-consents.ts";
import type { PhoneConsent, PhoneConsentList } from "./v2-api.ts";

const active: PhoneConsent = {
  consent_id: "pc-1",
  seq: 1,
  purpose: "센터 환불 확인",
  target_label: "A필라테스 연남점",
  summary: "환불 일정과 위약금 문의",
  consent_given: true,
  consent_version: "phone-consent-v1",
  recorded_at: "2026-12-23T20:11:00+09:00",
  call_placed: false,
  audit: { event: "phone_consent_recorded", seq: 1, at: "2026-12-23T20:11:00+09:00", prev_hash: "0".repeat(64), hash: "a".repeat(64) },
  note: "동의와 요약만 기록했어요",
  status: "active",
  revoked_at: null,
  revocation_reason: null,
};

const revoked: PhoneConsent = {
  ...active,
  consent_id: "pc-2",
  seq: 2,
  status: "revoked",
  revoked_at: "2026-12-23T20:15:00+09:00",
  revocation_reason: "직접 진행",
};

test("동의 등록 폼은 목적·요약·동의 확인을 모두 요구한다", () => {
  assert.match(validatePhoneConsentForm(EMPTY_PHONE_CONSENT_FORM) ?? "", /목적/);
  assert.match(validatePhoneConsentForm({ ...EMPTY_PHONE_CONSENT_FORM, purpose: "환불 확인" }) ?? "", /요약/);
  assert.match(
    validatePhoneConsentForm({ purpose: "환불 확인", summary: "일정 문의", targetLabel: "", consentGiven: false }) ?? "",
    /동의/,
  );
  assert.equal(
    validatePhoneConsentForm({ purpose: "환불 확인", summary: "일정 문의", targetLabel: "A점", consentGiven: true }),
    null,
  );
  assert.match(
    validatePhoneConsentForm({ purpose: "가".repeat(201), summary: "요약", targetLabel: "", consentGiven: true }) ?? "",
    /200자/,
  );
});

test("전송 본문은 앞뒤 공백을 지우고 빈 대상은 null로 보낸다", () => {
  assert.deepEqual(
    phoneConsentPayload({ purpose: "  카드사 문의 ", summary: " 할부 확인 ", targetLabel: "  ", consentGiven: true }),
    { purpose: "카드사 문의", summary: "할부 확인", consent_given: true, target_label: null },
  );
  assert.deepEqual(
    phoneConsentPayload({ purpose: "환불", summary: "문의", targetLabel: " A점 ", consentGiven: true }),
    { purpose: "환불", summary: "문의", consent_given: true, target_label: "A점" },
  );
});

test("철회 여부와 상태 문구는 revoked_at을 기준으로 한다", () => {
  assert.equal(isPhoneConsentRevoked(active), false);
  assert.equal(isPhoneConsentRevoked(revoked), true);
  assert.equal(phoneConsentStatusLabel(active), "동의함");
  assert.equal(phoneConsentStatusLabel(revoked), "철회됨");
  assert.match(revokeConfirmText(active), /동의를 철회할까요/);
  assert.match(revokeConfirmText(active), /실제 전화 발신 기능은 원래 없어요/);
});

test("목록 요약은 활성·철회 건수와 감사 체인 상태를 보여 준다", () => {
  const list: PhoneConsentList = {
    count: 2,
    active_count: 1,
    revoked_count: 1,
    audit_chain_valid: true,
    head_hash: "b".repeat(64),
    consents: [active, revoked],
    note: "실제 전화 발신 기록은 없어요",
  };
  const s = phoneConsentSummary(list);
  assert.equal(s.total, 2);
  assert.equal(s.active, 1);
  assert.equal(s.revoked, 1);
  assert.equal(s.chainValid, true);
  assert.equal(s.chainLabel, "기록이 바뀌지 않았어요");
  const broken = phoneConsentSummary({ ...list, audit_chain_valid: false });
  assert.equal(broken.chainValid, false);
  assert.equal(broken.chainLabel, "기록이 바뀌었는지 확인이 필요해요");
});

test("해시와 시각 표기는 짧게 보여 준다", () => {
  assert.equal(shortHash("a".repeat(64)), `${"a".repeat(12)}…`);
  assert.equal(shortHash(null), "—");
  assert.equal(shortHash("abc"), "abc");
  assert.equal(recordedAtLabel("2026-12-23T20:11:00+09:00"), "2026-12-23 20:11");
  assert.equal(recordedAtLabel(null), "시각 모름");
});
