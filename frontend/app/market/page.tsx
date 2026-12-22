import type { Metadata } from "next";
import { MarketClient } from "./market-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 넘겨요 구해요 시세 이야기",
  description:
    "넘길 이용권을 찾아보고, 구하는 조건을 남기고, 주변 희망가 시세를 확인해요. 희망가는 실거래 가격이 아니에요.",
};

export default function MarketPage() {
  return <MarketClient />;
}
