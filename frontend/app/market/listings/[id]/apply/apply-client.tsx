"use client";
/**
 * /market/listings/[id]/apply — 신청 (UI05-07, v4.1).
 * POST /api/market/listings/{id}/applications. 서버가 접수했을 때만 거래 화면으로 넘어간다.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";
import { DealSteps, ErrorNotice, listingTitle, listingWhere, useMarketAction, useMarketListing } from "@/components/market/market-parts";
import { v2Api } from "@/lib/v2-api";
import { formatKrw } from "@/lib/v2-format";

export function ListingApplyClient({ id }: { id: string }) {
  const router = useRouter();
  const { state, retry } = useMarketListing(id);
  const { busy, error, run } = useMarketAction();
  const [message, setMessage] = useState("");

  function submit(e: FormEvent) {
    e.preventDefault();
    void run(async () => {
      const made = await v2Api.applyToListing(id, message.trim() || undefined);
      router.push(`/market/deals/${encodeURIComponent(made.application_id)}`);
    });
  }

  return (
    <V2Shell tab current="/market" back={id ? `/market/listings/${encodeURIComponent(id)}/detail` : "/market"} width="mid" title="신청">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 신청</span>
        <h1 className="v2-h1">이 매물에 신청할까요?</h1>
        <p className="v2-lead">신청하면 판매자에게 알림이 가요. 판매자가 수락하면 대화와 가격 협의를 시작할 수 있어요.</p>
      </header>

      <DealSteps now={1} />
      <div className="v2-row" style={{ marginTop: 14 }}>
        <Sticker tone="sun">서로 OK해야 넘어가요</Sticker>
      </div>

      {state.kind === "loading" && <p className="v2-p v2-mt12" role="status">매물을 불러오고 있어요.</p>}
      {state.kind === "error" && <ErrorNotice error={state.error} onRetry={retry} />}
      {state.kind === "notfound" && (
        <div className="v2-state">
          <h2>신청할 매물을 찾을 수 없어요</h2>
          <p>이미 넘어갔거나 비공개로 바뀐 매물이에요.</p>
          <Link className="v2-btn" href="/market" style={{ marginTop: 16 }}>장터로 가기</Link>
        </div>
      )}

      {state.kind === "ready" && (() => {
        const l = state.listing;
        const asking = l.asking_price ?? l.price ?? null;
        const detail = `/market/listings/${encodeURIComponent(l.listing_id)}/detail`;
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

            {l.is_mine || !l.is_public ? (
              <div className="v2-notice v2-notice--info v2-mt16" role="note">
                <b>{l.is_mine ? "내가 올린 매물이에요" : "지금은 신청을 받지 않는 매물이에요"}</b>
                <span>{l.is_mine ? "들어온 신청은 ‘내 거래’에서 볼 수 있어요." : "이미 넘어갔거나 판매자가 공개를 멈췄어요."}</span>
                <div className="v2-row v2-mt8"><Link className="v2-btn v2-btn--outline v2-btn--sm" href="/market/deals">내 거래 보기</Link></div>
              </div>
            ) : (
              <form className="v2-form v2-mt16" onSubmit={submit}>
                <div className="v2-field">
                  <label className="v2-label" htmlFor="apply-message">판매자에게 남길 말 (선택)</label>
                  <textarea id="apply-message" className="v2-textarea v2-textarea--short" value={message} maxLength={500} disabled={busy} placeholder="예) 평일 저녁에 센터에서 만날 수 있어요." onChange={(e) => setMessage(e.target.value)} />
                  <p className="v2-help">전화번호·메신저 아이디는 적지 마세요. 가릴 수 없는 연락처가 있으면 신청이 접수되지 않아요.</p>
                </div>
                <ErrorNotice error={error} />
                <div className="v2-form__actions v41-stack">
                  <button type="submit" className="v2-btn v2-btn--block" disabled={busy}>{busy ? "신청하는 중…" : "신청 보내기"}</button>
                  <Link className="v2-btn v2-btn--outline v2-btn--block" href="/check/listing">양도 전 점검 먼저 하기</Link>
                  <Link className="v2-btn v2-btn--outline v2-btn--block" href={detail}>매물 상세로 돌아가기</Link>
                </div>
              </form>
            )}
            <p className="v2-micro v2-mt12">신청 전에 센터 양도 조건과 남은 기간을 꼭 확인해 주세요. 신청만으로 돈이 오가지 않아요.</p>
          </>
        );
      })()}
    </V2Shell>
  );
}
