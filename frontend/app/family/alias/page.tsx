import type { Metadata } from "next";
import { FamilyAliasClient } from "./family-alias-client";

export const metadata: Metadata = {
  title: "떼돈 · 가족 별칭",
  description: "가족 구성원을 부를 이름(별칭)과 관계를 정해요. 동의한 항목만 공유돼요.",
};

export default function FamilyAliasPage() {
  return <FamilyAliasClient />;
}
