"use client";
/**
 * /market/deals/[id] — 합의 (UI05-09, v4.1).
 * 합의·신청을 저장하는 API가 아직 없어 금액·양도비·인계 방법을 지어내지 않는다.
 * 거래 단계(신청 → 양측 동의 → 인계)와 같은 내용으로 확인하는 절차만 안내한다.
 */
import Link from "next/link";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";

export function MarketDealClient({ id }: { id: string }) {
  return (
    <V2Shell tab current="/market" back="/market" width="mid" title="합의">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 합의</span>
        <h1 className="v2-h1">같은 내용으로 확인하기</h1>
        <p className="v2-lead">양쪽이 같은 금액·양도비·인계 방법을 확인해야 다음 단계로 넘어가요.</p>
      </header>

      <ol className="v41-steps" aria-label="거래 단계 안내">
        <li className="v41-step done"><span className="v41-step__n">1</span><span>신청</span></li>
        <li className="v41-step now"><span className="v41-step__n">2</span><span>양측 동의</span></li>
        <li className="v41-step"><span className="v41-step__n">3</span><span>인계</span></li>
      </ol>

      <div className="v2-row" style={{ marginTop: 14 }}>
        <Sticker tone="sun">서로 OK해야 넘어가요</Sticker>
      </div>

      <div className="v2-notice v2-notice--amber v2-mt12" role="note">
        <b>진행 중인 합의를 불러올 수 없어요</b>
        <span>합의 접수 기능이 아직 연결되지 않아 금액과 양도비를 지어내지 않았어요. 거래 번호 {id}는 아직 서버에 없어요.</span>
      </div>

      <section className="v2-sec" aria-label="합의에서 정하는 것">
        <h2 className="v2-h3">합의에서 정하는 것</h2>
        <div className="v41-doc-ledger">
          <div className="v41-doc-row"><span className="k">양도 금액</span><span className="v">매물의 판매 희망가를 기준으로 정해요</span></div>
          <div className="v41-doc-row"><span className="k">양도비</span><span className="v">누가 낼지 정해요</span></div>
          <div className="v41-doc-row"><span className="k">인계 방법</span><span className="v">센터 방문·명의 변경 일정을 정해요</span></div>
        </div>
        <p className="v2-micro v2-mt8">실제 양도 가능 여부·수수료·명의 변경은 센터의 최신 약관과 확인에 따라요.</p>
      </section>

      <div className="v2-form__actions v41-stack">
        <Link className="v2-btn v2-btn--outline v2-btn--block" href={`/market/deals/${encodeURIComponent(id || "unknown")}/handover`}>인계 화면 미리 보기</Link>
        <Link className="v2-btn v2-btn--outline v2-btn--block" href="/market">장터로 돌아가기</Link>
      </div>
    </V2Shell>
  );
}
