import type { Metadata } from "next";
import { PartnerOffersClient } from "./partner-offers-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 제휴 혜택",
  description:
    "제휴 항목에는 항상 '제휴' 표시와 수수료 고지를 붙여요. 가격 순서는 제휴 여부와 상관없이 가격 오름차순이에요.",
};

export default function MarketPartnersPage() {
  return <PartnerOffersClient />;
}
