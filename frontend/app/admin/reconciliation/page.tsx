import type { Metadata } from "next";
import { AdminReconciliationClient } from "./admin-reconciliation-client";

/** B16 정산 대사 (담당자 전용) — 검색에 노출하지 않는다. */
export const metadata: Metadata = {
  title: "떼돈 · 정산 대사",
  robots: { index: false, follow: false, nocache: true },
};

export default function AdminReconciliationPage() {
  return <AdminReconciliationClient />;
}
