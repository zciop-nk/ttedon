import type { Metadata } from "next";
import { MarketDealClient } from "./deal-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 합의",
  description: "같은 내용으로 확인하기 — 판매자와 구매자가 같은 금액을 각자 확인해요.",
};

export default async function MarketDealPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <MarketDealClient key={id} id={id} />;
}
