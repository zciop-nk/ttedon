import Link from "next/link";
import type { ReactNode } from "react";
import { ProductShell } from "@/components/product-shell";
import { BrandWordmark } from "@/components/td/brand";

/**
 * V2Shell — /check · /r/[token] · /twin · /market 공통 껍데기.
 * v4.1: 5탭 안에 들어가는 화면(tab)은 ProductShell(앱바 + 아래 5탭) 그대로 써요.
 * 공유 점검서(/r/[token])처럼 탭 밖에서 열리는 문서는 문서용 앱바(워드마크 + 화면 이름)만 써요.
 */
export function V2Shell({
  where,
  children,
  width = "narrow",
  tab,
  current,
  title,
  back,
  action,
}: {
  where?: string;
  children: ReactNode;
  width?: "narrow" | "mid" | "wide";
  /** true면 5탭 앱 틀(ProductShell) 안에 넣어요. current는 강조할 탭 경로(예: "/twin"). */
  tab?: boolean;
  current?: string;
  title?: string;
  back?: string;
  action?: ReactNode;
}) {
  if (tab) {
    return <ProductShell current={current ?? ""} title={title ?? where} back={back} action={action}>{children}</ProductShell>;
  }
  return (
    <div className="v2 v2-app">
      <a className="v2-skip" href="#v2-main">본문으로 건너뛰기</a>
      <header className="v2-appbar">
        <div className="v2-appbar__in">
          <Link href="/" className="v2-brand" aria-label="떼돈 홈">
            <BrandWordmark className="wm-word" />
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
