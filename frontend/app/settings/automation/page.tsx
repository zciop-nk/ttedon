import type { Metadata } from "next";
import { AutomationClient } from "./automation-client";

export const metadata: Metadata = {
  title: "떼돈 · 자동 수집",
  description: "iOS 단축어와 Android 알림으로 온 돈 얘기를 받아 사람별 타임라인에 쌓아요.",
};

export default function SettingsAutomationPage() {
  return <AutomationClient />;
}
