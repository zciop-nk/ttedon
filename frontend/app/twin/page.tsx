import type { Metadata } from "next";
import { TwinClient } from "./twin-client";

export const metadata: Metadata = {
  title: "내 돈 · 떼돈",
  description:
    "남은 이용권과 받을 돈, 갚을 돈을 한눈에 보고, 앞으로 달라질 금액도 미리 봐요.",
};

export default function TwinPage() {
  return <TwinClient />;
}
