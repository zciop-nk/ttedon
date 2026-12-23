"use client";
/**
 * /market/cases — 양도 이야기·해결 사례 (UI05-14, v4.1).
 * 해결 사례 콘텐츠가 아직 없어 지어낸 사례를 채우지 않는다. 바로 쓸 수 있는 안내로 이어 준다.
 */
import Link from "next/link";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";

const TOPICS = [
  { title: "양도비는 누가 내나요?", href: "/guide", hint: "센터 약관과 합의로 정하는 방법" },
  { title: "센터 승인이 거절됐어요", href: "/transfers", hint: "양도 조건을 먼저 확인하는 방법" },
  { title: "명의 변경은 어떻게 하나요?", href: "/guide", hint: "인계 전에 확인할 것" },
  { title: "양도 전에 계약서에서 볼 것", href: "/check/listing", hint: "판매글·양도 조건 무료 점검" },
] as const;

export function MarketCasesClient() {
  return (
    <V2Shell tab current="/market" back="/market" width="mid" title="양도 이야기">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 이야기</span>
        <h1 className="v2-h1">양도 이야기</h1>
        <p className="v2-lead">양도비·승인 거절·명의 변경처럼 자주 겪는 일을 모아 둬요.</p>
      </header>

      <div className="v2-row" style={{ marginBottom: 4 }}>
        <Sticker tone="lime">서로 OK해야 넘어가요</Sticker>
      </div>

      <div className="v2-notice v2-notice--info v2-mt12" role="note">
        <b>모아 둔 해결 사례는 아직 없어요</b>
        <span>지어낸 사례를 채우지 않았어요. 대신 양도 전에 바로 확인할 수 있는 안내로 이어 드려요.</span>
      </div>

      <section className="v2-sec" aria-label="양도 이야기 주제">
        <h2 className="v2-h3">자주 묻는 것</h2>
        {TOPICS.map((t) => (
          <Link key={t.title} className="v2-listing" style={{ display: "block" }} href={t.href}>
            <span className="v2-listing__name" style={{ display: "block" }}>{t.title}</span>
            <span className="v2-listing__meta" style={{ display: "block", marginTop: 4 }}>{t.hint}</span>
          </Link>
        ))}
      </section>

      <div className="v2-form__actions v41-stack">
        <Link className="v2-btn v2-btn--outline v2-btn--block" href="/market">장터로 돌아가기</Link>
      </div>
      <p className="v2-micro v2-mt12">같은 센터라도 조건이 다를 수 있어요. 계약서와 센터 공지를 먼저 확인해 주세요.</p>
    </V2Shell>
  );
}
