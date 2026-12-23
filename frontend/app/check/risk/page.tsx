import type { Metadata } from "next";
import { Suspense } from "react";
import { RiskClient } from "./risk-client";

export const metadata: Metadata = {
  title: "떼돈 체크 · 손실 예측",
  description: "점검 결과에서 꼭 확인할 조건과 주의 건수를 확인하고, 잠긴 상세는 전체 보기에서 이어서 봐요.",
};

export default function CheckRiskPage() {
  return (
    <Suspense>
      <RiskClient />
    </Suspense>
  );
}
