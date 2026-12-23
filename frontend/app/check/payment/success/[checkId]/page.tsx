import type { Metadata } from "next";
import { Suspense } from "react";
import { V2Shell } from "@/components/v2";
import { PaymentSuccessClient } from "./success-client";

/** 결제 성공 복귀 — 검색에 노출하지 않는다(noindex). */
export const metadata: Metadata = {
  title: "결제 확인 · 떼돈",
  description: "결제 승인을 확인하고 잠긴 점검 항목을 엽니다.",
  robots: { index: false, follow: false, nocache: true },
};

export default function PaymentSuccessPage({
  params,
}: {
  params: Promise<{ checkId: string }>;
}) {
  return (
    <Suspense fallback={<PaymentResultShell />}>
      <PaymentSuccessLoader params={params} />
    </Suspense>
  );
}

async function PaymentSuccessLoader({ params }: { params: Promise<{ checkId: string }> }) {
  const { checkId } = await params;
  return <PaymentSuccessClient key={checkId} checkId={decodeURIComponent(checkId)} />;
}

function PaymentResultShell() {
  return (
    <V2Shell where="결제 확인">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">결제 확인</span>
        <h1 className="v2-h1">결제를 확인하고 있어요</h1>
      </header>
      <div className="v2-state" role="status">
        <h2>잠시만 기다려 주세요</h2>
        <p>결제 결과를 확인하고 있어요.</p>
      </div>
    </V2Shell>
  );
}
