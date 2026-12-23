import type { Metadata } from "next";
import { Suspense } from "react";
import { V2Shell } from "@/components/v2";
import { LoanConfirmClient } from "./loan-confirm-client";

/** 주소가 곧 열쇠라 검색에 노출하지 않고, 다른 사이트로 나갈 때 주소도 넘기지 않아요. */
export const metadata: Metadata = {
  title: "떼돈 · 돈 약속 확인",
  description: "상대가 보낸 돈 약속을 확인하고 답하는 화면이에요. 로그인하지 않아도 돼요.",
  robots: { index: false, follow: false, nocache: true },
  referrer: "no-referrer",
};

export default function LoanConfirmPage({ params }: { params: Promise<{ token: string }> }) {
  return <Suspense fallback={<V2Shell where="돈 약속 확인"><div className="v2-state" role="status"><h2>약속을 불러오고 있어요</h2></div></V2Shell>}>
    <Loader params={params} />
  </Suspense>;
}

async function Loader({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <LoanConfirmClient key={token} token={token} />;
}
