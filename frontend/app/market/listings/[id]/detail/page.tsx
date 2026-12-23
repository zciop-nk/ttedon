import type { Metadata } from "next";
import { ListingDetailClient } from "./listing-detail-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 매물 상세",
  description: "센터 양도 조건과 판매자 한마디를 확인하고, 신청·찜·신고·양도 전 점검으로 이어요.",
};

export default async function MarketListingDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ListingDetailClient key={id} id={id} />;
}
