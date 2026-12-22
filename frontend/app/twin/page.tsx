import type { Metadata } from "next";
import { TwinClient } from "./twin-client";

export const metadata: Metadata = {
  title: "내 돈 미리보기 · 떼돈",
  description:
    "이용권 남은 횟수·받을 차용금·갚을 차용금·환불 예정액·만료 위험을 분야별로 따로 보고, 자주 쓰거나 덜 쓸 때 30일·90일 뒤 달라지는 금액을 미리 봐요.",
};

export default function TwinPage() {
  return <TwinClient />;
}
