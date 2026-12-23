import type { Metadata } from "next";
import { AutomationClient } from "./automation-client";

export const metadata: Metadata = {
  title: "떼돈 · 자동 수집",
  description: "문자와 알림으로 온 돈 얘기를 받아 사람별로 정리해요.",
};

export default function SettingsAutomationPage() {
  return <AutomationClient />;
}
