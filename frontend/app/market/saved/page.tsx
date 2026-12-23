import type { Metadata } from "next";
import { MarketSavedClient } from "./market-saved-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 찜한 매물",
  description: "이 기기에 찜해 둔 매물을 다시 보고, 찜을 풀 수 있어요.",
};

export default function MarketSavedPage() {
  return <MarketSavedClient />;
}
