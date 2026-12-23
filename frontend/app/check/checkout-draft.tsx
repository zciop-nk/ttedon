"use client";
/**
 * /check 유료 결제 초안 (안심 양도 리포트).
 *
 * - 단건 리포트 2,900 / 판매자 인증 링크 3,900 / 양도 패키지 4,900원 중 선택
 * - 청약철회 동의 체크박스(필수 안내)
 * - 사업자 정보 푸터 자리표시자(미입력 상태 명시)
 * - 백엔드 unlock.payment_connected=false이면 '결제 심사 준비 중 (테스트/예정)' 안내 + 버튼 비활성.
 *   이 초안은 실제 결제 요청을 보내지 않으므로, 어떤 상태에서도 결제 성공을 표시하지 않는다.
 */
import { useState } from "react";
import { formatKrw } from "@/lib/v2-format";
import {
  BUSINESS_INFO_FIELDS,
  CHECKOUT_PLANS,
  checkoutViewState,
  findCheckoutPlan,
  initialCheckoutPlanId,
  type CheckoutPlanId,
} from "@/lib/checkout";

export function CheckoutDraft({
  paymentConnected,
  priceKrw,
  lockedCount,
}: {
  paymentConnected: boolean;
  priceKrw: number;
  lockedCount: number;
}) {
  const [planId, setPlanId] = useState<CheckoutPlanId>(() => initialCheckoutPlanId(priceKrw));
  const [withdrawalAgreed, setWithdrawalAgreed] = useState(false);
  const plan = findCheckoutPlan(planId);
  const view = checkoutViewState({ paymentConnected, withdrawalAgreed });

  return (
    <section
      className="v2-sec v2-checkout"
      aria-labelledby="checkout-title"
      data-payment-connected={paymentConnected ? "true" : "false"}
      data-checkout-phase={view.phase}
    >
      <div className="v2-sec__head">
        <h2 className="v2-h3" id="checkout-title">
          안심 양도 리포트 결제
        </h2>
        <span className="v2-badge">{view.badgeText}</span>
      </div>
      <p className="v2-p">
        잠긴 항목 {lockedCount}건을 모두 열고 양도 비용을 정리하려면 유료 리포트를 선택해 주세요. 지금은 초안 화면이라
        결제가 진행되지 않아요.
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

      <label className="v2-check v2-checkout__agree">
        <input
          type="checkbox"
          checked={withdrawalAgreed}
          onChange={(e) => setWithdrawalAgreed(e.target.checked)}
        />
        <span>
          청약철회 안내를 확인했어요. 리포트 같은 디지털 콘텐츠는 열람을 시작하면 청약철회가 제한될 수 있어요.{" "}
          <b>(필수)</b>
        </span>
      </label>

      <div className="v2-notice v2-notice--info" role="status" aria-live="polite">
        <b>{view.noticeTitle}</b>
        <span>{view.noticeDetail}</span>
      </div>

      <button
        type="button"
        className="v2-btn v2-btn--block v2-mt12"
        disabled
        aria-disabled="true"
        data-checkout-submit="disabled"
      >
        {view.buttonLabel} · {formatKrw(plan.price_krw)}
      </button>
      <p className="v2-micro v2-mt8">{view.helperText}</p>
      {view.agreementRequired && (
        <p className="v2-micro">정식 결제가 열리면 청약철회 동의를 체크해야 결제를 진행할 수 있어요.</p>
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
