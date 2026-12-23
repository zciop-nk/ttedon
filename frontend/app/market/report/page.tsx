import type { Metadata } from "next";
import { Suspense } from "react";
import { MarketReportClient } from "./report-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 신고",
  description: "허위 매물이나 거래 문제를 신고하고 처리 상태를 확인해요.",
};

export default function MarketReportPage() {
  return (
    <Suspense>
      <MarketReportClient />
    </Suspense>
  );
}
