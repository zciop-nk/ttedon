"use client";
/**
 * 장터 하위 화면(판매글·매물 상세·찜·신청)이 같이 쓰는 조각.
 * 매물 단건 조회 전용 API가 없어 GET /api/market/listings 목록에서 listing_id로 찾는다.
 * 목록에서 못 찾으면 만들어 내지 않고 "찾을 수 없어요"로 끝낸다.
 */
import { useEffect, useState } from "react";
import { describeV2Error, v2Api, type MarketListing, type V2ErrorInfo } from "@/lib/v2-api";
import { dDayLabel, formatCount, formatDateKo, formatKrw } from "@/lib/v2-format";
import { SAVED_LISTING_KEY, parseSavedIds, serializeSavedIds, toggleSavedId } from "@/lib/v41-screens";

export type ListingLoad =
  | { kind: "loading" }
  | { kind: "ready"; listing: MarketListing }
  | { kind: "notfound" }
  | { kind: "error"; error: V2ErrorInfo };

export function useMarketListing(id: string) {
  const [state, setState] = useState<ListingLoad>({ kind: "loading" });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    v2Api
      .listListings({}, { signal: controller.signal })
      .then((res) => {
        if (controller.signal.aborted) return;
        const hit = res.items.find((x) => x.listing_id === id);
        setState(hit ? { kind: "ready", listing: hit } : { kind: "notfound" });
      })
      .catch((err) => { if (!controller.signal.aborted) setState({ kind: "error", error: describeV2Error(err) }); });
    return () => controller.abort();
  }, [id, tick]);
  return { state, retry: () => { setState({ kind: "loading" }); setTick((n) => n + 1); } };
}

export function useSavedListings() {
  const [ids, setIds] = useState<string[]>([]);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => {
      try { setIds(parseSavedIds(window.localStorage.getItem(SAVED_LISTING_KEY))); } catch { setIds([]); }
      setReady(true);
    }, 0);
    return () => clearTimeout(t);
  }, []);
  const toggle = (id: string) => {
    setIds((cur) => {
      const next = toggleSavedId(cur, id);
      try { window.localStorage.setItem(SAVED_LISTING_KEY, serializeSavedIds(next)); } catch { /* 저장소를 못 쓰면 이 화면에서만 유지 */ }
      return next;
    });
  };
  return { ids, ready, toggle };
}

export function listingTitle(l: MarketListing): string {
  const biz = [l.business_name, l.branch].filter(Boolean).join(" ");
  return biz || `${l.industry} 양도 매물`;
}

export function listingWhere(l: MarketListing): string {
  return [l.region, l.district, l.neighborhood].filter(Boolean).join(" ");
}

/** 남은 기간·횟수·회당 가격 한 줄 요약 (없는 값은 건너뛰고 지어내지 않는다). */
export function listingFacts(l: MarketListing): string[] {
  const out: string[] = [];
  if (l.remaining_sessions !== null && l.remaining_sessions !== undefined) {
    out.push(`남은 ${formatCount(l.remaining_sessions)}회${l.total_sessions ? ` / 총 ${formatCount(l.total_sessions)}회` : ""}`);
  }
  if (l.expires_on) {
    out.push(`만료 ${formatDateKo(l.expires_on)}${l.days_left !== null && l.days_left !== undefined ? ` (${dDayLabel(l.days_left)})` : ""}`);
  }
  if (l.price_per_session !== null && l.price_per_session !== undefined) out.push(`회당 ${formatKrw(l.price_per_session)}`);
  if (l.price_per_month !== null && l.price_per_month !== undefined) out.push(`월당 ${formatKrw(l.price_per_month)}`);
  if (l.transfer_fee_known && l.transfer_fee !== null && l.transfer_fee !== undefined) out.push(`양도 수수료 ${formatKrw(l.transfer_fee)}`);
  return out;
}

/** 희망가 · 최근 거래가 · 원래 결제가를 3층으로 나눠 보여 준다. */
export function PriceLayers({ listing }: { listing: MarketListing }) {
  const asking = listing.asking_price ?? listing.price ?? null;
  const actual = listing.actual_price ?? null;
  return (
    <div className="v41-price-list" aria-label="가격 정보">
      <div className="v41-price-item">
        <span className="k">판매 희망가</span>
        <span className="v">{[asking === null ? <span key="none" className="none">가격 미정</span> : formatKrw(asking)]}<small>판매자가 적은 희망가예요</small></span>
      </div>
      <div className="v41-price-item">
        <span className="k">최근 거래가</span>
        <span className="v">{actual === null ? <span className="none">거래 기록 없음</span> : formatKrw(actual)}<small>{actual === null ? "확인된 거래가 없어요" : "거래 성사 가격"}</small></span>
      </div>
      <div className="v41-price-item">
        <span className="k">원래 결제가</span>
        <span className="v">{listing.original_price === null || listing.original_price === undefined ? <span className="none">미기재</span> : formatKrw(listing.original_price)}<small>처음 낸 금액이에요</small></span>
      </div>
    </div>
  );
}

/** 센터 양도 조건 — 점검에 붙은 요약만 보여 주고, 없으면 없다고 말한다. */
export function CenterTerms({ listing }: { listing: MarketListing }) {
  const attached = listing.check?.attached === true;
  const summary = (listing.check?.summary ?? {}) as Record<string, unknown>;
  const entries = Object.entries(summary).filter(([, v]) => typeof v === "string" || typeof v === "number" || typeof v === "boolean");
  if (!attached) {
    return <p className="v2-p">아직 센터 양도 조건을 점검하지 않은 매물이에요. 점검한 적이 없으면 조건을 지어내지 않아요.</p>;
  }
  return (
    <>
      <p className="v2-p">판매자가 점검한 조건이에요. 실제 양도 가능 여부·수수료·명의 변경은 센터의 최신 약관과 확인에 따라요.</p>
      {entries.length > 0 && (
        <div className="v41-doc-ledger">
          {entries.map(([k, v]) => <div className="v41-doc-row" key={k}><span className="k">{k}</span><span className="v">{String(v)}</span></div>)}
        </div>
      )}
    </>
  );
}
