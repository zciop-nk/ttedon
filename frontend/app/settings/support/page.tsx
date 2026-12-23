import type { Metadata } from "next";
import { SupportClient } from "./support-client";

export const metadata: Metadata = {
  title: "떼돈 · 고객 문의",
  description: "자주 묻는 질문을 먼저 보고, 문의를 남기고 답변을 확인해요.",
};

export default function SettingsSupportPage() {
  return <SupportClient />;
}
