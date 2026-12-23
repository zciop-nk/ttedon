import type { Metadata } from "next";
import { FamilyShareClient } from "./family-share-client";

export const metadata: Metadata = {
  title: "떼돈 · 가족 공유",
  description: "만료일·남은 횟수처럼 동의한 항목만 골라 가족에게 공유해요. 결제 금액·계좌는 절대 공유하지 않아요.",
};

export default function FamilySharePage() {
  return <FamilyShareClient />;
}
