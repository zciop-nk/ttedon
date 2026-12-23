import assert from "node:assert/strict";
import { test } from "node:test";
import {
  BUSINESS_INFO_FIELDS,
  CHECKOUT_PLANS,
  PAYMENT_WIRING_READY,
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

test("동의하고 연결돼 있어도 이 초안은 결제를 제출하지 않는다 (가짜 결제 성공 금지)", () => {
  assert.equal(PAYMENT_WIRING_READY, false);
  const connected = checkoutViewState({ paymentConnected: true, withdrawalAgreed: true });
  assert.equal(connected.canSubmit, false);
  assert.equal(connected.phase, "wiring_pending");
  assert.doesNotMatch(connected.noticeTitle, /완료/);
  const notAgreed = checkoutViewState({ paymentConnected: true, withdrawalAgreed: false });
  assert.equal(notAgreed.canSubmit, false);
  assert.equal(notAgreed.agreementRequired, true);
});

test("사업자 정보 자리표시자는 모두 미입력(null) 상태다", () => {
  assert.deepEqual(
    BUSINESS_INFO_FIELDS.map((f) => f.label),
    ["상호", "대표자", "사업자등록번호", "통신판매업 신고번호", "주소", "연락처"],
  );
  assert.ok(BUSINESS_INFO_FIELDS.every((f) => f.value === null));
});
