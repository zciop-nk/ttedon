import assert from "node:assert/strict";
import { test } from "node:test";
import {
  BUSINESS_INFO_FIELDS,
  CHECKOUT_PLANS,
  PAYMENT_WIRING_READY,
  WITHDRAWAL_CONSENT_VERSION,
  WITHDRAWAL_CONSENT_WORDING,
  buildWithdrawalConsent,
  checkoutViewState,
  findCheckoutPlan,
  initialCheckoutPlanId,
} from "./checkout.ts";

test("안심 양도 리포트 플랜은 2,900 / 3,900 / 4,900원 세 가지다", () => {
  assert.deepEqual(
    CHECKOUT_PLANS.map((p) => [p.plan_id, p.price_krw]),
    [
      ["report_single", 2900],
      ["seller_verified_link", 3900],
      ["transfer_package", 4900],
    ],
  );
});

test("백엔드가 알려 준 가격과 같은 플랜을 처음 선택하고, 모르는 가격이면 단건 리포트를 고른다", () => {
  assert.equal(initialCheckoutPlanId(2900), "report_single");
  assert.equal(initialCheckoutPlanId(3900), "seller_verified_link");
  assert.equal(initialCheckoutPlanId(4900), "transfer_package");
  assert.equal(initialCheckoutPlanId(0), "report_single");
  assert.equal(initialCheckoutPlanId(99999), "report_single");
  assert.equal(findCheckoutPlan("transfer_package").price_krw, 4900);
});

test("청약철회 고지 문구·버전은 백엔드 WITHDRAWAL_CONSENT_* 와 글자까지 같아야 한다", () => {
  assert.equal(WITHDRAWAL_CONSENT_VERSION, "2026-12-23.v1");
  assert.equal(
    WITHDRAWAL_CONSENT_WORDING,
    "나는 이 상품이 결제 즉시 제공이 시작되는 디지털 콘텐츠이며, 콘텐츠를 열람한 경우 청약철회가 제한된다는 사실을 확인했습니다. (전자상거래 등에서의 소비자보호에 관한 법률 제17조 제2항 제5호)",
  );
});

test("동의를 체크하지 않으면 서버로 보낼 동의 값이 없다", () => {
  assert.equal(buildWithdrawalConsent({ agreed: false, now: new Date("2026-12-23T03:00:00Z") }), null);
  const consent = buildWithdrawalConsent({ agreed: true, now: new Date("2026-12-23T03:00:00Z") });
  assert.deepEqual(consent, {
    agreed: true,
    wording_version: WITHDRAWAL_CONSENT_VERSION,
    agreed_at: "2026-12-23T03:00:00.000Z",
  });
});

test("payment_connected=false면 결제 심사 준비 중(테스트/예정) 안내이고 결제를 제출하지 않는다", () => {
  const before = checkoutViewState({ paymentConnected: false, withdrawalAgreed: false });
  assert.equal(before.phase, "review_pending");
  assert.equal(before.canSubmit, false);
  assert.equal(before.agreementRequired, true);
  assert.match(before.buttonLabel, /결제 심사 준비 중 \(테스트\/예정\)/);
  assert.match(before.noticeTitle, /결제 심사 준비 중 \(테스트\/예정\)/);

  const agreed = checkoutViewState({ paymentConnected: false, withdrawalAgreed: true });
  assert.equal(agreed.canSubmit, false);
  assert.equal(agreed.agreementRequired, false);
  assert.match(agreed.noticeDetail, /돈이 빠지지 않아요/);
});

test("PG가 연결됐어도 청약철회 동의 체크가 없으면 결제 버튼이 열리지 않는다", () => {
  const notAgreed = checkoutViewState({ paymentConnected: true, withdrawalAgreed: false });
  assert.equal(notAgreed.phase, "consent_required");
  assert.equal(notAgreed.canSubmit, false);
  assert.equal(notAgreed.agreementRequired, true);
  assert.match(notAgreed.noticeTitle, /청약철회/);
  assert.equal(notAgreed.buttonLabel, "청약철회 동의 후 결제하기");
});

test("PG 연결 + 동의 체크면 결제를 제출할 수 있다 (실제 결제창 흐름)", () => {
  assert.equal(PAYMENT_WIRING_READY, true);
  const ready = checkoutViewState({ paymentConnected: true, withdrawalAgreed: true });
  assert.equal(ready.phase, "ready");
  assert.equal(ready.canSubmit, true);
  assert.equal(ready.agreementRequired, false);
  assert.equal(ready.buttonLabel, "결제하기");
  assert.doesNotMatch(ready.noticeTitle, /완료/);
  assert.match(ready.noticeDetail, /결제 전에는 돈이 빠지지 않아요/);
});

test("사업자 정보 자리표시자는 모두 미입력(null) 상태다", () => {
  assert.deepEqual(
    BUSINESS_INFO_FIELDS.map((f) => f.label),
    ["상호", "대표자", "사업자등록번호", "통신판매업 신고번호", "주소", "연락처"],
  );
  assert.ok(BUSINESS_INFO_FIELDS.every((f) => f.value === null));
});
