import type { Metadata } from "next";
import { MarketCasesClient } from "./cases-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 양도 이야기",
  description: "양도비·승인 거절·명의 변경처럼 자주 겪는 양도 이야기를 모아 둬요.",
};

export default function MarketCasesPage() {
  return <MarketCasesClient />;
}
