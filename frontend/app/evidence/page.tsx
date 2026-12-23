import type { Metadata } from "next";
import { EvidenceClient } from "./evidence-client";

export const metadata: Metadata = {
  title: "떼돈 · 증빙 검색·묶음",
  description: "증빙 원문에서 키워드를 찾고, 이용권·사건의 증빙을 ZIP 한 파일로 묶어 받아요.",
};

export default function EvidencePage() {
  return <EvidenceClient />;
}
