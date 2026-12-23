import type { Metadata } from "next";
import { MarketDealClient } from "./deal-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 합의",
  description: "같은 내용으로 확인하기 — 금액·양도비·인계 방법을 양쪽이 같은 화면에서 확인해요.",
};

export default async function MarketDealPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <MarketDealClient key={id} id={id} />;
}
