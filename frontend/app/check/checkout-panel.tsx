"use client";
/**
 * /check 유료 결제 패널 (안심 양도 리포트).
 *
 * - 단건 리포트 2,900 / 판매자 인증 링크 3,900 / 양도 패키지 4,900원 중 선택
 * - 청약철회 제한 고지 동의 체크박스(필수) — 동의 없이는 결제 버튼이 열리지 않고 서버도 422로 거절한다.
 *   동의 문구는 WITHDRAWAL_CONSENT_WORDING, 버전은 WITHDRAWAL_CONSENT_VERSION 그대로 보낸다.
 * - 서버가 알려 준 unlock.payment_connected=false(결제사 키 미설정)면 버튼 비활성 + 이유 안내만 하고
 *   결제 요청을 보내지 않는다(돈이 빠지지 않음).
 * - 연결되어 있으면 POST /api/billing/payments → POST .../checkout → PG SDK 결제창 →
 *   성공/실패 URL(/check/payment/success|fail/[checkId]) 순서로 진행한다.
 * - 실제 PG 호출은 서버가 연결됐다고 알려 준 경우에만, 브라우저의 PG SDK를 통해서만 일어난다.
 */
import { useEffect, useRef, useState } from "react";
import { formatKrw } from "@/lib/v2-format";
import { CHECKOUT_EXPERIMENT, checkoutCopy, variantFromAssignment, type ExperimentVariant } from "@/lib/experiments";
import {
  BUSINESS_INFO_FIELDS,
  CHECKOUT_PLANS,
  WITHDRAWAL_CONSENT_VERSION,
  WITHDRAWAL_CONSENT_WORDING,
  buildWithdrawalConsent,
  checkoutViewState,
  findCheckoutPlan,
  initialCheckoutPlanId,
  type CheckoutPlanId,
} from "@/lib/checkout";
import {
  CheckoutHandoffError,
  buildCheckoutReturnUrls,
  buildPaymentCreateBody,
  buildProviderHandoff,
  describeCheckoutError,
  handoffToProvider,
  makeIdempotencyKey,
  type CheckoutErrorInfo,
} from "@/lib/checkout-flow";
import { describeV2Error, v2Api, V2ApiError } from "@/lib/v2-api";

type BusyPhase = "idle" | "verifying" | "creating" | "opening" | "handoff";

const BUSY_LABEL: Record<Exclude<BusyPhase, "idle">, string> = {
  verifying: "결제 연결 상태를 확인하는 중…",
  creating: "결제를 준비하는 중…",
  opening: "결제창을 여는 중…",
  handoff: "결제창으로 이동하는 중…",
};

const PROVIDER_LABEL: Record<string, string> = {
  toss: "토스페이먼츠",
  portone: "포트원",
};

function randomPart(): string {
  try {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
  } catch {
    // 아래 대체값 사용
  }
  return `${Math.random().toString(36).slice(2)}${Date.now().toString(36)}`;
}

/** 결제 시도 1회용 멱등키(컴포넌트 밖 함수 — 렌더 중에도 순수하게 보이도록). */
function newAttemptKey(planId: CheckoutPlanId): string {
  return makeIdempotencyKey(planId, Date.now(), randomPart());
}

function toCheckoutError(e: unknown): CheckoutErrorInfo {
  if (e instanceof V2ApiError) {
    return describeCheckoutError({ code: e.code, detail: e.message });
  }
  if (e instanceof CheckoutHandoffError) {
    return describeCheckoutError({ code: e.code, detail: e.message });
  }
  const described = describeV2Error(e);
  return describeCheckoutError({ code: described.code, detail: described.detail });
}

export function CheckoutPanel({
  checkId,
  paymentConnected,
  billingProvider,
  priceKrw,
  lockedCount,
}: {
  checkId: string;
  paymentConnected: boolean;
  billingProvider: string;
  priceKrw: number;
  lockedCount: number;
}) {
  const [planId, setPlanId] = useState<CheckoutPlanId>(() => initialCheckoutPlanId(priceKrw));
  const [withdrawalAgreed, setWithdrawalAgreed] = useState(false);
  const [connected, setConnected] = useState(paymentConnected);
  const [busy, setBusy] = useState<BusyPhase>("idle");
  const [error, setError] = useState<CheckoutErrorInfo | null>(null);
  // B10 전환 실험: 결제 패널이 보일 때 서버가 고정 배정한 군(A/B)을 받아 문구에 적용하고 노출을 기록한다.
  const [variant, setVariant] = useState<ExperimentVariant>("A");
  useEffect(() => {
    let live = true;
    void v2Api
      .getExperimentAssignment(CHECKOUT_EXPERIMENT)
      .then((assignment) => {
        if (!live) return;
        setVariant(variantFromAssignment(assignment));
        void v2Api.recordExperimentExposure(CHECKOUT_EXPERIMENT, { context: "checkout_panel" }).catch(() => {});
      })
      .catch(() => {});
    return () => { live = false; };
  }, []);
  const attemptRef = useRef<{ planId: CheckoutPlanId; key: string } | null>(null);
  const plan = findCheckoutPlan(planId);
  const copy = checkoutCopy(variant, plan.price_krw, lockedCount);
  const view = checkoutViewState({ paymentConnected: connected, withdrawalAgreed });
  const providerName = PROVIDER_LABEL[billingProvider] ?? "";

  function attemptKey(forPlan: CheckoutPlanId): string {
    if (!attemptRef.current || attemptRef.current.planId !== forPlan) {
      attemptRef.current = { planId: forPlan, key: newAttemptKey(forPlan) };
    }
    return attemptRef.current.key;
  }

  async function startPayment() {
    if (busy !== "idle" || !view.canSubmit) return;
    setError(null);
    setBusy("verifying");
    try {
      // 1) 서버의 실제 PG 준비 상태를 한 번 더 확인한다 — 키가 없으면 결제 레코드도 만들지 않는다.
      const ready = await v2Api.getBillingCheckoutReady();
      if (!ready.provider_configured) {
        setConnected(false);
        setError(describeCheckoutError({ code: "payment_provider_not_configured" }));
        setBusy("idle");
        return;
      }
      // 2) 청약철회 동의 — 체크하지 않았으면 서버로 보내지 않는다.
      const consent = buildWithdrawalConsent({ agreed: withdrawalAgreed, now: new Date() });
      if (!consent) {
        setError(describeCheckoutError({ code: "withdrawal_consent_required" }));
        setBusy("idle");
        return;
      }
      setBusy("creating");
      const payment = await v2Api.createBillingPayment(
        buildPaymentCreateBody({
          planId,
          amountKrw: plan.price_krw,
          consent,
          idempotencyKey: attemptKey(planId),
        }),
      );
      const urls = buildCheckoutReturnUrls(window.location.origin, checkId);
      if (payment.status === "paid") {
        // 이미 승인된 결제(재시도) — 성공 화면에서 승인 확인(멱등)과 잠금 해제만 확인한다.
        const done = new URL(urls.success_url);
        done.searchParams.set("paymentId", payment.payment_id);
        window.location.assign(done.toString());
        return;
      }
      if (payment.status !== "pending") {
        // 같은 멱등키로 실패·취소된 결제가 돌아온 경우 → 다음 시도는 새 결제로 만든다.
        attemptRef.current = null;
        setError(
          describeCheckoutError({
            code: "payment_not_completed",
            detail: `결제가 '${payment.status}' 상태예요. 다시 시도해 주세요. 돈이 빠지지 않았어요.`,
          }),
        );
        setBusy("idle");
        return;
      }
      setBusy("opening");
      const session = await v2Api.startBillingCheckout(payment.payment_id, {
        success_url: urls.success_url,
        fail_url: urls.fail_url,
      });
      const handoff = buildProviderHandoff(session);
      if (handoff.provider === "unsupported") {
        setError(describeCheckoutError({ code: "provider_unsupported", detail: handoff.reason }));
        setBusy("idle");
        return;
      }
      setBusy("handoff");
      const result = await handoffToProvider(handoff);
      if (!result.redirected) {
        // 포트원처럼 결과를 응답으로 돌려주는 SDK: 성공 화면으로 paymentId를 들고 이동한다.
        const next = new URL(urls.success_url);
        if (result.paymentId) next.searchParams.set("paymentId", result.paymentId);
        window.location.assign(next.toString());
      }
      // 토스는 브라우저가 성공/실패 URL로 이동한다 — 이동 전까지 '이동하는 중'을 유지한다.
    } catch (e) {
      setError(toCheckoutError(e));
      setBusy("idle");
    }
  }

  return (
    <section
      className="v2-sec v2-checkout"
      aria-labelledby="checkout-title"
      data-payment-connected={connected ? "true" : "false"}
      data-checkout-phase={view.phase}
    >
      <div className="v2-sec__head">
        <h2 className="v2-h3" id="checkout-title">
          안심 양도 리포트 결제
        </h2>
        <span className="v2-badge">{view.badgeText}</span>
      </div>
      <p className="v2-p" data-experiment={copy.variant} data-experiment-highlight={copy.highlight}>
        {copy.heading}{" "}
        {connected
          ? `${providerName || "결제사"} 결제창으로 결제를 진행해요.`
          : "지금은 결제를 받지 않아요."}
      </p>

      <fieldset className="v2-checkout__plans">
        <legend className="v2-label">리포트 선택</legend>
        {CHECKOUT_PLANS.map((p) => (
          <label
            key={p.plan_id}
            className="v2-checkout__plan"
            data-selected={p.plan_id === planId ? "true" : "false"}
          >
            <input
              type="radio"
              name="checkout-plan"
              value={p.plan_id}
              checked={p.plan_id === planId}
              onChange={() => setPlanId(p.plan_id)}
              disabled={busy !== "idle"}
            />
            <span className="v2-checkout__plan-body">
              <span className="v2-checkout__plan-top">
                <b>{p.name}</b>
                <span className="v2-checkout__price v2-num">{formatKrw(p.price_krw)}</span>
              </span>
              <span className="v2-cap">{p.summary}</span>
              <span className="v2-cap">{p.includes.join(" · ")}</span>
            </span>
          </label>
        ))}
      </fieldset>

      <label className="v2-check v2-checkout__agree" data-consent-version={WITHDRAWAL_CONSENT_VERSION}>
        <input
          type="checkbox"
          checked={withdrawalAgreed}
          onChange={(e) => setWithdrawalAgreed(e.target.checked)}
          disabled={busy !== "idle"}
        />
        <span>
          {WITHDRAWAL_CONSENT_WORDING} <b>(필수)</b>
        </span>
      </label>

      <div className="v2-notice v2-notice--info" role="status" aria-live="polite">
        <b>{view.noticeTitle}</b>
        <span>{view.noticeDetail}</span>
      </div>

      {error && (
        <div className="v2-notice v2-checkout__error" role="alert" data-checkout-error={error.code}>
          <b>{error.title}</b>
          <span>{error.detail}</span>
        </div>
      )}

      <button
        type="button"
        className="v2-btn v2-btn--block v2-mt12"
        onClick={startPayment}
        disabled={!view.canSubmit || busy !== "idle"}
        aria-disabled={!view.canSubmit || busy !== "idle"}
        data-checkout-submit={view.canSubmit && busy === "idle" ? "ready" : "disabled"}
      >
        {busy !== "idle"
          ? BUSY_LABEL[busy]
          : view.canSubmit ? `${view.buttonLabel} · ${formatKrw(plan.price_krw)}` : view.buttonLabel}
      </button>
      <p className="v2-micro v2-mt8" role="status" aria-live="polite">
        {view.helperText}
      </p>
      {view.agreementRequired && connected && (
        <p className="v2-micro">청약철회 안내에 동의해야 결제를 진행할 수 있어요.</p>
      )}

      <footer className="v2-checkout__biz" aria-label="사업자 정보 자리표시자 (미입력)">
        <b>사업자 정보 (미입력)</b>
        <dl className="v2-checkout__biz-list">
          {BUSINESS_INFO_FIELDS.map((f) => (
            <div key={f.key} className="v2-checkout__biz-row">
              <dt>{f.label}</dt>
              <dd>{f.value ?? "미입력"}</dd>
            </div>
          ))}
        </dl>
        <p className="v2-micro">
          정식 결제를 받기 전에 상호·대표자·사업자등록번호·통신판매업 신고번호·주소·연락처를 입력해 이 자리에 고지할
          예정이에요. 지금은 미입력 상태예요.
        </p>
      </footer>
    </section>
  );
}
