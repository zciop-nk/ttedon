"use client";
/**
 * /settings/payments — 결제 내역 (UI06-08, v4.1).
 * GET /api/billing/payments 의 실제 기록만 보여 준다. 없으면 빈 상태, 테스트 결제는 '테스트'로 표시한다.
 */
import Link from "next/link";
import { useEffect, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed, Loading } from "@/components/td/state";
import { State } from "@/components/td/flow";
import { Chip, SCENE } from "@/components/td/ui";
import { Sticker } from "@/components/td/v41";
import { describeV2Error, v2Api, type BillingPaymentList, type V2ErrorInfo } from "@/lib/v2-api";
import { formatKrw } from "@/lib/v2-format";
import { formatDate } from "@/lib/copy";
import { paymentStatusLabel } from "@/lib/v41-screens";

type Load = { kind: "loading" } | { kind: "ready"; data: BillingPaymentList } | { kind: "error"; error: V2ErrorInfo };

const toneOf = (status: string): "forest" | "coral" | "amber" | "line" =>
  status === "paid" ? "forest" : status === "failed" ? "coral" : status === "pending" || status === "partially_refunded" ? "amber" : "line";

export function PaymentsClient() {
  const [state, setState] = useState<Load>({ kind: "loading" });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    v2Api.listBillingPayments({ signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setState({ kind: "ready", data }); })
      .catch((err) => { if (!controller.signal.aborted) setState({ kind: "error", error: describeV2Error(err) }); });
    return () => controller.abort();
  }, [tick]);

  const shell = (body: React.ReactNode) => <ProductShell current="/settings" back="/settings" title="결제 내역">{body}</ProductShell>;

  if (state.kind === "loading") return shell(<Loading>결제 내역을 불러오고 있어요.</Loading>);
  if (state.kind === "error") return shell(<Failed message={`${state.error.title} ${state.error.detail}`.trim()} onRetry={() => { setState({ kind: "loading" }); setTick((n) => n + 1); }} />);

  const d = state.data;
  if (d.count === 0) {
    return shell(<>
      <State face={SCENE.empty} title="아직 결제 내역이 없어요" action={<Link className="btn pri" href="/settings/subscription">구독 요금제 보기</Link>}>
        결제를 하면 이 화면에 기록돼요. 지금은 보여 드릴 결제 기록이 없어요.
      </State>
      <p className="cap mt-12">결제가 연결되기 전에는 어떤 금액도 청구되지 않아요.</p>
    </>);
  }

  const anyTest = d.payments.some((p) => p.test_mode);

  return shell(<>
    <section className="today" aria-label="결제 합계" style={{ marginTop: 8 }}>
      <div className="hd">
        <div>
          <Chip tone="forest">결제 내역</Chip>
          <h3><span className="num">{formatKrw(d.net_paid_krw)}</span></h3>
          <p>결제 {d.count}건 · 결제한 돈에서 환불받은 돈을 뺀 금액이에요.</p>
        </div>
      </div>
      {anyTest && <Sticker tone="sun" className="hero-sticker">테스트 결제가 섞여 있어요</Sticker>}
    </section>

    <div className="v41-guide" aria-label="결제 요약">
      <span className="mint">결제 <b className="num">{formatKrw(d.total_paid_krw)}</b></span>
      <span className="amber">환불 <b className="num">{formatKrw(d.total_refunded_krw)}</b></span>
    </div>

    <section aria-labelledby="pay-list">
      <h2 className="grp" id="pay-list">결제 기록</h2>
      <div className="set">
        {d.payments.slice().reverse().map((p) => (
          <div className="sr2" key={p.payment_id}>
            <span className="tx">
              <b>{p.plan_name ?? p.plan_id}{p.test_mode ? " · 테스트" : ""}</b>
              <span>{p.paid_at || p.created_at ? formatDate(p.paid_at ?? p.created_at ?? "") : "날짜 미기재"}{p.refunded_krw ? ` · 환불 ${formatKrw(p.refunded_krw)}` : ""}</span>
            </span>
            <span style={{ textAlign: "right", flex: "none" }}>
              <b className="num" style={{ display: "block", fontSize: 16, fontWeight: 800 }}>{formatKrw(p.amount_krw)}</b>
              <Chip tone={toneOf(p.status)} sm>{paymentStatusLabel(p)}</Chip>
              {(p.status === "paid" || p.status === "partially_refunded") && (p.refundable_krw ?? 0) > 0 && (
                <Link
                  className="cap"
                  style={{ display: "block", marginTop: 4, textDecoration: "underline" }}
                  href={`/settings/payments/${encodeURIComponent(p.payment_id)}/refund`}
                >
                  환불 신청
                </Link>
              )}
            </span>
          </div>
        ))}
      </div>
      {d.note && <p className="cap mt-8">{d.note}</p>}
      {d.payments.some((p) => p.note) && <p className="cap mt-8">{d.payments.find((p) => p.note)?.note}</p>}
      {!d.real_pg_connected && <p className="cap mt-8">실제 결제(PG)는 아직 연결되지 않았어요. 테스트 결제는 실제 카드 승인·청구가 일어나지 않아요.</p>}
    </section>

    <div className="mt-16">
      <Link className="rowlink" href="/settings/subscription">
        <span className="t"><b>구독 요금제 보기</b><span>지금은 무료 · 떼돈 패스 안내</span></span>
      </Link>
    </div>
  </>);
}
