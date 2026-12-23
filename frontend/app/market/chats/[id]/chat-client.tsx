"use client";
/**
 * /market/chats/[id] — 거래 대화 (UI05-08, v4.1).
 * 장터 채팅 API가 없어 대화를 지어내지 않는다. 합의·인계 시트로 핵심 흐름만 안내한다.
 */
import Link from "next/link";
import { V2Shell } from "@/components/v2";

export function MarketChatClient({ id }: { id: string }) {
  return (
    <V2Shell tab current="/market" back="/market" width="mid" title="거래 대화">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 거래 대화</span>
        <h1 className="v2-h1">거래 대화는 아직 여기서 나눌 수 없어요</h1>
        <p className="v2-lead">대화 내용을 지어내지 않았어요. 합의와 인계는 단계별 화면에서 서로 같은 내용으로 확인해요.</p>
      </header>

      {id && <p className="v2-cap">거래 번호 <span className="v2-num">{id}</span></p>}

      <div className="v2-notice v2-notice--info v2-mt12" role="note">
        <b>대신 이렇게 이어서 해요</b>
        <span>신청 → 양측 동의(합의) → 인계 순서로, 금액과 양도비를 같은 화면에서 확인해요. 연락처는 서로 합의하기 전에는 보이지 않아요.</span>
      </div>

      <div className="v2-form__actions v41-stack">
        <Link className="v2-btn v2-btn--block" href={`/market/deals/${encodeURIComponent(id || "unknown")}`}>합의 내용 보기</Link>
        <Link className="v2-btn v2-btn--outline v2-btn--block" href="/market">장터로 돌아가기</Link>
      </div>
    </V2Shell>
  );
}
