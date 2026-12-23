import type { Metadata } from "next";
import { ListingPostClient } from "./listing-post-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 판매글",
  description: "양도 매물의 희망가·최근 거래가·원래 결제가를 나눠 보고, 남은 기간과 센터 조건을 확인해요.",
};

export default async function MarketListingPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ListingPostClient key={id} id={id} />;
}
