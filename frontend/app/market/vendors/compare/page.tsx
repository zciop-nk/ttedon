import type { Metadata } from "next";
import { VendorCompareClient } from "./vendor-compare-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 업체 비교",
  description: "같은 업종 업체를 나란히 놓고 가격 표본·양도 매물·내 이용권을 비교해요.",
};

export default function VendorComparePage() {
  return <VendorCompareClient />;
}
