import type { Metadata } from "next";
import { AdminSupportClient } from "./admin-support-client";

/** 담당자 전용 화면 — 검색에 노출하지 않는다. 내용은 관리자 키를 넣어야 서버가 내려 준다. */
export const metadata: Metadata = {
  title: "떼돈 · 문의·신고 처리",
  robots: { index: false, follow: false, nocache: true },
};

export default function AdminSupportPage() {
  return <AdminSupportClient />;
}
