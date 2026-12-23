"use client";
/**
 * /market/listings/[id]/apply — 신청 (UI05-07, v4.1).
 * 신청 접수 API가 아직 없어 신청이 전송되지 않는다는 사실을 먼저 밝히고, 버튼을 잠근다.
 * 매물 요약은 실제 목록에서 찾은 값만 보여 준다.
 */
import Link from "next/link";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";
import { listingTitle, listingWhere, useMarketListing } from "@/components/market/market-parts";
import { formatKrw } from "@/lib/v2-format";

export function ListingApplyClient({ id }: { id: string }) {
  const { state, retry } = useMarketListing(id);

  return (
    <V2Shell tab current="/market" back={id ? `/market/listings/${encodeURIComponent(id)}/detail` : "/market"} width="mid" title="신청">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 신청</span>
        <h1 className="v2-h1">이 매물에 신청할까요?</h1>
        <p className="v2-lead">신청하면 판매자에게 내 조건이 전해지고, 양쪽이 같은 내용으로 확인해야 다음 단계로 넘어가요.</p>
      </header>

      <ol className="v41-steps" aria-label="거래 단계">
        <li className="v41-step now"><span className="v41-step__n">1</span><span>신청</span></li>
        <li className="v41-step"><span className="v41-step__n">2</span><span>양측 동의</span></li>
        <li className="v41-step"><span className="v41-step__n">3</span><span>인계</span></li>
      </ol>

      <div className="v2-row" style={{ marginTop: 14 }}>
        <Sticker tone="sun">서로 OK해야 넘어가요</Sticker>
      </div>

      {state.kind === "loading" && <p className="v2-p v2-mt12" role="status">매물을 불러오고 있어요.</p>}
      {state.kind === "error" && (
        <div className="v2-notice v2-mt12" role="alert">
          <b>{state.error.title}</b><span>{state.error.detail}</span>
          <div className="v2-row v2-mt8"><button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={retry}>다시 불러오기</button></div>
        </div>
      )}
      {state.kind === "notfound" && (
        <div className="v2-state">
          <h2>신청할 매물을 찾을 수 없어요</h2>
          <p>이미 넘어갔거나 비공개로 바뀐 매물이에요. 신청을 지어내 보내지 않아요.</p>
          <Link className="v2-btn" href="/market" style={{ marginTop: 16 }}>장터로 가기</Link>
        </div>
      )}

      {state.kind === "ready" && (() => {
        const l = state.listing;
        const asking = l.asking_price ?? l.price ?? null;
        return (
          <>
            <section className="v2-mt12" aria-label="신청할 매물">
              <div className="v2-row">
                <span className="v2-badge v2-badge--neutral">{l.industry}</span>
                <span className="v2-cap">{listingWhere(l) || "지역 미기재"}</span>
              </div>
              <h2 className="v2-h2 v2-mt8">{listingTitle(l)}</h2>
              <p className="v2-p">희망가 {asking === null ? "가격 미정" : formatKrw(asking)}{l.remaining_sessions !== null && l.remaining_sessions !== undefined ? ` · 남은 ${l.remaining_sessions}회` : ""}</p>
            </section>

            <div className="v2-notice v2-notice--amber v2-mt16" role="note" id="apply-hold">
              <b>신청 접수 기능은 아직 연결되지 않았어요</b>
              <span>지금은 버튼을 눌러도 신청이 전송되지 않아요. 금액이나 동의 내용을 지어내지 않아요.</span>
            </div>

            <div className="v2-form__actions v41-stack">
              <button type="button" className="v2-btn v2-btn--block" disabled aria-describedby="apply-hold">신청 보내기 (준비 중)</button>
              <Link className="v2-btn v2-btn--outline v2-btn--block" href="/check/listing">양도 전 점검 먼저 하기</Link>
              <Link className="v2-btn v2-btn--outline v2-btn--block" href={`/market/listings/${encodeURIComponent(l.listing_id)}/detail`}>매물 상세로 돌아가기</Link>
            </div>
            <p className="v2-micro v2-mt12">신청 전에 센터 양도 조건과 남은 기간을 꼭 확인해 주세요.</p>
          </>
        );
      })()}
    </V2Shell>
  );
}
