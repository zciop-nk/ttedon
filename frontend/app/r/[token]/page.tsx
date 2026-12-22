import type { Metadata } from "next";
import { Suspense } from "react";
import { V2Shell } from "@/components/v2";
import { SharedReportClient } from "./shared-report-client";

/** 공유 점검서는 기본 비공개 — 검색에 노출하지 않는다(noindex). */
export const metadata: Metadata = {
  title: "떼돈 안심 체크 확인서",
  description: "계약서 문구를 기준으로 점검한 공유 확인서예요. 이름·연락처·계좌·결제번호는 가려져 있어요.",
  robots: { index: false, follow: false, nocache: true },
};

export default function SharedReportPage({ params }: { params: Promise<{ token: string }> }) {
  return (
    <Suspense fallback={<ReportLoadingShell />}>
      <SharedReportLoader params={params} />
    </Suspense>
  );
}

async function SharedReportLoader({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <SharedReportClient key={token} token={token} />;
}

/** 토큰을 읽는 동안의 정적 자리 — 최종 화면과 같은 껍데기라 레이아웃이 튀지 않는다. */
function ReportLoadingShell() {
  return (
    <V2Shell where="공유 점검서">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">공유 점검서 · 비공개 링크</span>
        <h1 className="v2-h1">떼돈 안심 체크 확인서</h1>
        <p className="v2-lead">
          계약서 문구를 기준으로 점검한 결과를 공유한 확인서예요. 이름·연락처·계좌·결제번호는 가려져 있어요.
        </p>
      </header>
      <div className="v2-state" role="status">
        <h2>확인서를 불러오고 있어요</h2>
        <p>잠시만 기다려 주세요.</p>
      </div>
    </V2Shell>
  );
}
