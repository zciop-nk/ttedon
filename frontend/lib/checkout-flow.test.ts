import assert from "node:assert/strict";
import { test } from "node:test";
import {
  CheckoutHandoffError,
  PORTONE_SDK_URL,
  TOSS_SDK_URL,
  buildCheckoutReturnUrls,
  buildPaymentCreateBody,
  buildProviderHandoff,
  describeCheckoutError,
  handoffToProvider,
  makeIdempotencyKey,
  parsePaymentReturn,
  type BillingCheckoutSession,
} from "./checkout-flow.ts";

const consent = {
  agreed: true as const,
  wording_version: "2026-12-23.v1",
  agreed_at: "2026-12-23T03:00:00.000Z",
};

const tossSession: BillingCheckoutSession = {
  payment_id: "pay-abc123",
  provider: "toss",
  order_id: "pay-abc123",
  order_name: "단건 안심 리포트",
  amount_krw: 2900,
  currency: "KRW",
  real_pg_connected: true,
  client_fields: {
    clientKey: "test_ck_unit",
    orderId: "pay-abc123",
    orderName: "단건 안심 리포트",
    amount: { currency: "KRW", value: 2900 },
    successUrl: "https://ttedon.example/check/payment/success/chk-1",
    failUrl: "https://ttedon.example/check/payment/fail/chk-1",
    customerKey: "cust-1",
  },
};

const portoneSession: BillingCheckoutSession = {
  payment_id: "pay-abc123",
  provider: "portone",
  order_id: "pay-abc123",
  order_name: "단건 안심 리포트",
  amount_krw: 2900,
  currency: "KRW",
  real_pg_connected: true,
  client_fields: {
    storeId: "store-1",
    channelKey: "channel-1",
    paymentId: "pay-abc123",
    orderName: "단건 안심 리포트",
    totalAmount: 2900,
    currency: "KRW",
    payMethod: "CARD",
    redirectUrl: "https://ttedon.example/check/payment/success/chk-1",
  },
};

function withWindow<T>(value: unknown, fn: () => Promise<T>): Promise<T> {
  const g = globalThis as unknown as { window?: unknown };
  g.window = value;
  return fn().finally(() => {
    delete g.window;
  });
}

test("멱등키는 플랜·시각·랜덤값으로 만들고 120자 이하로 자른다", () => {
  const key = makeIdempotencyKey("report_single", 1798000000000, "a1b2-c3d4-e5f6");
  assert.match(key, /^checkout-report_single-/);
  assert.ok(key.includes("a1b2c3d4e5f6"));
  assert.ok(key.length <= 120);
  assert.equal(key, makeIdempotencyKey("report_single", 1798000000000, "a1b2-c3d4-e5f6"));
  assert.notEqual(key, makeIdempotencyKey("report_single", 1798000000000, "zzzz"));
  const long = makeIdempotencyKey("plan!!", 1, "x".repeat(100));
  assert.ok(long.length <= 120);
  assert.doesNotMatch(long, /[^a-zA-Z0-9_-]/);
});

test("결제 시도 본문에는 플랜·금액·멱등키·청약철회 동의가 함께 들어간다", () => {
  assert.deepEqual(
    buildPaymentCreateBody({
      planId: "report_single",
      amountKrw: 2900,
      consent,
      idempotencyKey: "checkout-report_single-abc",
    }),
    {
      plan_id: "report_single",
      idempotency_key: "checkout-report_single-abc",
      amount_krw: 2900,
      withdrawal_consent: consent,
    },
  );
});

test("성공·실패 복귀 주소는 checkId를 경로에 넣어 PG가 붙이는 쿼리와 겹치지 않는다", () => {
  assert.deepEqual(buildCheckoutReturnUrls("https://ttedon.example/", "chk-abc"), {
    success_url: "https://ttedon.example/check/payment/success/chk-abc",
    fail_url: "https://ttedon.example/check/payment/fail/chk-abc",
  });
  const encoded = buildCheckoutReturnUrls("https://ttedon.example", "chk a/b");
  assert.equal(encoded.success_url, "https://ttedon.example/check/payment/success/chk%20a%2Fb");
});

test("토스 성공 복귀 파라미터(paymentKey·orderId·amount)를 읽는다", () => {
  const ret = parsePaymentReturn("?paymentKey=pk_live_1&orderId=pay-1&amount=2900");
  assert.deepEqual(ret, {
    kind: "success",
    paymentId: "pay-1",
    paymentKey: "pk_live_1",
    amountKrw: 2900,
    code: null,
    message: null,
  });
});

test("포트원 성공 복귀 파라미터(paymentId)를 읽고, 금액이 없으면 null로 둔다", () => {
  const ret = parsePaymentReturn("paymentId=pay-2&txId=tx-1");
  assert.equal(ret.kind, "success");
  assert.equal(ret.paymentId, "pay-2");
  assert.equal(ret.paymentKey, null);
  assert.equal(ret.amountKrw, null);
});

test("code가 있거나 주문번호가 없으면 실패로 본다", () => {
  const cancelled = parsePaymentReturn("code=PAY_PROCESS_CANCELED&message=사용자 취소&orderId=pay-3");
  assert.equal(cancelled.kind, "fail");
  assert.equal(cancelled.code, "PAY_PROCESS_CANCELED");
  assert.equal(cancelled.message, "사용자 취소");
  assert.equal(cancelled.paymentId, "pay-3");

  assert.equal(parsePaymentReturn("").kind, "fail");
  assert.equal(parsePaymentReturn("").paymentId, null);

  const weirdAmount = parsePaymentReturn("paymentKey=pk&orderId=pay-1&amount=abc");
  assert.equal(weirdAmount.amountKrw, null);
});

test("토스 checkout 응답은 requestPayment 요청(카드·금액 객체)으로 바뀐다", () => {
  const handoff = buildProviderHandoff(tossSession);
  assert.equal(handoff.provider, "toss");
  if (handoff.provider !== "toss") return;
  assert.equal(handoff.sdkUrl, TOSS_SDK_URL);
  assert.equal(handoff.clientKey, "test_ck_unit");
  assert.deepEqual(handoff.request, {
    method: "카드",
    amount: { currency: "KRW", value: 2900 },
    orderId: "pay-abc123",
    orderName: "단건 안심 리포트",
    successUrl: "https://ttedon.example/check/payment/success/chk-1",
    failUrl: "https://ttedon.example/check/payment/fail/chk-1",
    customerKey: "cust-1",
  });

  const noCustomer = buildProviderHandoff({
    ...tossSession,
    client_fields: { ...tossSession.client_fields, customerKey: "" },
  });
  assert.equal(noCustomer.provider, "toss");
  if (noCustomer.provider === "toss") assert.equal(noCustomer.request.customerKey, "ANONYMOUS");
});

test("토스 파라미터가 비어 있으면 지어내지 않고 unsupported를 돌려준다", () => {
  const missingKey = buildProviderHandoff({
    ...tossSession,
    client_fields: { ...tossSession.client_fields, clientKey: "" },
  });
  assert.equal(missingKey.provider, "unsupported");

  const badAmount = buildProviderHandoff({
    ...tossSession,
    client_fields: { ...tossSession.client_fields, amount: { currency: "KRW", value: 0 } },
  });
  assert.equal(badAmount.provider, "unsupported");
});

test("포트원 checkout 응답은 requestPayment 요청(storeId·channelKey·redirectUrl)으로 바뀐다", () => {
  const handoff = buildProviderHandoff(portoneSession);
  assert.equal(handoff.provider, "portone");
  if (handoff.provider !== "portone") return;
  assert.equal(handoff.sdkUrl, PORTONE_SDK_URL);
  assert.deepEqual(handoff.request, {
    storeId: "store-1",
    channelKey: "channel-1",
    paymentId: "pay-abc123",
    orderName: "단건 안심 리포트",
    totalAmount: 2900,
    currency: "KRW",
    payMethod: "CARD",
    redirectUrl: "https://ttedon.example/check/payment/success/chk-1",
  });

  const noRedirect = buildProviderHandoff({
    ...portoneSession,
    client_fields: { ...portoneSession.client_fields, redirectUrl: "" },
  });
  assert.equal(noRedirect.provider, "portone");
  if (noRedirect.provider === "portone") assert.equal("redirectUrl" in noRedirect.request, false);
});

test("모르는 결제사는 unsupported다", () => {
  assert.deepEqual(buildProviderHandoff({ ...tossSession, provider: "kakaopay" }), {
    provider: "unsupported",
    reason: "지원하지 않는 결제사예요: kakaopay",
  });
});

test("handoffToProvider: unsupported·브라우저 밖 호출은 결제창을 열지 않고 실패한다", async () => {
  await assert.rejects(
    () => handoffToProvider({ provider: "unsupported", reason: "지원하지 않는 결제사예요" }),
    (e: unknown) => e instanceof CheckoutHandoffError && e.code === "provider_unsupported",
  );
  const toss = buildProviderHandoff(tossSession);
  await assert.rejects(
    () => handoffToProvider(toss, { loadScript: async () => {} }),
    (e: unknown) => e instanceof CheckoutHandoffError && e.code === "browser_required",
  );
});

test("handoffToProvider: 토스는 클라이언트 키로 결제창을 열고 성공 URL 이동을 기대한다", async () => {
  const captured: { key?: string; req?: Record<string, unknown> } = {};
  const fakeToss = (key: string) => ({
    requestPayment: async (req: Record<string, unknown>) => {
      captured.key = key;
      captured.req = req;
    },
  });
  const scripts: string[] = [];
  const result = await withWindow({ TossPayments: fakeToss }, () =>
    handoffToProvider(buildProviderHandoff(tossSession), {
      loadScript: async (src) => {
        scripts.push(src);
      },
    }),
  );
  assert.deepEqual(scripts, [TOSS_SDK_URL]);
  assert.equal(captured.key, "test_ck_unit");
  assert.equal(captured.req?.method, "카드");
  assert.deepEqual(captured.req?.amount, { currency: "KRW", value: 2900 });
  assert.deepEqual(result, { redirected: true, paymentId: null });
});

test("handoffToProvider: 토스 SDK가 없거나 스크립트를 못 불러오면 sdk_unavailable", async () => {
  await withWindow({}, async () => {
    await assert.rejects(
      () => handoffToProvider(buildProviderHandoff(tossSession), { loadScript: async () => {} }),
      (e: unknown) => e instanceof CheckoutHandoffError && e.code === "sdk_unavailable",
    );
  });
  await withWindow({ TossPayments: () => ({}) }, async () => {
    await assert.rejects(
      () => handoffToProvider(buildProviderHandoff(tossSession), { loadScript: async () => {} }),
      (e: unknown) => e instanceof CheckoutHandoffError && e.code === "sdk_unavailable",
    );
  });
  await withWindow({ TossPayments: () => ({ requestPayment: async () => {} }) }, async () => {
    await assert.rejects(
      () =>
        handoffToProvider(buildProviderHandoff(tossSession), {
          loadScript: async () => {
            throw new CheckoutHandoffError("sdk_unavailable", "결제창 스크립트를 불러오지 못했어요");
          },
        }),
      (e: unknown) => e instanceof CheckoutHandoffError && e.code === "sdk_unavailable",
    );
  });
});

test("handoffToProvider: 포트원 실패 응답은 payment_not_completed로, 성공은 paymentId와 함께 돌아온다", async () => {
  const failSdk = {
    requestPayment: async () => ({ code: "PAYMENT_CANCELLED", message: "결제 취소" }),
  };
  await withWindow({ PortOne: failSdk }, async () => {
    await assert.rejects(
      () => handoffToProvider(buildProviderHandoff(portoneSession), { loadScript: async () => {} }),
      (e: unknown) =>
        e instanceof CheckoutHandoffError &&
        e.code === "payment_not_completed" &&
        e.message === "결제 취소",
    );
  });

  const okSdk = { requestPayment: async () => ({ paymentId: "pay-abc123" }) };
  const redirected = await withWindow({ PortOne: okSdk }, () =>
    handoffToProvider(buildProviderHandoff(portoneSession), { loadScript: async () => {} }),
  );
  assert.deepEqual(redirected, { redirected: true, paymentId: "pay-abc123" });

  const noRedirect = buildProviderHandoff({
    ...portoneSession,
    client_fields: { ...portoneSession.client_fields, redirectUrl: "" },
  });
  const inline = await withWindow({ PortOne: okSdk }, () =>
    handoffToProvider(noRedirect, { loadScript: async () => {} }),
  );
  assert.deepEqual(inline, { redirected: false, paymentId: "pay-abc123" });

  await withWindow({}, async () => {
    await assert.rejects(
      () => handoffToProvider(buildProviderHandoff(portoneSession), { loadScript: async () => {} }),
      (e: unknown) => e instanceof CheckoutHandoffError && e.code === "sdk_unavailable",
    );
  });
});

test("결제 단계 오류 코드는 화면 문구와 재시도 가능 여부로 바뀐다", () => {
  const notReady = describeCheckoutError({ code: "payment_provider_not_configured" });
  assert.equal(notReady.title, "결제가 아직 연결되지 않았어요");
  assert.match(notReady.detail, /돈이 빠지지 않았어요/);
  assert.equal(notReady.retryable, false);

  const consent = describeCheckoutError({ code: "withdrawal_consent_required" });
  assert.match(consent.title, /청약철회/);
  assert.equal(consent.retryable, true);

  const sdk = describeCheckoutError({ code: "sdk_unavailable", detail: "결제창 스크립트를 불러오지 못했어요" });
  assert.equal(sdk.detail, "결제창 스크립트를 불러오지 못했어요");
  assert.equal(sdk.retryable, true);

  const refunded = describeCheckoutError({ code: "payment_refunded" });
  assert.equal(refunded.retryable, false);

  const unknown = describeCheckoutError({ code: "something_new", detail: "잠시 뒤 다시 시도해 주세요" });
  assert.equal(unknown.code, "something_new");
  assert.equal(unknown.title, "결제를 진행하지 못했어요");
  assert.equal(unknown.detail, "잠시 뒤 다시 시도해 주세요");
  assert.equal(unknown.retryable, true);

  const empty = describeCheckoutError({});
  assert.equal(empty.code, "unknown");
  assert.match(empty.detail, /돈이 빠지지 않았어요/);
});
