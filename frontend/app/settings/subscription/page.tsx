import type { Metadata } from "next";
import { SubscriptionClient } from "./subscription-client";

export const metadata: Metadata = {
  title: "떼돈 · 구독",
  description: "지금 쓰는 구독과 떼돈 패스 요금제를 확인해요. 결제는 아직 연결되지 않았어요.",
};

export default function SettingsSubscriptionPage() {
  return <SubscriptionClient />;
}
