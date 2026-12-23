import type { Metadata } from "next";
import { Suspense } from "react";
import { V2Shell } from "@/components/v2";
import { PaymentFailClient } from "./fail-client";

/** 결제 실패·취소 복귀 — 검색에 노출하지 않는다(noindex). */
export const metadata: Metadata = {
  title: "결제 실패 · 떼돈",
  description: "결제가 완료되지 않았어요. 다시 시도해 주세요.",
  robots: { index: false, follow: false, nocache: true },
};

export default function PaymentFailPage({ params }: { params: Promise<{ checkId: string }> }) {
  return (
    <Suspense fallback={<FailShell />}>
      <PaymentFailLoader params={params} />
    </Suspense>
  );
}

async function PaymentFailLoader({ params }: { params: Promise<{ checkId: string }> }) {
  const { checkId } = await params;
  return <PaymentFailClient key={checkId} checkId={decodeURIComponent(checkId)} />;
}

function FailShell() {
  return (
    <V2Shell where="결제 실패">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">결제 실패</span>
        <h1 className="v2-h1">결제가 완료되지 않았어요</h1>
      </header>
      <div className="v2-state" role="status">
        <h2>결제 결과를 정리하고 있어요</h2>
        <p>잠시만 기다려 주세요.</p>
      </div>
    </V2Shell>
  );
}
