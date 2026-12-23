import type { Metadata } from "next";
import { FamilyClient } from "./family-client";

export const metadata: Metadata = {
  title: "떼돈 가족 · 통합 최적화",
  description:
    "가족이 동의한 이용권만 모아 만료와 남은 횟수를 보고, 먼저 써야 할 이용권을 알려 드려요.",
};

export default function FamilyPage() {
  return <FamilyClient />;
}
