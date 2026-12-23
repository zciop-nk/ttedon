"use client";
/**
 * /market/chats/[id] — 거래 대화 (UI05-08, v4.1).
 * GET/POST /api/market/chats/{id}/messages · POST …/block. 판매자와 구매자 두 사람만 볼 수 있다.
 * 화면이 보이는 동안 5초마다 새 메시지를 확인한다.
 */
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { V2Shell } from "@/components/v2";
import { ErrorNotice, listingTitle, otherRole, roleLabel, useMarketAction, useMarketData } from "@/components/market/market-parts";
import { v2Api } from "@/lib/v2-api";

const timeOf = (iso: string | null) => (iso ? new Date(iso).toLocaleString("ko-KR", { timeZone: "Asia/Seoul", month: "long", day: "numeric", hour: "numeric", minute: "2-digit" }) : "");

export function MarketChatClient({ id }: { id: string }) {
  const { data, error, reload } = useMarketData((signal) => v2Api.getConversation(id, { signal }), 5000);
  const send = useMarketAction();
  const block = useMarketAction();
  const [text, setText] = useState("");
  const [asking, setAsking] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const count = data?.items.length ?? 0;
  useEffect(() => { if (count) end.current?.scrollIntoView({ block: "nearest" }); }, [count]);

  const chat = data?.chat;
  const other = chat ? roleLabel(otherRole(chat.my_role)) : "상대방";

  function submit(e: FormEvent) {
    e.preventDefault();
    const body = text.trim();
    if (!body) return;
    void send.run(async () => { await v2Api.sendMessage(id, body); setText(""); reload(); });
  }

  return (
    <V2Shell tab current="/market" back={chat ? `/market/deals/${encodeURIComponent(chat.application_id)}` : "/market/deals"} width="mid" title="거래 대화">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 거래 대화</span>
        <h1 className="v2-h1">{chat ? `${other}와 나누는 대화` : "거래 대화"}</h1>
        {chat && <p className="v2-lead">{chat.listing ? listingTitle(chat.listing) : "지금은 볼 수 없는 매물"} · 나는 {roleLabel(chat.my_role)}예요</p>}
      </header>

      <div className="v2-notice v2-notice--info" role="note">
        <b>연락처는 보내지 않아요</b>
        <span>전화번호는 자동으로 가려지고, 가릴 수 없는 연락처가 있으면 메시지를 보내지 않아요. 선입금을 요구하면 신고해 주세요.</span>
      </div>

      <ErrorNotice error={error} onRetry={reload} />
      {!data && !error && <p className="v2-p v2-mt12" role="status">대화를 불러오고 있어요.</p>}

      {data && chat && (
        <>
          <section className="v41-chat" aria-label="대화 내용" aria-live="polite">
            {count === 0 && <p className="v2-p">아직 메시지가 없어요. 만날 시간이나 센터 양도 조건을 먼저 물어보세요.</p>}
            {data.items.map((m) => (
              <div key={m.message_id} className={`v41-chat__msg${m.is_mine ? " is-mine" : ""}`}>
                <span className="v2-cap">{m.is_mine ? "나" : other} · {timeOf(m.created_at)}</span>
                <p>{m.body}</p>
              </div>
            ))}
            <div ref={end} />
          </section>

          {chat.blocked ? (
            <div className="v2-notice v2-notice--amber v2-mt12" role="note">
              <b>{chat.blocked_by_me ? "내가 차단한 대화예요" : "더 이상 메시지를 보낼 수 없는 대화예요"}</b>
              <span>지난 대화는 볼 수 있지만 새 메시지는 보낼 수 없어요.</span>
            </div>
          ) : (
            <form className="v2-form v2-mt12" onSubmit={submit}>
              <div className="v2-field">
                <label className="v2-label" htmlFor="chat-text">메시지</label>
                <textarea id="chat-text" className="v2-textarea v2-textarea--short" value={text} maxLength={1000} disabled={send.busy} onChange={(e) => setText(e.target.value)} />
              </div>
              <ErrorNotice error={send.error} />
              <button type="submit" className="v2-btn v2-btn--block v2-mt8" disabled={send.busy || !text.trim()}>{send.busy ? "보내는 중…" : "보내기"}</button>
            </form>
          )}

          <div className="v2-form__actions v41-stack">
            <Link className="v2-btn v2-btn--outline v2-btn--block" href={`/market/deals/${encodeURIComponent(chat.application_id)}`}>합의 내용 보기</Link>
          </div>
          <div className="v2-row v2-mt12" style={{ flexWrap: "wrap" }}>
            <Link className="v2-btn v2-btn--sec v2-btn--sm" href={`/market/report?chat=${encodeURIComponent(chat.chat_id)}`}>대화 신고하기</Link>
            {!chat.blocked && !asking && <button type="button" className="v2-btn v2-btn--sec v2-btn--sm" onClick={() => setAsking(true)}>차단하기</button>}
          </div>
          {asking && !chat.blocked && (
            <div className="v2-notice v2-notice--amber v2-mt12" role="group" aria-label="차단 확인">
              <b>이 대화를 차단할까요?</b>
              <span>양쪽 모두 메시지와 가격 협의를 더 할 수 없고, 차단은 되돌릴 수 없어요.</span>
              <div className="v2-row v2-mt8">
                <button type="button" className="v2-btn v2-btn--sm" disabled={block.busy} onClick={() => void block.run(async () => { await v2Api.blockChat(id); setAsking(false); reload(); })}>{block.busy ? "차단하는 중…" : "차단하기"}</button>
                <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={() => setAsking(false)}>그만두기</button>
              </div>
            </div>
          )}
          <ErrorNotice error={block.error} />
        </>
      )}
    </V2Shell>
  );
}
