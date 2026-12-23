"use client";
/**
 * /settings/subscription — 구독 (UI06-07, v4.1).
 * GET /api/billing/plans(공개 카탈로그) + GET /api/billing/subscriptions(세션)를 읽기만 한다.
 * 결제를 시작하지 않는다 — 결제가 연결되기 전에는 버튼을 잠그고 그 사실을 밝힌다.
 */
import Link from "next/link";
import { useEffect, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed, Loading } from "@/components/td/state";
import { Lead } from "@/components/td/flow";
import { Chip, SCENE } from "@/components/td/ui";
import { Sticker } from "@/components/td/v41";
import { describeV2Error, v2Api, type BillingKeyReadiness, type BillingPlans, type BillingSubscriptionList, type V2ErrorInfo } from "@/lib/v2-api";
import { formatKrw } from "@/lib/v2-format";
import { formatDate } from "@/lib/copy";
import { pickCurrentSubscription, subscriptionStatusLabel } from "@/lib/v41-screens";

type Load =
  | { kind: "loading" }
  | { kind: "ready"; plans: BillingPlans; subs: BillingSubscriptionList; billingKey: BillingKeyReadiness }
  | { kind: "error"; error: V2ErrorInfo };

export function SubscriptionClient() {
  const [state, setState] = useState<Load>({ kind: "loading" });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      v2Api.getBillingPlans({ signal: controller.signal }),
      v2Api.listBillingSubscriptions({ signal: controller.signal }),
      v2Api.getBillingKeyReadiness({ signal: controller.signal }),
    ])
      .then(([plans, subs, billingKey]) => { if (!controller.signal.aborted) setState({ kind: "ready", plans, subs, billingKey }); })
      .catch((err) => { if (!controller.signal.aborted) setState({ kind: "error", error: describeV2Error(err) }); });
    return () => controller.abort();
  }, [tick]);

  const shell = (body: React.ReactNode) => <ProductShell current="/settings" back="/settings" title="구독">{body}</ProductShell>;

  if (state.kind === "loading") return shell(<Loading>구독 정보를 불러오고 있어요.</Loading>);
  if (state.kind === "error") return shell(<Failed message={`${state.error.title} ${state.error.detail}`.trim()} onRetry={() => { setState({ kind: "loading" }); setTick((n) => n + 1); }} />);

  const { plans, subs, billingKey } = state;
  const current = pickCurrentSubscription(subs.subscriptions);
  const subPlans = plans.plans.filter((p) => p.kind === "subscription");
  const paymentReady = plans.real_pg_connected === true || plans.payment_gate?.payment_configured === true;

  return shell(<>
    <Lead face={SCENE.speak} chip={current ? "이용 중" : "무료로 쓰는 중"} tone={current ? "forest" : "line"} title={current ? `${current.plan_name ?? "구독"}을 쓰고 있어요` : "지금은 무료로 써요"}>
      {current
        ? `${current.monthly_price_krw ? `${formatKrw(current.monthly_price_krw)}/월` : "요금 확인 필요"}${current.next_billing_on ? ` · 다음 결제 ${formatDate(current.next_billing_on)}` : ""} · ${subscriptionStatusLabel(current.status)}`
        : "무료로도 점검·이용권 관리·맡긴 일을 쓸 수 있어요. 떼돈 패스는 더 자주 챙기고 싶을 때 골라요."}
    </Lead>

    <div style={{ marginTop: 14 }}><Sticker tone="lime">구독은 선택이에요</Sticker></div>

    {!paymentReady && (
      <div className="guard mt-16" role="note">
        지금은 결제가 연결되지 않아 여기서 구독을 시작할 수 없어요. 돈이 빠지지 않아요.
      </div>
    )}

    <section aria-labelledby="sub-plans">
      <h2 className="grp" id="sub-plans">떼돈 패스 요금제</h2>
      {subPlans.length === 0 ? (
        <p className="sub">지금 불러올 수 있는 구독 요금제가 없어요.</p>
      ) : (
        subPlans.map((p) => (
          <div key={p.plan_id} className={`v41-plan ${current?.plan_id === p.plan_id ? "current" : ""}`}>
            <div className="v41-plan-top">
              <b>{p.name}</b>
              {current?.plan_id === p.plan_id && <Chip tone="forest">이용 중</Chip>}
            </div>
            <div className="v41-plan-price num">{formatKrw(p.price_krw)}<small>/월</small></div>
            {p.includes && p.includes.length > 0 && <ul>{p.includes.map((x) => <li key={x}>{x}</li>)}</ul>}
            {p.max_members && <p className="cap mt-8">가족 구성원 최대 {p.max_members}명(가설)</p>}
            {p.note && <p className="cap mt-8">{p.note}</p>}
            <button type="button" className="btn sec sm mt-12" disabled aria-describedby="sub-pay-note">
              {current?.plan_id === p.plan_id ? "지금 쓰는 요금제" : "구독 시작하기 (결제 연결 전)"}
            </button>
          </div>
        ))
      )}
      <p id="sub-pay-note" className="cap mt-8">요금은 가설 가격이에요. 실제 결제·해지는 결제가 연결되고 약관 검토가 끝난 뒤 열려요.</p>
    </section>

    <section aria-labelledby="sub-billing-key">
      <h2 className="grp" id="sub-billing-key">정기 결제·자동 갱신</h2>
      <div className="tgl">
        <span className="t">
          <b>빌링키 자동 갱신</b>
          <span>{billingKey.payment_connected ? billingKey.lock_detail : `실제 결제(PG)가 연결되지 않아 자동 갱신을 켤 수 없어요${billingKey.missing_env.length > 0 ? ` (필요: ${billingKey.missing_env.join(", ")})` : ""}`}</span>
        </span>
        <Chip tone="line" sm>잠금</Chip>
      </div>
      <button type="button" className="btn sec sm mt-12" disabled aria-describedby="sub-billing-key-note">
        {current ? "자동 갱신 켜기 (계약 전)" : "가족 구독 연결·자동 갱신 (계약 전)"}
      </button>
      <p id="sub-billing-key-note" className="cap mt-8">
        {billingKey.note} 지금은 빌링키를 발급하지 않고 어떤 청구도 일어나지 않아요.
      </p>
    </section>

    {subs.subscriptions.length > 0 && (
      <section aria-labelledby="sub-history">
        <h2 className="grp" id="sub-history">구독 기록</h2>
        <div className="set">
          {subs.subscriptions.map((s) => (
            <div className="sr2" key={s.subscription_id}>
              <span className="tx">
                <b>{s.plan_name ?? s.plan_id}</b>
                <span>{subscriptionStatusLabel(s.status)}{s.monthly_price_krw ? ` · ${formatKrw(s.monthly_price_krw)}/월` : ""}{s.next_billing_on ? ` · 다음 결제 ${formatDate(s.next_billing_on)}` : ""}</span>
              </span>
            </div>
          ))}
        </div>
      </section>
    )}

    <div className="mt-16">
      <Link className="rowlink" href="/settings/payments">
        <span className="t"><b>결제 내역 보기</b><span>실제로 기록된 결제와 환불만 보여요</span></span>
      </Link>
    </div>
    <p className="cap mt-12">{plans.prices_are_hypothesis ? "카탈로그의 가격은 모두 가설(실험안)이에요." : ""}</p>
  </>);
}
