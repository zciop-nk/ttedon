import type { Metadata } from "next";
import { BalanceClient } from "./balance-client";

export const metadata: Metadata = {
  title: "떼돈 · 복합 이용권 계산",
  description: "횟수와 기간을 섞은 복합 이용권의 남은 횟수·기간과 먼저 끝나는 조건을 계산해요.",
};

export default async function PassBalancePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <BalanceClient key={id} id={id} />;
}
