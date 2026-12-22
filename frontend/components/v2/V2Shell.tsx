import Link from "next/link";
import type { ReactNode } from "react";

/**
 * V2Shell — 2.0 신규 라우트(/check · /r/[token] · /twin · /market) 공통 껍데기.
 * 앱바(워드마크 + 화면 위치)와 반응형 셸만 담당한다. 본문의 상태·판단은 각 화면이 서버 응답으로만 그린다.
 */
export function V2Shell({
  where,
  children,
  width = "narrow",
}: {
  where: string;
  children: ReactNode;
  width?: "narrow" | "mid" | "wide";
}) {
  return (
    <div className="v2 v2-app">
      <a className="v2-skip" href="#v2-main">본문으로 건너뛰기</a>
      <header className="v2-appbar">
        <div className="v2-appbar__in">
          <Link href="/" className="v2-brand">
            떼돈 <span className="v2-brand__badge">2.0</span>
          </Link>
          <span className="v2-appbar__where">{where}</span>
        </div>
      </header>
      <main id="v2-main" tabIndex={-1} className={`v2-shell v2-shell--${width}`}>
        {children}
      </main>
    </div>
  );
}
