import type { Metadata } from "next";
import { MarketHandoverClient } from "./handover-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 이용권 넘기기",
  description: "입금·명의 변경·양도비를 하나씩 확인하고 거래를 마쳐요.",
};

export default async function MarketHandoverPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <MarketHandoverClient key={id} id={id} />;
}
