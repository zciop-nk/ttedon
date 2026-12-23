import type { Metadata } from "next";
import { AttachClient } from "./attach-client";

export const metadata: Metadata = {
  title: "떼돈 · 사진·계약서 첨부",
  description: "사진으로 등록하거나 계약서·공지를 올리고, 말로 물어보는 길을 골라요.",
};

export default function AgentAttachPage() {
  return <AttachClient />;
}
