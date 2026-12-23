import type { Metadata } from "next";
import { ListingApplyClient } from "./apply-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 신청",
  description: "양도 매물에 신청하고 판매자의 답을 기다려요.",
};

export default async function MarketListingApplyPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ListingApplyClient key={id} id={id} />;
}
