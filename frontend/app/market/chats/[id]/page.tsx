import type { Metadata } from "next";
import { MarketChatClient } from "./chat-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 거래 대화",
  description: "거래 대화 대신 합의·인계 화면에서 핵심 흐름을 확인해요.",
};

export default async function MarketChatPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <MarketChatClient key={id} id={id} />;
}
