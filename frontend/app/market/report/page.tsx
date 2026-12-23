import type { Metadata } from "next";
import { Suspense } from "react";
import { MarketReportClient } from "./report-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 허위 매물 신고",
  description: "허위 매물이 의심될 때 신고 전에 확인할 것과 접수 가능 여부를 안내해요.",
};

export default function MarketReportPage() {
  return (
    <Suspense>
      <MarketReportClient />
    </Suspense>
  );
}
