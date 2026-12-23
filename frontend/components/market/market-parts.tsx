"use client";
/**
 * 장터 하위 화면(판매글·매물 상세·찜·신청)이 같이 쓰는 조각.
 * 매물 단건 조회 전용 API가 없어 GET /api/market/listings 목록에서 listing_id로 찾는다.
 * 목록에서 못 찾으면 만들어 내지 않고 "찾을 수 없어요"로 끝낸다.
 */
import { useEffect, useRef, useState } from "react";
import { describeV2Error, v2Api, type DealRole, type MarketListing, type V2ErrorInfo } from "@/lib/v2-api";
import { dDayLabel, formatCount, formatDateKo, formatKrw } from "@/lib/v2-format";
import { SAVED_LISTING_KEY, parseSavedIds, serializeSavedIds } from "@/lib/v41-screens";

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
      .listListings({ status: "all" }, { signal: controller.signal })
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

/** 화면이 쓰는 서버 조회 하나. 실패하면 이전 값을 성공처럼 남기지 않고 오류를 준다. */
export function useMarketData<T>(fetcher: (signal: AbortSignal) => Promise<T>, pollMs = 0) {
  const [state, setState] = useState<{ data: T | null; error: V2ErrorInfo | null }>({ data: null, error: null });
  const [tick, setTick] = useState(0);
  const latest = useRef(fetcher);
  useEffect(() => { latest.current = fetcher; });
  useEffect(() => {
    const controller = new AbortController();
    const load = () =>
      latest.current(controller.signal)
        .then((data) => { if (!controller.signal.aborted) setState({ data, error: null }); })
        .catch((err) => { if (!controller.signal.aborted) setState({ data: null, error: describeV2Error(err) }); });
    void load();
    const timer = pollMs > 0 ? setInterval(() => { if (!document.hidden) void load(); }, pollMs) : null;
    return () => { controller.abort(); if (timer) clearInterval(timer); };
  }, [tick, pollMs]);
  return { ...state, reload: () => setTick((n) => n + 1) };
}

/** 버튼 하나의 전송 상태. 전송 중에는 다시 누르지 못하고, 실패하면 이유를 남긴다. */
export function useMarketAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<V2ErrorInfo | null>(null);
  async function run(job: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try { await job(); } catch (err) { setError(describeV2Error(err)); } finally { setBusy(false); }
  }
  return { busy, error, run };
}

export function ErrorNotice({ error, onRetry }: { error: V2ErrorInfo | null; onRetry?: () => void }) {
  if (!error) return null;
  return (
    <div className="v2-notice v2-mt12" role="alert">
      <b>{error.title}</b>
      <span>{error.detail}</span>
      {onRetry && <div className="v2-row v2-mt8"><button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={onRetry}>다시 불러오기</button></div>}
    </div>
  );
}

const readLocalSaved = () => { try { return parseSavedIds(window.localStorage.getItem(SAVED_LISTING_KEY)); } catch { return []; } };
const writeLocalSaved = (ids: string[]) => {
  try {
    if (ids.length) window.localStorage.setItem(SAVED_LISTING_KEY, serializeSavedIds(ids));
    else window.localStorage.removeItem(SAVED_LISTING_KEY);
  } catch { /* 저장소를 못 쓰면 옮길 찜도 없다 */ }
};

/**
 * 찜 목록 (서버 저장). 예전에 이 기기에만 저장한 찜은 처음 열 때 서버로 옮긴다.
 * 옮기지 못한 찜(이미 사라진 매물)은 지우지 않고 기기에 남겨 '찾을 수 없는 매물'로 센다.
 */
export function useSavedListings() {
  const [ids, setIds] = useState<string[]>([]);
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<V2ErrorInfo | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const opts = { signal: controller.signal };
    const local = readLocalSaved();
    (local.length ? v2Api.syncFavorites({ add: local }, opts) : v2Api.listFavorites(opts))
      .then((res) => {
        if (controller.signal.aborted) return;
        writeLocalSaved(res.failed);
        setIds([...new Set([...res.listing_ids, ...res.failed])]);
        setReady(true);
      })
      .catch((err) => { if (!controller.signal.aborted) setError(describeV2Error(err)); });
    return () => controller.abort();
  }, [tick]);
  /** 서버가 저장했을 때만 true. 실패하면 화면의 찜 상태를 바꾸지 않는다. */
  const toggle = async (id: string): Promise<boolean> => {
    if (busy) return false;
    setBusy(true);
    setError(null);
    try {
      const removing = ids.includes(id);
      const res = await v2Api.syncFavorites(removing ? { remove: [id] } : { add: [id] });
      if (res.failed.includes(id)) {
        setError({ status: 404, code: "listing_not_found", title: "찜하지 못했어요", detail: "이미 넘어갔거나 비공개로 바뀐 매물이에요.", disconnected: false });
        return false;
      }
      const local = readLocalSaved().filter((x) => x !== id);
      writeLocalSaved(local);
      setIds([...new Set([...res.listing_ids, ...local])]);
      return true;
    } catch (err) {
      setError(describeV2Error(err));
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { ids, ready, busy, error, toggle, retry: () => { setError(null); setTick((n) => n + 1); } };
}

/** 신청 → 양측 동의 → 인계. 3을 넘으면 모두 끝난 상태. */
export function DealSteps({ now }: { now: 1 | 2 | 3 | 4 }) {
  return (
    <ol className="v41-steps" aria-label="거래 단계">
      {["신청", "양측 동의", "인계"].map((label, i) => (
        <li key={label} className={`v41-step${i + 1 < now ? " done" : i + 1 === now ? " now" : ""}`} aria-current={i + 1 === now ? "step" : undefined}>
          <span className="v41-step__n">{i + 1}</span><span>{label}</span>
        </li>
      ))}
    </ol>
  );
}

export const roleLabel = (role: DealRole) => (role === "seller" ? "판매자" : "구매자");
export const otherRole = (role: DealRole): DealRole => (role === "seller" ? "buyer" : "seller");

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
  if (l.price_per_day !== null && l.price_per_day !== undefined) out.push(`하루 ${formatKrw(l.price_per_day)}`);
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
