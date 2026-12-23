import type { Metadata } from "next";
import { PaymentsClient } from "./payments-client";

export const metadata: Metadata = {
  title: "떼돈 · 결제 내역",
  description: "내 계정에 기록된 결제와 환불 내역을 확인해요. 테스트 결제와 실제 결제를 구분해 보여요.",
};

export default function SettingsPaymentsPage() {
  return <PaymentsClient />;
}
