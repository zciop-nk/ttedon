import type { Metadata } from "next";
import { Suspense } from "react";
import { RefundRequestClient } from "./refund-request-client";

/** B05·P-11 환불 신청 — 결제 1건의 열람 여부·결제 후 5분 창을 서버 판정으로 보여 주고 신청한다. */
export const metadata: Metadata = {
  title: "떼돈 · 환불 신청",
  description: "결제한 리포트를 열람하기 전 5분 안에는 전액 환불을 신청할 수 있어요. 열람한 뒤에는 청약철회가 제한돼요.",
  robots: { index: false, follow: false, nocache: true },
};

export default function PaymentRefundPage({ params }: { params: Promise<{ paymentId: string }> }) {
  return (
    <Suspense fallback={<RefundLoadingShell />}>
      <PaymentRefundLoader params={params} />
    </Suspense>
  );
}

async function PaymentRefundLoader({ params }: { params: Promise<{ paymentId: string }> }) {
  const { paymentId } = await params;
  return <RefundRequestClient key={paymentId} paymentId={paymentId} />;
}

function RefundLoadingShell() {
  return (
    <div className="v2 v2-app">
      <main className="v2-shell v2-shell--narrow">
        <div className="v2-state" role="status">
          <h2>환불 신청 화면을 준비하고 있어요</h2>
          <p>잠시만 기다려 주세요.</p>
        </div>
      </main>
    </div>
  );
}
