/**
 * /check ↔ PG 결제 흐름의 순수 계산 + 결제창(SDK) 핸드오프.
 *
 * 흐름
 *  1. POST /api/billing/payments                     (청약철회 동의 메타 포함, 멱등키)
 *  2. POST /api/billing/payments/{id}/checkout       (저장된 주문 금액·브라우저 결제창 파라미터)
 *  3. PG SDK requestPayment → 성공/실패 URL로 돌아옴
 *  4. /check/payment/success/[checkId] → POST .../confirm → POST /api/check/{id}/unlock
 *
 * 이 파일의 대부분은 네트워크·브라우저 없이 테스트한다. PG SDK 호출은 ``handoffToProvider`` 하나뿐이며
 * 서버가 실제 PG 연결(payment_connected=true)이라고 알려 준 뒤에만 불린다.
 */
import { WITHDRAWAL_CONSENT_VERSION, type WithdrawalConsentRecord } from "./checkout.ts";

/** 백엔드 POST /api/billing/payments 응답 중 화면이 쓰는 값. */
export type BillingPaymentCreated = {
  payment_id: string;
  plan_id: string;
  amount_krw: number;
  status: string;
  test_mode: boolean;
  real_payment: boolean;
  pg_provider: string | null;
  withdrawn_consent_at: string | null;
  withdrawal_consent_version: string | null;
  idempotent_replay: boolean;
};

/** 백엔드 POST /api/billing/payments/{id}/checkout 응답. 시크릿 키는 오지 않는다. */
export type BillingCheckoutSession = {
  payment_id: string;
  provider: string;
  order_id: string;
  order_name: string;
  amount_krw: number;
  currency: string;
  client_fields: Record<string, unknown>;
  real_pg_connected: boolean;
};

export type PaymentCreateBody = {
  plan_id: string;
  idempotency_key: string;
  amount_krw: number;
  withdrawal_consent: WithdrawalConsentRecord;
};

export function makeIdempotencyKey(planId: string, nowMs: number, randomPart: string): string {
  const clean = randomPart.replace(/[^a-zA-Z0-9]/g, "").slice(0, 24) || "x";
  const safePlan = planId.replace(/[^a-zA-Z0-9_]/g, "").slice(0, 24) || "plan";
  return `checkout-${safePlan}-${nowMs.toString(36)}-${clean}`.slice(0, 120);
}

export function buildPaymentCreateBody(input: {
  planId: string;
  amountKrw: number;
  consent: WithdrawalConsentRecord;
  idempotencyKey: string;
}): PaymentCreateBody {
  return {
    plan_id: input.planId,
    idempotency_key: input.idempotencyKey,
    amount_krw: input.amountKrw,
    withdrawal_consent: input.consent,
  };
}

/** 돌아올 주소. checkId는 쿼리가 아니라 경로 조각으로 둔다(PG가 쿼리를 붙여도 깨지지 않게). */
export function buildCheckoutReturnUrls(
  origin: string,
  checkId: string,
): { success_url: string; fail_url: string } {
  const base = origin.replace(/\/+$/, "");
  const id = encodeURIComponent(checkId);
  return {
    success_url: `${base}/check/payment/success/${id}`,
    fail_url: `${base}/check/payment/fail/${id}`,
  };
}

export type PaymentReturn = {
  kind: "success" | "fail";
  paymentId: string | null;
  paymentKey: string | null;
  amountKrw: number | null;
  code: string | null;
  message: string | null;
};

function clean(value: string | null | undefined): string | null {
  const v = (value ?? "").trim();
  return v ? v : null;
}

/**
 * PG가 성공/실패 URL 뒤에 붙여 준 값을 읽는다.
 * - 토스: 성공 paymentKey·orderId·amount / 실패 code·message·orderId
 * - 포트원: 성공 paymentId·txId / 실패 code·message·paymentId
 * code가 있거나 주문번호가 없으면 실패로 본다.
 */
export function parsePaymentReturn(search: string): PaymentReturn {
  const q = new URLSearchParams(search);
  const code = clean(q.get("code"));
  const paymentId = clean(q.get("paymentId")) ?? clean(q.get("orderId"));
  const paymentKey = clean(q.get("paymentKey"));
  const rawAmount = clean(q.get("amount"));
  const amountNum = rawAmount !== null && /^\d+$/.test(rawAmount) ? Number(rawAmount) : null;
  const kind: PaymentReturn["kind"] = !code && paymentId ? "success" : "fail";
  return {
    kind,
    paymentId,
    paymentKey,
    amountKrw: amountNum,
    code,
    message: clean(q.get("message")),
  };
}

export const TOSS_SDK_URL = "https://js.tosspayments.com/v2/standard";
export const PORTONE_SDK_URL = "https://cdn.portone.io/v2/browser-sdk.js";

type Scalar = string | number | boolean | undefined | null | { currency: string; value: number };

export type TossHandoff = {
  provider: "toss";
  sdkUrl: string;
  clientKey: string;
  request: Record<string, Scalar> & {
    method: string;
    amount: { currency: string; value: number };
    orderId: string;
    orderName: string;
    successUrl: string;
    failUrl: string;
  };
};

export type PortOneHandoff = {
  provider: "portone";
  sdkUrl: string;
  request: Record<string, Scalar>;
};

export type UnsupportedHandoff = { provider: "unsupported"; reason: string };

export type ProviderHandoff = TossHandoff | PortOneHandoff | UnsupportedHandoff;

function text(v: unknown): string {
  return typeof v === "string" ? v.trim() : "";
}

function positiveInt(v: unknown): number | null {
  return typeof v === "number" && Number.isInteger(v) && v > 0 ? v : null;
}

function amountObject(v: unknown): { currency: string; value: number } | null {
  if (typeof v !== "object" || v === null) return null;
  const obj = v as { currency?: unknown; value?: unknown };
  const value = positiveInt(obj.value);
  const currency = text(obj.currency) || "KRW";
  return value === null ? null : { currency, value };
}

/**
 * checkout 응답(client_fields)을 PG 브라우저 SDK의 requestPayment 요청으로 바꾼다.
 * 값이 빠졌으면 지어내지 않고 unsupported 사유를 돌려준다.
 */
export function buildProviderHandoff(session: BillingCheckoutSession): ProviderHandoff {
  const f = session.client_fields ?? {};
  const provider = text(session.provider).toLowerCase();
  if (provider === "toss") {
    const clientKey = text(f.clientKey);
    const amount = amountObject(f.amount);
    const orderId = text(f.orderId);
    const orderName = text(f.orderName);
    const successUrl = text(f.successUrl);
    const failUrl = text(f.failUrl);
    if (!clientKey || !amount || !orderId || !orderName || !successUrl || !failUrl) {
      return { provider: "unsupported", reason: "토스 결제창 파라미터가 비어 있어요" };
    }
    return {
      provider: "toss",
      sdkUrl: TOSS_SDK_URL,
      clientKey,
      request: {
        method: "카드",
        amount,
        orderId,
        orderName,
        successUrl,
        failUrl,
        customerKey: text(f.customerKey) || "ANONYMOUS",
      },
    };
  }
  if (provider === "portone") {
    const storeId = text(f.storeId);
    const channelKey = text(f.channelKey);
    const paymentId = text(f.paymentId);
    const orderName = text(f.orderName);
    const totalAmount = positiveInt(f.totalAmount);
    if (!storeId || !channelKey || !paymentId || !orderName || totalAmount === null) {
      return { provider: "unsupported", reason: "포트원 결제창 파라미터가 비어 있어요" };
    }
    const request: Record<string, Scalar> = {
      storeId,
      channelKey,
      paymentId,
      orderName,
      totalAmount,
      currency: text(f.currency) || "KRW",
      payMethod: text(f.payMethod) || "CARD",
    };
    const redirectUrl = text(f.redirectUrl);
    if (redirectUrl) request.redirectUrl = redirectUrl;
    return { provider: "portone", sdkUrl: PORTONE_SDK_URL, request };
  }
  return { provider: "unsupported", reason: `지원하지 않는 결제사예요: ${provider || "(없음)"}` };
}

export class CheckoutHandoffError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.name = "CheckoutHandoffError";
    this.code = code;
  }
}

export type HandoffResult = { redirected: boolean; paymentId: string | null };

type TossSdk = (clientKey: string) => {
  requestPayment: (request: Record<string, unknown>) => Promise<unknown>;
};
type PortOneSdk = {
  requestPayment: (
    request: Record<string, unknown>,
  ) => Promise<{ code?: string; message?: string; paymentId?: string } | undefined>;
};

type SdkWindow = { TossPayments?: unknown; PortOne?: unknown };

function browserWindow(): SdkWindow | null {
  if (typeof window === "undefined") return null;
  return window as unknown as SdkWindow;
}

function defaultLoadScript(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    if (typeof document === "undefined") {
      reject(new CheckoutHandoffError("browser_required", "결제창은 브라우저에서만 열 수 있어요"));
      return;
    }
    const existing = document.querySelector(`script[data-ttedon-sdk="${src}"]`);
    if (existing) {
      resolve();
      return;
    }
    const el = document.createElement("script");
    el.src = src;
    el.async = true;
    el.dataset.ttedonSdk = src;
    el.onload = () => resolve();
    el.onerror = () => {
      el.remove();
      reject(new CheckoutHandoffError("sdk_unavailable", "결제창 스크립트를 불러오지 못했어요"));
    };
    document.head.appendChild(el);
  });
}

/**
 * PG 결제창을 연다. 토스는 성공/실패 URL로 브라우저가 이동하고, 포트원은 redirectUrl이 있으면
 * 이동한다. 결과가 돌아오면 브라우저 이동을 직접 확인할 수 있게 paymentId를 돌려준다.
 * SDK가 없거나 거절하면 CheckoutHandoffError(절대 성공처럼 처리하지 않는다).
 */
export async function handoffToProvider(
  handoff: ProviderHandoff,
  deps: { loadScript?: (src: string) => Promise<void> } = {},
): Promise<HandoffResult> {
  if (handoff.provider === "unsupported") {
    throw new CheckoutHandoffError("provider_unsupported", handoff.reason);
  }
  const win = browserWindow();
  if (win === null) {
    throw new CheckoutHandoffError("browser_required", "결제창은 브라우저에서만 열 수 있어요");
  }
  const loadScript = deps.loadScript ?? defaultLoadScript;
  try {
    await loadScript(handoff.sdkUrl);
  } catch (e) {
    if (e instanceof CheckoutHandoffError) throw e;
    throw new CheckoutHandoffError("sdk_unavailable", "결제창 스크립트를 불러오지 못했어요");
  }
  if (handoff.provider === "toss") {
    if (typeof win.TossPayments !== "function") {
      throw new CheckoutHandoffError("sdk_unavailable", "토스 결제창을 불러오지 못했어요");
    }
    const factory = win.TossPayments as TossSdk;
    const toss = factory(handoff.clientKey);
    if (!toss || typeof toss.requestPayment !== "function") {
      throw new CheckoutHandoffError("sdk_unavailable", "토스 결제창을 열지 못했어요");
    }
    await toss.requestPayment(handoff.request);
    return { redirected: true, paymentId: null };
  }
  const portone = win.PortOne as PortOneSdk | undefined;
  if (!portone || typeof portone.requestPayment !== "function") {
    throw new CheckoutHandoffError("sdk_unavailable", "포트원 결제창을 불러오지 못했어요");
  }
  const response = await portone.requestPayment(handoff.request);
  if (response && typeof response.code === "string" && response.code) {
    throw new CheckoutHandoffError(
      "payment_not_completed",
      response.message || "결제가 취소되었거나 실패했어요",
    );
  }
  const paymentId = text(response?.paymentId) || null;
  return { redirected: Boolean(handoff.request.redirectUrl), paymentId };
}

/** 결제 단계 오류를 화면 문구로 바꾼다. 코드는 서버(V2ApiError)나 핸드오프 오류 둘 다 받는다. */
export type CheckoutErrorInfo = {
  code: string;
  title: string;
  detail: string;
  retryable: boolean;
};

const CHECKOUT_ERROR_TEXT: Record<string, { title: string; detail: string; retryable: boolean }> = {
  payment_provider_not_configured: {
    title: "결제가 아직 연결되지 않았어요",
    detail: "결제사 키가 설정되지 않아 결제창을 열 수 없어요. 돈이 빠지지 않았어요.",
    retryable: false,
  },
  payment_not_configured: {
    title: "결제가 아직 연결되지 않았어요",
    detail: "지금은 결제를 받지 않아요. 돈이 빠지지 않았어요.",
    retryable: false,
  },
  withdrawal_consent_required: {
    title: "청약철회 안내에 동의해 주세요",
    detail: "동의 체크 없이는 결제를 진행할 수 없어요.",
    retryable: true,
  },
  invalid_consent_version: {
    title: "청약철회 안내가 바뀌었어요",
    detail: "화면을 새로고침한 뒤 안내를 다시 확인해 주세요.",
    retryable: false,
  },
  amount_mismatch: {
    title: "결제 금액이 플랜 가격과 달라요",
    detail: "화면을 새로고침한 뒤 다시 시도해 주세요. 돈이 빠지지 않았어요.",
    retryable: true,
  },
  payment_pending: {
    title: "결제가 아직 확인되지 않았어요",
    detail: "결제를 마친 뒤 다시 확인해 주세요.",
    retryable: true,
  },
  not_real_payment: {
    title: "결제 승인이 확인되지 않았어요",
    detail: "결제사 승인을 확인할 수 있는 결제만 잠금을 열 수 있어요.",
    retryable: false,
  },
  payment_refunded: {
    title: "환불된 결제로는 열 수 없어요",
    detail: "환불이 확인된 결제는 잠긴 항목을 열 수 없어요.",
    retryable: false,
  },
  provider_unsupported: {
    title: "이 결제사는 아직 열 수 없어요",
    detail: "결제 설정을 확인해 주세요. 돈이 빠지지 않았어요.",
    retryable: false,
  },
  sdk_unavailable: {
    title: "결제창을 불러오지 못했어요",
    detail: "인터넷 연결을 확인하고 다시 시도해 주세요. 돈이 빠지지 않았어요.",
    retryable: true,
  },
  payment_not_completed: {
    title: "결제가 취소되었거나 실패했어요",
    detail: "다시 시도해 주세요. 돈이 빠지지 않았어요.",
    retryable: true,
  },
  browser_required: {
    title: "결제창은 브라우저에서만 열 수 있어요",
    detail: "휴대폰 앱이나 PC 브라우저에서 다시 시도해 주세요.",
    retryable: false,
  },
  network_error: {
    title: "연결하지 못했어요",
    detail: "인터넷 연결을 확인한 뒤 다시 시도해 주세요. 돈이 빠지지 않았어요.",
    retryable: true,
  },
};

export function describeCheckoutError(input: { code?: string; detail?: string }): CheckoutErrorInfo {
  const code = (input.code ?? "").trim() || "unknown";
  const known = CHECKOUT_ERROR_TEXT[code];
  if (known) {
    return {
      code,
      title: known.title,
      detail: input.detail || known.detail,
      retryable: known.retryable,
    };
  }
  return {
    code,
    title: "결제를 진행하지 못했어요",
    detail: input.detail || "잠시 후 다시 시도해 주세요. 돈이 빠지지 않았어요.",
    retryable: true,
  };
}

export { WITHDRAWAL_CONSENT_VERSION };
