"use client";
/**
 * /market/deals/[id] — 거래 하나의 신청 수락과 가격 합의 (UI05-09, v4.1). id = application_id.
 * 구매자가 금액을 제안하면 정해진 규칙으로 합의안을 계산하고, 두 사람이 각자 승인해야 확정된다.
 * 상대방 몫의 버튼은 보여 주지 않는다(서버도 거절한다).
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";
import { DealSteps, ErrorNotice, listingTitle, listingWhere, otherRole, roleLabel, useMarketAction } from "@/components/market/market-parts";
import { v2Api, type DealRole, type MarketNegotiation } from "@/lib/v2-api";
import { formatKrw } from "@/lib/v2-format";
import { useDeal } from "./use-deal";

export function MarketDealClient({ id }: { id: string }) {
  const router = useRouter();
  const { data, error, reload } = useDeal(id);
  const { busy, error: actionError, run } = useMarketAction();

  const act = (job: () => Promise<unknown>) => void run(async () => { await job(); reload(); });
  const app = data?.application;
  const deal = data?.negotiation ?? null;
  const listing = app?.listing ?? null;
  const asking = listing?.asking_price ?? listing?.price ?? null;
  const open = listing?.is_public === true;
  const step = data?.handover?.completed ? 4 : data?.handover || deal?.is_final ? 3 : app?.status === "accepted" ? 2 : 1;
  // 희망가가 없는 매물은 가격 협의를 할 수 없어 대화로 정하고 바로 인계로 간다
  const canHandover = app?.status === "accepted" && (!!data?.handover || deal?.is_final || (open && asking === null));

  function goHandover() {
    if (!app) return;
    void run(async () => {
      if (!data?.handover) await v2Api.openHandover({ listing_id: app.listing_id, application_id: app.application_id });
      router.push(`/market/deals/${encodeURIComponent(id)}/handover`);
    });
  }

  return (
    <V2Shell tab current="/market" back="/market/deals" width="mid" title="거래">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 거래</span>
        <h1 className="v2-h1">{listing ? listingTitle(listing) : "거래 진행 상황"}</h1>
        {app && <p className="v2-lead">나는 {roleLabel(app.my_role)}예요{listing ? ` · ${listingWhere(listing)}` : ""}</p>}
      </header>

      <ErrorNotice error={error} onRetry={reload} />
      {!data && !error && <p className="v2-p" role="status">거래를 불러오고 있어요.</p>}

      {data && app && (
        <>
          <DealSteps now={step} />
          <div className="v2-row" style={{ marginTop: 14 }}><Sticker tone="sun">서로 OK해야 넘어가요</Sticker></div>

          <section className="v2-sec" aria-label="신청">
            <h2 className="v2-h3">신청</h2>
            <p className="v2-p">
              {app.status === "pending" && (app.my_role === "seller" ? "이 신청을 수락하면 대화와 가격 협의를 시작해요." : "판매자의 답을 기다리고 있어요. 수락하면 알림으로 알려 드려요.")}
              {app.status === "accepted" && "판매자가 신청을 수락했어요."}
              {app.status === "rejected" && "이 신청은 거절되어 끝났어요."}
            </p>
            {app.message && <p className="v2-notice v2-notice--info v2-mt8"><b>{app.my_role === "buyer" ? "내가 남긴 말" : "구매자가 남긴 말"}</b><span>{app.message}</span></p>}
            {app.status === "pending" && app.my_role === "seller" && (
              <div className="v2-row v2-mt12">
                <button type="button" className="v2-btn" disabled={busy || !open} onClick={() => act(() => v2Api.acceptApplication(id))}>수락하기</button>
                <button type="button" className="v2-btn v2-btn--outline" disabled={busy} onClick={() => act(() => v2Api.rejectApplication(id))}>거절하기</button>
              </div>
            )}
            {app.chat_id && <div className="v2-row v2-mt12"><Link className="v2-btn v2-btn--outline v2-btn--sm" href={`/market/chats/${encodeURIComponent(app.chat_id)}`}>거래 대화 열기</Link></div>}
          </section>

          {app.status === "accepted" && (
            <section className="v2-sec" aria-label="가격 합의">
              <h2 className="v2-h3">가격 합의</h2>
              {asking === null && !deal ? (
                <p className="v2-p">{listing ? "희망가가 없는 매물이라 여기서 금액을 협의할 수 없어요. 거래 대화에서 금액을 정해 주세요." : "매물을 더 이상 볼 수 없어요."}</p>
              ) : (
                <>
                  {deal && <NegotiationView deal={deal} busy={busy} open={open} onAnswer={(ok) => act(() => v2Api.answerNegotiation(deal.negotiation_id, ok))} />}
                  {(!deal || deal.status === "declined") && (
                    app.my_role === "seller" ? (
                      <p className="v2-p">구매자가 금액을 제안하면 여기에 합의안이 나와요. 희망가는 {formatKrw(asking ?? 0)}이에요.</p>
                    ) : open ? (
                      <OfferForm asking={asking ?? 0} busy={busy} onOffer={(price) => act(() => v2Api.startNegotiation({ listing_id: app.listing_id, application_id: id, buyer_max_budget: price }))} />
                    ) : (
                      <p className="v2-p">판매자가 공개를 멈췄거나 이미 넘어간 매물이라 새로 제안할 수 없어요.</p>
                    )
                  )}
                </>
              )}
            </section>
          )}

          <ErrorNotice error={actionError} />

          <div className="v2-form__actions v41-stack">
            {canHandover && <button type="button" className="v2-btn v2-btn--block" disabled={busy} onClick={goHandover}>{data.handover?.completed ? "인계 기록 보기" : "인계 단계로 가기"}</button>}
            <Link className="v2-btn v2-btn--outline v2-btn--block" href="/market/deals">내 거래로 돌아가기</Link>
          </div>
          <p className="v2-micro v2-mt12">떼돈은 돈을 대신 받거나 보내지 않아요. 실제 양도 가능 여부·수수료·명의 변경은 센터의 최신 약관과 확인에 따라요.</p>
        </>
      )}
    </V2Shell>
  );
}

function OfferForm({ asking, busy, onOffer }: { asking: number; busy: boolean; onOffer: (price: number) => void }) {
  const [text, setText] = useState("");
  const price = text ? Number(text) : 0;
  const over = price > asking;
  function submit(e: FormEvent) {
    e.preventDefault();
    if (price > 0 && !over) onOffer(price);
  }
  return (
    <form className="v2-form" onSubmit={submit}>
      <div className="v2-field">
        <label className="v2-label" htmlFor="offer-price">제안할 금액 (원)</label>
        <input id="offer-price" className="v2-input" inputMode="numeric" value={text} maxLength={10} disabled={busy} placeholder={`희망가 ${formatKrw(asking)}`} onChange={(e) => setText(e.target.value.replace(/[^\d]/g, ""))} />
        <p className="v2-help">제안한 금액은 판매자에게 보여요. 희망가와 제안 금액 사이에서 정해진 규칙으로 합의안을 계산해요. 합의안이 제안 금액보다 높을 수 있고, 마음에 들지 않으면 거절하면 돼요.</p>
        {over && <p className="v2-help v2-errtext" role="alert">희망가보다 높은 금액은 제안할 필요가 없어요.</p>}
      </div>
      <button type="submit" className="v2-btn v2-btn--block v2-mt8" disabled={busy || price <= 0 || over}>{busy ? "제안하는 중…" : "이 금액으로 제안하기"}</button>
    </form>
  );
}

function NegotiationView({ deal, busy, open, onAnswer }: { deal: MarketNegotiation; busy: boolean; open: boolean; onAnswer: (approve: boolean) => void }) {
  const mine = deal.my_role;
  const state = (role: DealRole) => (deal.approved[role] ? "승인했어요" : deal.status === "declined" ? "승인하지 않았어요" : "아직이에요");
  return (
    <>
      <div className="v41-doc-ledger">
        <div className="v41-doc-row"><span className="k">희망가</span><span className="v">{deal.asking_price === null ? "가격 미정" : formatKrw(deal.asking_price)}</span></div>
        <div className="v41-doc-row"><span className="k">{deal.is_final ? "합의한 금액" : "합의안"}</span><span className="v"><b>{formatKrw(deal.agreed_price ?? deal.proposed_price)}</b></span></div>
        <div className="v41-doc-row"><span className="k">나 ({roleLabel(mine)})</span><span className="v">{state(mine)}</span></div>
        <div className="v41-doc-row"><span className="k">상대방 ({roleLabel(otherRole(mine))})</span><span className="v">{state(otherRole(mine))}</span></div>
      </div>
      <details className="v41-fold v2-mt8">
        <summary>합의안이 나온 과정 <span className="chev">보기</span></summary>
        <div className="in">{deal.messages.map((m, i) => <p key={i} className="v2-cap">{m.from === "seller_agent" ? "판매자 쪽" : m.from === "buyer_agent" ? "구매자 쪽" : "정리"} · {m.message}</p>)}</div>
      </details>
      {deal.status === "agreed" && <p className="v2-notice v2-notice--success v2-mt12" role="status"><b>양쪽이 모두 승인해 금액이 확정됐어요</b></p>}
      {deal.status === "declined" && <p className="v2-notice v2-notice--amber v2-mt12" role="status"><b>합의안이 거절됐어요</b><span>구매자가 다른 금액으로 다시 제안할 수 있어요.</span></p>}
      {deal.status === "pending_human_approval" && (
        <div className="v2-mt12">
          {!open && <p className="v2-p">지금은 거래할 수 없는 매물이라 승인할 수 없어요.</p>}
          {deal.approved[mine] && <p className="v2-p" role="status">승인했어요. 상대방이 승인하면 확정돼요.</p>}
          <div className="v2-row v2-mt8">
            {!deal.approved[mine] && <button type="button" className="v2-btn" disabled={busy || !open} onClick={() => onAnswer(true)}>{formatKrw(deal.proposed_price)}에 동의하기</button>}
            <button type="button" className="v2-btn v2-btn--outline" disabled={busy} onClick={() => onAnswer(false)}>{deal.approved[mine] ? "동의 거두고 거절하기" : "거절하기"}</button>
          </div>
        </div>
      )}
    </>
  );
}
