import type { Metadata } from "next";
import { CheckClient } from "./check-client";

export const metadata: Metadata = {
  title: "비회원 안심 점검 · 떼돈",
  description:
    "로그인 없이 계약서·판매글 문장을 붙여넣고 위약금·양도 제한·자동갱신·휴회·만료 위험을 무료로 확인해 보세요. 원문은 저장하지 않아요.",
};

export default function CheckPage() {
  return <CheckClient />;
}
