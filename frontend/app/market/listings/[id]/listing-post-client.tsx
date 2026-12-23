"use client";
/**
 * /market/listings/[id] — 판매글 (UI05-02, v4.1).
 * 매물 목록 응답에서 이 listing_id를 찾아 희망가·최근 거래가·원래 결제가 3층과
 * 남은 기간·횟수·회당 가격, 센터 조건 요약을 실제 값만 보여 준다.
 */
import Link from "next/link";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";
import { CenterTerms, PriceLayers, listingFacts, listingTitle, listingWhere, useMarketListing } from "@/components/market/market-parts";
import { formatCount, formatDateKo, formatKrw } from "@/lib/v2-format";

export function ListingPostClient({ id }: { id: string }) {
  const { state, retry } = useMarketListing(id);

  return (
    <V2Shell tab current="/market" back="/market" width="mid" title="판매글">
      {state.kind === "loading" && <p className="v2-p" role="status">판매글을 불러오고 있어요.</p>}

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
          <h2>이 판매글을 찾을 수 없어요</h2>
          <p>이미 넘어갔거나 비공개로 바뀐 매물일 수 있어요. 없는 매물을 채워 보여 드리지 않아요.</p>
          <div className="v2-row" style={{ justifyContent: "center", marginTop: 16 }}>
            <Link className="v2-btn" href="/market">장터로 가기</Link>
          </div>
        </div>
      )}

      {state.kind === "ready" && (() => {
        const l = state.listing;
        const facts = listingFacts(l);
        return (
          <>
            <header className="v2-pagehead">
              <h1 className="v2-h1">{listingTitle(l)}</h1>
              <p className="v2-lead">{l.industry} · {listingWhere(l) || "지역 모름"}</p>
            </header>

            <div className="v2-row" style={{ marginBottom: 4 }}>
              <Sticker tone="lime">서로 OK해야 넘어가요</Sticker>
            </div>

            <section aria-label="가격 비교" style={{ marginTop: 24 }}>
              <h2 className="v2-h3">가격을 나눠서 봐요</h2>
              <PriceLayers listing={l} />
            </section>

            <section className="v2-sec" aria-label="남은 기간과 횟수">
              <h2 className="v2-h3">남은 기간·횟수</h2>
              {facts.length === 0 ? (
                <p className="v2-p">남은 횟수·만료일이 적혀 있지 않아요. 판매자에게 확인해 주세요.</p>
              ) : (
                <ul className="v2-altnotes">
                  {facts.map((f) => <li key={f} className="v2-p">{f}</li>)}
                </ul>
              )}
              {l.remaining_sessions !== null && l.remaining_sessions !== undefined && l.total_sessions ? (
                <p className="v2-cap">총 {formatCount(l.total_sessions)}회 중 {formatCount(l.total_sessions - l.remaining_sessions)}회 썼어요.</p>
              ) : null}
              {l.created_at && <p className="v2-cap">올린 날 {formatDateKo(l.created_at)}</p>}
            </section>

            <section className="v2-sec" aria-label="센터 양도 조건">
              <h2 className="v2-h3">센터 양도 조건</h2>
              <CenterTerms listing={l} />
            </section>

            {l.description && (
              <section className="v2-sec" aria-label="판매자 한마디">
                <h2 className="v2-h3">판매자 한마디</h2>
                <p className="v2-p">{l.description}</p>
              </section>
            )}

            {l.flags.length > 0 && (
              <div className="v2-row v2-mt12" style={{ flexWrap: "wrap" }}>
                {l.flags.map((f) => <span key={f.code} className="v2-badge v2-badge--amber">{f.label}</span>)}
              </div>
            )}

            <div className="v2-form__actions v41-stack">
              {l.is_mine ? (
                <Link className="v2-btn v2-btn--block" href="/market/deals">내 매물 관리하기</Link>
              ) : l.is_public ? (
                <Link className="v2-btn v2-btn--block" href={`/market/listings/${encodeURIComponent(l.listing_id)}/apply`}>신청하기</Link>
              ) : (
                <p className="v2-p">지금은 신청을 받지 않는 매물이에요.</p>
              )}
              <Link className="v2-btn v2-btn--outline v2-btn--block" href={`/market/listings/${encodeURIComponent(l.listing_id)}/detail`}>찜·신고·자세히 보기</Link>
            </div>
            <p className="v2-micro v2-mt12">희망가는 판매자가 적은 금액이에요. 실제 거래 가격과 다를 수 있어요. {l.price_per_session ? `회당 ${formatKrw(l.price_per_session)}은 남은 횟수로 나눈 값이에요.` : ""}</p>
          </>
        );
      })()}
    </V2Shell>
  );
}
