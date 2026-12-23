import type { Metadata } from "next";
import { MarketChatClient } from "./chat-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 거래 대화",
  description: "판매자와 구매자가 연락처 없이 거래 이야기를 나눠요.",
};

export default async function MarketChatPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <MarketChatClient key={id} id={id} />;
}
