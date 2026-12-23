import type { Metadata } from "next";
import { FamilyInviteClient } from "./invite-client";

export const metadata: Metadata = {
  title: "떼돈 · 가족 초대 수락",
  description: "가족 초대 링크로 들어와 표시 이름을 정하고 가족 그룹에 함께해요.",
};

export default async function FamilyInvitePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <FamilyInviteClient key={token} token={token} />;
}
