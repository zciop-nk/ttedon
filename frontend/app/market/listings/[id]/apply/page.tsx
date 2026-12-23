import type { Metadata } from "next";
import { ListingApplyClient } from "./apply-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 신청",
  description: "양도 매물에 신청하기 전에 단계와 준비물을 확인해요.",
};

export default async function MarketListingApplyPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ListingApplyClient key={id} id={id} />;
}
