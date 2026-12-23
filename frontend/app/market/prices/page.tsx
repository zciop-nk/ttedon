import type { Metadata } from "next";
import { PriceToolsClient } from "./price-tools-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 가격 챙기기",
  description: "본 가격을 남기고, 원하는 가격이 되면 알림을 받아요.",
};

export default function PriceToolsPage() {
  return <PriceToolsClient />;
}
