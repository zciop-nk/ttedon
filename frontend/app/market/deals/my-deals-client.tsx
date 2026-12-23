"use client";
/** /market/deals — 내 거래: 신청(보낸·받은) · 내 매물 · 내 구해요 조건. 공개 시작과 중지도 여기서 한다. */
import Link from "next/link";
import { useState } from "react";
import { V2Shell } from "@/components/v2";
import { ErrorNotice, listingTitle, listingWhere, roleLabel, useMarketAction, useMarketData } from "@/components/market/market-parts";
import { v2Api, type MarketApplication, type MarketListing } from "@/lib/v2-api";
import { formatDateKo, formatKrw } from "@/lib/v2-format";

const STATUS: Record<MarketApplication["status"], { label: string; tone: string }> = {
  pending: { label: "답을 기다려요", tone: "amber" },
  accepted: { label: "수락됨", tone: "green" },
  rejected: { label: "거절됨", tone: "neutral" },
};

const listingStatus = (l: MarketListing) => (l.is_public ? "공개 중" : l.status === "closed" ? "내려감" : "나만 보는 초안");

export function MyDealsClient() {
  const { data, error, reload } = useMarketData(async (signal) => {
    const [applications, listings, wanted] = await Promise.all([
      v2Api.listApplications({ signal }),
      v2Api.listListings({ status: "all" }, { signal }),
      v2Api.listWanted({ status: "all" }, { signal }),
    ]);
    return { applications, listings: listings.items.filter((l) => l.is_mine), wanted: wanted.items.filter((w) => w.is_mine) };
  });
  const { busy, error: actionError, run } = useMarketAction();
  const [agreed, setAgreed] = useState<string | null>(null);
  const act = (job: () => Promise<unknown>) => void run(async () => { await job(); setAgreed(null); reload(); });

  return (
    <V2Shell tab current="/market" back="/market" width="mid" title="내 거래">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 내 거래</span>
        <h1 className="v2-h1">신청과 내 매물을 한곳에서 봐요</h1>
      </header>

      <ErrorNotice error={error} onRetry={reload} />
      <ErrorNotice error={actionError} />
      {!data && !error && <p className="v2-p" role="status">내 거래를 불러오고 있어요.</p>}

      {data && (
        <>
          <section className="v2-sec" aria-label="신청">
            <h2 className="v2-h3">신청 {data.applications.length}건</h2>
            {data.applications.length === 0 && <p className="v2-p">보내거나 받은 신청이 없어요.</p>}
            {data.applications.map((a) => (
              <article key={a.application_id} className="v2-listing">
                <div className="v2-row">
                  <span className={`v2-badge v2-badge--${STATUS[a.status].tone}`}>{a.status === "pending" && a.my_role === "seller" ? "내 답이 필요해요" : STATUS[a.status].label}</span>
                  <span className="v2-cap">나는 {roleLabel(a.my_role)}{a.created_at ? ` · ${formatDateKo(a.created_at)}` : ""}</span>
                </div>
                <h3 className="v2-listing__name v2-mt8">
                  <Link href={`/market/deals/${encodeURIComponent(a.application_id)}`}>{a.listing ? listingTitle(a.listing) : "지금은 볼 수 없는 매물"}</Link>
                </h3>
                <div className="v2-row v2-mt8" style={{ flexWrap: "wrap" }}>
                  <Link className="v2-btn v2-btn--outline v2-btn--sm" href={`/market/deals/${encodeURIComponent(a.application_id)}`}>거래 보기</Link>
                  {a.chat_id && <Link className="v2-btn v2-btn--sec v2-btn--sm" href={`/market/chats/${encodeURIComponent(a.chat_id)}`}>대화 열기</Link>}
                </div>
              </article>
            ))}
          </section>

          <section className="v2-sec" aria-label="내 매물">
            <h2 className="v2-h3">내 매물 {data.listings.length}건</h2>
            {data.listings.length === 0 && <p className="v2-p">올린 매물이 없어요.</p>}
            {data.listings.map((l) => (
              <article key={l.listing_id} className="v2-listing">
                <div className="v2-row">
                  <span className={`v2-badge v2-badge--${l.is_public ? "green" : "neutral"}`}>{listingStatus(l)}</span>
                  <span className="v2-cap">{l.industry} · {listingWhere(l)}</span>
                </div>
                <h3 className="v2-listing__name v2-mt8"><Link href={`/market/listings/${encodeURIComponent(l.listing_id)}/detail`}>{listingTitle(l)}</Link></h3>
                <p className="v2-cap">희망가 {l.price === null || l.price === undefined ? "가격 미정" : formatKrw(l.price)}</p>
                {l.is_public && <button type="button" className="v2-btn v2-btn--sec v2-btn--sm v2-mt8" disabled={busy} onClick={() => act(() => v2Api.closeListing(l.listing_id))}>장터에서 내리기</button>}
                {l.status === "draft" && <Consent id={l.listing_id} agreed={agreed} busy={busy} onAgree={setAgreed} label="이 매물을 장터에 공개하고 구매자와 이어 주는 데 동의해요" action="장터에 올리기" onSubmit={() => act(() => v2Api.publishListing(l.listing_id))} />}
              </article>
            ))}
            <Link className="v2-btn v2-btn--outline v2-btn--sm v2-mt12" href="/market/new">매물 올리기</Link>
          </section>

          <section className="v2-sec" aria-label="내 구해요 조건">
            <h2 className="v2-h3">내 구해요 조건 {data.wanted.length}건</h2>
            {data.wanted.length === 0 && <p className="v2-p">남긴 조건이 없어요. 장터의 ‘구해요’에서 남길 수 있어요.</p>}
            {data.wanted.map((w) => (
              <article key={w.wanted_id} className="v2-listing">
                <div className="v2-row">
                  <span className={`v2-badge v2-badge--${w.match_consent ? "green" : "neutral"}`}>{w.status === "closed" ? "내려감" : w.match_consent ? "매칭 중" : "나만 보는 조건"}</span>
                  <span className="v2-cap">{w.industry} · {w.region}{w.max_budget !== null && w.max_budget !== undefined ? ` · 예산 ${formatKrw(w.max_budget)}` : ""}</span>
                </div>
                {w.status !== "closed" && w.match_consent && <button type="button" className="v2-btn v2-btn--sec v2-btn--sm v2-mt8" disabled={busy} onClick={() => act(() => v2Api.closeWanted(w.wanted_id))}>매칭 멈추기</button>}
                {w.status !== "closed" && !w.match_consent && <Consent id={w.wanted_id} agreed={agreed} busy={busy} onAgree={setAgreed} label="이 조건을 장터에 보여 주고 매물과 이어 주는 데 동의해요" action="매칭 시작하기" onSubmit={() => act(() => v2Api.publishWanted(w.wanted_id))} />}
              </article>
            ))}
          </section>
        </>
      )}
    </V2Shell>
  );
}

function Consent({ id, agreed, busy, label, action, onAgree, onSubmit }: { id: string; agreed: string | null; busy: boolean; label: string; action: string; onAgree: (id: string | null) => void; onSubmit: () => void }) {
  const on = agreed === id;
  return (
    <div className="v2-mt8">
      <label className="v2-check"><input type="checkbox" checked={on} disabled={busy} onChange={(e) => onAgree(e.target.checked ? id : null)} /><span>{label}</span></label>
      <button type="button" className="v2-btn v2-btn--sm v2-mt8" disabled={busy || !on} onClick={onSubmit}>{action}</button>
    </div>
  );
}
