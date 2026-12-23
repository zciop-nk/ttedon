import type { Metadata } from "next";
import { ListingNewClient } from "./new-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 매물 올리기",
  description: "넘길 이용권을 적고, 공개에 동의하면 장터에 올려요. 동의하기 전에는 나만 볼 수 있어요.",
};

export default function MarketNewPage() {
  return <ListingNewClient />;
}
