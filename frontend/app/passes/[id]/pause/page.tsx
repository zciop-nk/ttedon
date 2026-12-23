import type { Metadata } from "next";
import { PauseClient } from "./pause-client";

export const metadata: Metadata = {
  title: "떼돈 · 휴회·연장 기록",
  description: "휴회하거나 연장한 기간만큼 이용권 만료일을 미뤄 기록해요.",
};

export default async function PassPausePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <PauseClient key={id} id={id} />;
}
