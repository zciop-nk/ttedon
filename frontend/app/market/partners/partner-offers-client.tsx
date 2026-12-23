"use client";
/**
 * /market/partners — B14 제휴 표시 · B15 제휴 클릭·예약 기록.
 * GET  /api/market/partner-offers → '제휴' 라벨·고지가 붙은 제휴 항목 목록
 * POST /api/market/partner-offers/{id}/clicks  → 링크를 열기 전에 클릭 기록
 * POST /api/market/partner-offers/{id}/bookings → '예약했다고 알려주기' 기록(멱등키)
 * POST /api/market/partner-offers/{id}/stats 는 기록 뒤 통계를 다시 읽어 보여 준다.
 */
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { V2Shell } from "@/components/v2";
import { ErrorNotice, useMarketAction } from "@/components/market/market-parts";
import {
  PARTNER_DISCLOSURE,
  PARTNER_SORT_NOTE,
  bookingKey,
  openPartnerOffer,
  partnerOfferView,
  recordPartnerBooking,
  statsLabel,
} from "@/lib/partner-offers";
import { describeV2Error, v2Api, type PartnerOffer, type PartnerStats, type V2ErrorInfo } from "@/lib/v2-api";
import { browserVisitorId } from "@/lib/visitor";

type Load = { kind: "loading" } | { kind: "ready"; offers: PartnerOffer[]; disclosure: string } | { kind: "error"; error: V2ErrorInfo };

export function PartnerOffersClient() {
  const [state, setState] = useState<Load>({ kind: "loading" });
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((n) => n + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    v2Api
      .listPartnerOffers({ signal: controller.signal })
      .then((out) => {
        if (controller.signal.aborted) return;
        setState({ kind: "ready", offers: out.items, disclosure: out.disclosure || PARTNER_DISCLOSURE });
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setState({ kind: "error", error: describeV2Error(err) });
      });
    return () => controller.abort();
  }, [tick]);

  return (
    <V2Shell tab current="/market" width="mid" title="제휴 혜택" back="/market">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 제휴 고지</span>
        <h1 className="v2-h1">제휴 혜택</h1>
        <p className="v2-lead">
          제휴 항목에는 항상 <b>제휴</b> 표시와 수수료 고지를 붙여요. 가격·조건은 업체 안내가 기준이에요.
        </p>
      </header>

      <div className="v2-notice v2-notice--amber" role="note" data-partner-disclosure="true">
        <b>제휴 고지</b>
        <span>{state.kind === "ready" ? state.disclosure : PARTNER_DISCLOSURE}</span>
      </div>
      <p className="v2-micro v2-mt8">{PARTNER_SORT_NOTE}</p>

      {state.kind === "loading" && (
        <p className="v2-p v2-mt16" role="status" aria-live="polite">제휴 항목을 불러오고 있어요.</p>
      )}
      {state.kind === "error" && (
        <div className="v2-mt16">
          <ErrorNotice error={state.error} onRetry={reload} />
        </div>
      )}
      {state.kind === "ready" && state.offers.length === 0 && (
        <div className="v2-state v2-mt16" role="status">
          <h2>아직 등록된 제휴 항목이 없어요</h2>
          <p>제휴 항목이 등록되면 이 화면에 &lsquo;제휴&rsquo; 표시와 함께 보여 드려요.</p>
        </div>
      )}
      {state.kind === "ready" && state.offers.length > 0 && (
        <div className="v2-mt16">
          {state.offers.map((offer) => (
            <PartnerOfferCard key={offer.offer_id} offer={offer} />
          ))}
        </div>
      )}

      <div className="v2-row v2-mt24">
        <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/market">
          장터로 돌아가기
        </Link>
      </div>
    </V2Shell>
  );
}

function PartnerOfferCard({ offer }: { offer: PartnerOffer }) {
  const view = partnerOfferView(offer);
  const { busy, error, run } = useMarketAction();
  const [note, setNote] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [stats, setStats] = useState<PartnerStats | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  async function refreshStats() {
    try {
      setStats(await v2Api.getPartnerStats(offer.offer_id));
    } catch {
      // 통계를 못 읽어도 기록한 사실은 그대로 보여 준다
    }
  }

  function openLink() {
    void run(async () => {
      setActionError(null);
      const out = await openPartnerOffer(v2Api, offer, browserVisitorId(), (url) =>
        window.open(url, "_blank", "noopener,noreferrer"),
      );
      setMessage(out.message);
      if (out.ok) void refreshStats();
    });
  }

  function book() {
    void run(async () => {
      setActionError(null);
      const out = await recordPartnerBooking(v2Api, offer, browserVisitorId(), bookingKey(offer.offer_id, browserVisitorId()), note);
      setMessage(out.message);
      if (out.ok) {
        setNote("");
        void refreshStats();
      } else {
        setActionError(out.message);
      }
    });
  }

  return (
    <article className="v2-listing" data-partner-offer={offer.offer_id} data-affiliate={view.badge ? "true" : "false"}>
      <div className="v2-listing__top">
        <div className="v2-listing__main">
          <div className="v2-row" style={{ gap: 6, flexWrap: "wrap" }}>
            {view.badge && <span className="v2-badge v2-badge--amber" data-affiliate-label="제휴">{view.badge}</span>}
            <span className="v2-cap">{view.regionLine}</span>
          </div>
          <h2 className="v2-listing__name">{view.title}</h2>
          <p className="v2-listing__meta">{view.vendorLine}</p>
        </div>
        <div className="v2-listing__price v2-num">{view.priceLabel}</div>
      </div>

      {view.disclosure && <p className="v2-micro v2-mt8">{view.disclosure}</p>}

      <div className="v2-row v2-mt12" style={{ flexWrap: "wrap" }}>
        {view.link && (
          <button type="button" className="v2-btn v2-btn--sm" disabled={busy} onClick={openLink} data-partner-action="click">
            {view.badge ? "제휴 링크로 보기" : "업체에서 보기"}
          </button>
        )}
        <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" disabled={busy} onClick={book} data-partner-action="booking">
          예약했다고 알려주기
        </button>
      </div>

      {view.link && (
        <p className="v2-micro v2-mt8">링크를 누르면 제휴 클릭으로 기록돼요. 요금·예약 조건은 업체 페이지에서 확인해 주세요.</p>
      )}

      <details className="v2-mt8">
        <summary className="v2-cap">예약 메모 남기기 (선택)</summary>
        <div className="v2-field v2-mt8">
          <label className="v2-label" htmlFor={`note-${offer.offer_id}`}>예약 메모</label>
          <input
            id={`note-${offer.offer_id}`}
            className="v2-input"
            value={note}
            maxLength={200}
            placeholder="예) 토요일 오전 10시 예약"
            onChange={(e) => setNote(e.target.value)}
          />
          <p className="v2-help">개인정보(연락처 등)는 적지 마세요. 메모는 다른 사용자에게 보이지 않아요.</p>
        </div>
      </details>

      <ErrorNotice error={error} />
      {actionError && <div className="v2-notice v2-mt12" role="alert"><b>기록하지 못했어요</b><span>{actionError}</span></div>}
      {message && <p className="v2-cap v2-mt8" role="status">{message}</p>}
      {stats && <p className="v2-cap v2-mt8" data-partner-stats="true">{statsLabel(stats)}</p>}
    </article>
  );
}
