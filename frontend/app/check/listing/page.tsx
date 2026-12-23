import type { Metadata } from "next";
import { ListingCheckClient } from "./listing-check-client";

export const metadata: Metadata = {
  title: "떼돈 체크 · 양도 매물 점검",
  description: "양도받기 전에 판매글과 센터 양도 조건을 무료로 점검해요. 로그인 없이 5분이면 돼요.",
};

export default function CheckListingPage() {
  return <ListingCheckClient />;
}
