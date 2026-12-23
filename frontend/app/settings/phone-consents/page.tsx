import type { Metadata } from "next";
import { PhoneConsentsClient } from "./phone-consents-client";

export const metadata: Metadata = {
  title: "떼돈 · 전화 업무 동의",
  description: "전화 업무를 맡기기 전에 남기는 동의와 요약 기록을 확인하고 철회할 수 있어요. 실제 전화 발신 기능은 없어요.",
};

export default function SettingsPhoneConsentsPage() {
  return <PhoneConsentsClient />;
}
