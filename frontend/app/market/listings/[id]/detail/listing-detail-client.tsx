"use client";
/**
 * /market/listings/[id]/detail — 매물 상세 (UI05-04, v4.1).
 * 센터 양도 조건 아코디언 · 판매자 한마디 · 신청·찜·신고·양도 전 점검.
 * 찜은 서버 API가 없어 이 기기(localStorage)에만 저장하고, 그 사실을 화면에 밝힌다.
 */
import Link from "next/link";
import { useState } from "react";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";
import { CenterTerms, PriceLayers, listingFacts, listingTitle, listingWhere, useMarketListing, useSavedListings } from "@/components/market/market-parts";

export function ListingDetailClient({ id }: { id: string }) {
  const { state, retry } = useMarketListing(id);
  const saved = useSavedListings();
  const [notice, setNotice] = useState("");

  return (
    <V2Shell tab current="/market" back={id ? `/market/listings/${encodeURIComponent(id)}` : "/market"} width="mid" title="매물 상세">
      {state.kind === "loading" && <p className="v2-p" role="status">매물 상세를 불러오고 있어요.</p>}

      {state.kind === "error" && (
        <div className="v2-notice" role="alert">
          <b>{state.error.title}</b>
          <span>{state.error.detail}</span>
          <div className="v2-row v2-mt8">
            <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={retry}>다시 불러오기</button>
            <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/market">장터로 가기</Link>
          </div>
        </div>
      )}

      {state.kind === "notfound" && (
        <div className="v2-state">
          <h2>이 매물을 찾을 수 없어요</h2>
          <p>이미 넘어갔거나 비공개로 바뀐 매물일 수 있어요. 없는 매물을 채워 보여 드리지 않아요.</p>
          <div className="v2-row" style={{ justifyContent: "center", marginTop: 16 }}>
            <Link className="v2-btn" href="/market">장터로 가기</Link>
          </div>
        </div>
      )}

      {state.kind === "ready" && (() => {
        const l = state.listing;
        const isSaved = saved.ids.includes(l.listing_id);
        const facts = listingFacts(l);
        return (
          <>
            <header className="v2-pagehead">
              <span className="v2-eyebrow">장터 · 매물 상세</span>
              <h1 className="v2-h1">{listingTitle(l)}</h1>
              <p className="v2-lead">{l.industry} · {listingWhere(l) || "지역 미기재"} · 남은 {l.remaining_sessions === null || l.remaining_sessions === undefined ? "확인 필요" : `${l.remaining_sessions}회`}</p>
            </header>

            <div className="v2-row" style={{ marginBottom: 4 }}>
              <Sticker tone="lime">서로 OK해야 넘어가요</Sticker>
            </div>

            <h2 className="v2-h3" style={{ marginTop: 12 }}>가격을 나눠서 봐요</h2>
            <PriceLayers listing={l} />

            {facts.length > 0 && (
              <ul className="v2-altnotes v2-mt8">
                {facts.map((f) => <li key={f} className="v2-cap">{f}</li>)}
              </ul>
            )}

            <section className="v2-sec" aria-label="센터 양도 조건">
              <details className="v41-fold" open>
                <summary>센터 양도 조건 <span className="chev">펼침</span></summary>
                <div className="in">
                  <CenterTerms listing={l} />
                  <Link className="v2-linkbtn" href="/check/listing">양도 조건 점검하기</Link>
                </div>
              </details>
            </section>

            <section className="v2-sec" aria-label="판매자 한마디">
              <h2 className="v2-h3">판매자 한마디</h2>
              <p className="v2-p">{l.description || "판매자가 남긴 한마디가 없어요."}</p>
            </section>

            {notice && <p className="v2-notice v2-notice--info v2-mt12" role="status">{notice}</p>}

            <div className="v2-form__actions v41-stack">
              <Link className="v2-btn v2-btn--block" href={`/market/listings/${encodeURIComponent(l.listing_id)}/apply`}>신청하기</Link>
              <button
                type="button"
                className="v2-btn v2-btn--outline v2-btn--block"
                aria-pressed={isSaved}
                disabled={!saved.ready}
                onClick={() => {
                  saved.toggle(l.listing_id);
                  setNotice(isSaved ? "찜을 해제했어요." : "찜했어요. 이 기기의 ‘찜한 매물’에서 다시 볼 수 있어요.");
                }}
              >
                {isSaved ? "찜 해제하기" : "찜하기"}
              </button>
            </div>
            <p className="v2-micro v2-mt8">찜은 이 기기에만 저장돼요. 다른 기기와 계정에는 따라가지 않아요.</p>

            <div className="v2-row v2-mt16" style={{ flexWrap: "wrap" }}>
              <Link className="v2-btn v2-btn--sec v2-btn--sm" href="/check/listing">양도 전 점검</Link>
              <Link className="v2-btn v2-btn--sec v2-btn--sm" href="/market/saved">찜한 매물</Link>
              <Link className="v2-btn v2-btn--sec v2-btn--sm" href={`/market/report?listing=${encodeURIComponent(l.listing_id)}`}>허위 매물 신고</Link>
            </div>
          </>
        );
      })()}
    </V2Shell>
  );
}
