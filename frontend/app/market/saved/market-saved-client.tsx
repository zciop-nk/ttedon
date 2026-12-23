"use client";
/**
 * /market/saved — 찜한 매물 (UI05-06, v4.1).
 * 서버에 저장한 찜(/api/market/favorites)을 실제 공개 매물 목록과 맞춰 보여 준다.
 * 목록에서 사라진 찜은 지어내지 않고 "찾을 수 없는 매물 N건"으로만 밝힌다.
 */
import Link from "next/link";
import { useEffect, useState } from "react";
import { V2Shell } from "@/components/v2";
import { ErrorNotice, listingTitle, listingWhere, useSavedListings } from "@/components/market/market-parts";
import { describeV2Error, v2Api, type MarketListing, type V2ErrorInfo } from "@/lib/v2-api";
import { formatCount, formatKrw } from "@/lib/v2-format";

type Load = { kind: "loading" } | { kind: "ready"; items: MarketListing[] } | { kind: "error"; error: V2ErrorInfo };

export function MarketSavedClient() {
  const saved = useSavedListings();
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    v2Api
      .listListings({}, { signal: controller.signal })
      .then((res) => { if (!controller.signal.aborted) setLoad({ kind: "ready", items: res.items }); })
      .catch((err) => { if (!controller.signal.aborted) setLoad({ kind: "error", error: describeV2Error(err) }); });
    return () => controller.abort();
  }, [tick]);

  const items = load.kind === "ready" ? saved.ids.map((id) => load.items.find((x) => x.listing_id === id)).filter((x): x is MarketListing => !!x) : [];
  const missing = load.kind === "ready" ? saved.ids.length - items.length : 0;

  return (
    <V2Shell tab current="/market" back="/market" width="mid" title="찜한 매물">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 찜한 매물</span>
        <h1 className="v2-h1">나중에 다시 볼 매물</h1>
        <p className="v2-lead">로그인하면 찜이 계정에 저장돼요. 로그인하지 않으면 지금 쓰는 브라우저에서만 볼 수 있어요.</p>
      </header>

      <ErrorNotice error={saved.error} onRetry={saved.ready ? undefined : saved.retry} />
      {((!saved.ready && !saved.error) || load.kind === "loading") && <p className="v2-p" role="status">찜한 매물을 불러오고 있어요.</p>}

      {load.kind === "error" && (
        <div className="v2-notice" role="alert">
          <b>{load.error.title}</b>
          <span>{load.error.detail}</span>
          <div className="v2-row v2-mt8">
            <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={() => { setLoad({ kind: "loading" }); setTick((n) => n + 1); }}>다시 불러오기</button>
          </div>
        </div>
      )}

      {saved.ready && load.kind === "ready" && saved.ids.length === 0 && (
        <div className="v2-state">
          <h2>찜한 매물이 없어요</h2>
          <p>매물 상세에서 ‘찜하기’를 누르면 여기에 모여요.</p>
          <div className="v2-row" style={{ justifyContent: "center", marginTop: 16 }}>
            <Link className="v2-btn" href="/market">장터 둘러보기</Link>
          </div>
        </div>
      )}

      {saved.ready && load.kind === "ready" && saved.ids.length > 0 && (
        <>
          <div className="v2-row">
            <span className="v2-badge v2-badge--green">찜 {saved.ids.length}건</span>
          </div>
          {items.length === 0 ? (
            <>
              <div className="v2-notice v2-notice--amber v2-mt12" role="note">
                <b>찜한 매물 {missing}건을 지금 장터에서 찾을 수 없어요</b>
                <span>이미 넘어갔거나 비공개로 바뀌었을 수 있어요. 없는 매물을 채워 보여 드리지 않아요.</span>
              </div>
              <div className="v2-row v2-mt12">
                {saved.ids.map((id) => (
                  <button key={id} type="button" className="v2-btn v2-btn--outline v2-btn--sm" disabled={saved.busy} onClick={() => void saved.toggle(id)}>찜 목록에서 빼기</button>
                ))}
              </div>
              <Link className="v2-linkbtn v2-mt12" style={{ display: "inline-block" }} href="/market">장터 둘러보기</Link>
            </>
          ) : (
            <div className="v2-mt8">
              {items.map((l) => (
                <article key={l.listing_id} className="v2-listing">
                  <div className="v2-listing__top">
                    <div className="v2-listing__main">
                      <h2 className="v2-listing__name">
                        <Link href={`/market/listings/${encodeURIComponent(l.listing_id)}/detail`}>{listingTitle(l)}</Link>
                      </h2>
                      <p className="v2-listing__meta">
                        <span>{l.industry}</span>
                        <span>{listingWhere(l) || "지역 미기재"}</span>
                        {l.remaining_sessions !== null && l.remaining_sessions !== undefined && <span>남은 {formatCount(l.remaining_sessions)}회</span>}
                      </p>
                    </div>
                    <div className="v2-price">
                      <span className="v2-price__label">희망가</span>
                      {l.price !== null && l.price !== undefined ? formatKrw(l.price) : <span className="v2-price__none">가격 미정</span>}
                    </div>
                  </div>
                  <div className="v2-row v2-mt8" style={{ flexWrap: "wrap" }}>
                    <Link className="v2-btn v2-btn--outline v2-btn--sm" href={`/market/listings/${encodeURIComponent(l.listing_id)}/detail`}>상세 보기</Link>
                    <button type="button" className="v2-btn v2-btn--sec v2-btn--sm" disabled={saved.busy} onClick={() => void saved.toggle(l.listing_id)}>찜 해제</button>
                  </div>
                </article>
              ))}
              {missing > 0 && <p className="v2-micro v2-mt8">찜한 매물 중 {missing}건은 지금 장터에서 찾을 수 없어 표시하지 않았어요.</p>}
            </div>
          )}
        </>
      )}
    </V2Shell>
  );
}
