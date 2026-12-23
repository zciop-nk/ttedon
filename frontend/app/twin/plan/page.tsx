import type { Metadata } from "next";
import { UsagePlanClient } from "./usage-plan-client";

export const metadata: Metadata = {
  title: "이용 계획 · 떼돈",
  description: "이용 습관을 보고, 앞으로 갈 일정을 만들어요.",
};

export default function UsagePlanPage() {
  return <UsagePlanClient />;
}
