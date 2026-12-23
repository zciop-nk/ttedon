import type { Metadata } from "next";
import localFont from "next/font/local";
import { Suspense } from "react";
import { ResumeCheckClaim } from "@/components/resume-check-claim";
import "./globals.css";

// SUIT Variable (SIL OFL 1.1) — v4.1 떼돈 기본 서체. 100~900 굵기를 한 파일로 써요.
// 8단계 굵기 구분과 tabular-nums(숫자 폭 고정) 실측에서 1순위였다 (v4.1 서체 검수).
const suit = localFont({
  src: "./fonts/SUIT-Variable.woff2",
  weight: "100 900",
  style: "normal",
  variable: "--font-suit",
  display: "swap",
});

// 크레용 손글씨. 달력의 월·남은 날 같은 짧은 장식에만 써요. 필요한 글자만 담은 작은 파일이에요 (SIL OFL 1.1).
const crayon = localFont({ src: "./fonts/Gaegu-Bold.crayon.woff2", weight: "700", variable: "--font-crayon", display: "swap" });

export const metadata: Metadata = {
  title: "떼돈",
  description: "미리 낸 이용권, 남은 권리까지 챙겨요.",
  manifest: "/manifest.webmanifest",
};

// Pretendard 정적 4종(app/fonts/Pretendard-*.subset.woff2)은 롤백용으로만 남겨 두고 불러오지 않아요.
export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="ko" className={`${suit.variable} ${crayon.variable} h-full antialiased`}>
      <body className="min-h-full flex flex-col">{children}<Suspense><ResumeCheckClaim /></Suspense></body>
    </html>
  );
}
