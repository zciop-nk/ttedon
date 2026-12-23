import type { Metadata } from "next";
import { AdminAnalyticsClient } from "./admin-analytics-client";

/** 담당자 전용 운영 분석 화면(B18·B09·B10) — 검색에 노출하지 않는다. */
export const metadata: Metadata = {
  title: "떼돈 · 운영 분석",
  robots: { index: false, follow: false, nocache: true },
};

export default function AdminAnalyticsPage() {
  return <AdminAnalyticsClient />;
}
