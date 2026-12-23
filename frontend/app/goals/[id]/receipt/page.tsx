import type { Metadata } from "next";
import { GoalReceiptClient } from "./receipt-client";

export const metadata: Metadata = {
  title: "떼돈 · 성과 영수증",
  description: "맡긴 일에서 실제로 남은 기록만 모아 성과 영수증으로 보여 드려요.",
};

export default async function GoalReceiptPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <GoalReceiptClient key={id} id={id} />;
}
