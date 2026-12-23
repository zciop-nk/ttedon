import type { Metadata } from "next";
import { MyDealsClient } from "./my-deals-client";

export const metadata: Metadata = {
  title: "떼돈 장터 · 내 거래",
  description: "들어온 신청과 보낸 신청, 내가 올린 매물과 구하는 조건을 한곳에서 봐요.",
};

export default function MyDealsPage() {
  return <MyDealsClient />;
}
