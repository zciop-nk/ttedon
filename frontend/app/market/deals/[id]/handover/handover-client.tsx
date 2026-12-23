"use client";
/**
 * /market/deals/[id]/handover — 인계 (UI05-10, v4.1). id = application_id.
 * 항목 체크는 확인 버튼을 여는 화면 안내이고, 서버에는 '내가 인계를 확인했다'만 저장한다.
 * 두 사람이 각자 확인해야 거래가 끝난다.
 */
import Link from "next/link";
import { useState } from "react";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";
import { DealSteps, ErrorNotice, otherRole, roleLabel, useMarketAction } from "@/components/market/market-parts";
import { v2Api, type DealRole } from "@/lib/v2-api";
import { formatDateKo, formatKrw } from "@/lib/v2-format";
import { useDeal } from "../use-deal";

const CHECKS: Record<DealRole, { key: string; label: string; hint: string }[]> = {
  seller: [
    { key: "paid", label: "입금을 확인했어요", hint: "약속한 금액이 내 계좌에 들어왔는지 봐요" },
    { key: "name", label: "명의 변경을 확인했어요", hint: "센터에 새 이용자 이름으로 바뀌었는지 봐요" },
    { key: "fee", label: "양도비를 정산했어요", hint: "누가 내기로 했는지와 금액을 다시 봐요" },
  ],
  buyer: [
    { key: "name", label: "내 이름으로 바뀐 걸 확인했어요", hint: "센터에서 명의 변경과 남은 횟수를 직접 확인해요" },
    { key: "paid", label: "약속한 금액을 보냈어요", hint: "명의 변경을 확인하기 전에 전액을 먼저 보내지 마세요" },
    { key: "fee", label: "양도비를 정산했어요", hint: "누가 내기로 했는지와 금액을 다시 봐요" },
  ],
};

export function MarketHandoverClient({ id }: { id: string }) {
  const { data, error, reload } = useDeal(id);
  const { busy, error: actionError, run } = useMarketAction();
  const [checked, setChecked] = useState<Record<string, boolean>>({});
  const back = `/market/deals/${encodeURIComponent(id)}`;
  const handover = data?.handover ?? null;

  return (
    <V2Shell tab current="/market" back={back} width="mid" title="인계">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 인계</span>
        <h1 className="v2-h1">{handover?.completed ? "거래를 마쳤어요" : "인계 전에 하나씩 확인해요"}</h1>
        <p className="v2-lead">{handover?.completed ? "판매자와 구매자가 모두 인계를 확인했어요." : "입금·명의 변경·양도비를 확인한 뒤, 두 사람이 각자 확인해야 거래가 끝나요."}</p>
      </header>

      <ErrorNotice error={error} onRetry={reload} />
      {!data && !error && <p className="v2-p" role="status">인계 기록을 불러오고 있어요.</p>}

      {data && !handover && (
        <div className="v2-state">
          <h2>아직 인계를 시작하지 않았어요</h2>
          <p>거래 화면에서 금액에 합의한 뒤 인계를 시작해 주세요.</p>
          <Link className="v2-btn" href={back} style={{ marginTop: 16 }}>거래 화면으로 가기</Link>
        </div>
      )}

      {data && handover && (() => {
        const mine = handover.my_role;
        const other = otherRole(mine);
        const checks = CHECKS[mine];
        const done = checks.filter((c) => checked[c.key]).length;
        return (
          <>
            <DealSteps now={handover.completed ? 4 : 3} />
            <div className="v2-row" style={{ marginTop: 14 }}><Sticker tone="lime">마지막 확인</Sticker></div>
            <div className="v41-doc-ledger v2-mt12">
              {data.negotiation?.agreed_price != null && <div className="v41-doc-row"><span className="k">합의한 금액</span><span className="v">{formatKrw(data.negotiation.agreed_price)}</span></div>}
              <div className="v41-doc-row"><span className="k">나 ({roleLabel(mine)})</span><span className="v">{handover.confirmed[mine] ? "확인했어요" : "아직이에요"}</span></div>
              <div className="v41-doc-row"><span className="k">상대방 ({roleLabel(other)})</span><span className="v">{handover.confirmed[other] ? "확인했어요" : "아직이에요"}</span></div>
              {handover.completed_at && <div className="v41-doc-row"><span className="k">마친 날</span><span className="v">{formatDateKo(handover.completed_at)}</span></div>}
            </div>

            {!handover.confirmed[mine] && (
              <section aria-labelledby="handover-check" className="v2-sec">
                <h2 className="v2-h3" id="handover-check">내가 확인할 것 <span className="v2-cap">{done} / {checks.length}</span></h2>
                {checks.map((c) => (
                  <label key={c.key} className="v41-check-row" style={{ marginTop: 8 }}>
                    <input type="checkbox" checked={!!checked[c.key]} disabled={busy} onChange={(e) => setChecked((cur) => ({ ...cur, [c.key]: e.target.checked }))} />
                    <span className="t"><b>{c.label}</b><span>{c.hint}</span></span>
                  </label>
                ))}
                <button type="button" className="v2-btn v2-btn--block" style={{ marginTop: 16 }} disabled={busy || done < checks.length} aria-describedby="handover-hint" onClick={() => void run(async () => { await v2Api.confirmHandover(handover.handover_id); reload(); })}>{busy ? "저장하는 중…" : "인계 확인하기"}</button>
                <p id="handover-hint" className="v2-micro">누르면 되돌릴 수 없어요. 떼돈이 입금이나 명의 변경을 대신 확인하지는 않아요.</p>
              </section>
            )}
            {handover.confirmed[mine] && !handover.completed && <p className="v2-notice v2-notice--info v2-mt12" role="status"><b>내 확인을 저장했어요</b><span>상대방이 확인하면 거래가 끝나고 매물이 장터에서 내려가요.</span></p>}
            <ErrorNotice error={actionError} />
          </>
        );
      })()}

      <div className="v2-form__actions v41-stack">
        {!handover?.completed && data?.application.chat_id && <Link className="v2-btn v2-btn--outline v2-btn--block" href={`/market/chats/${encodeURIComponent(data.application.chat_id)}`}>거래 대화 열기</Link>}
        <Link className="v2-btn v2-btn--outline v2-btn--block" href="/market/deals">내 거래로 돌아가기</Link>
        {handover && <Link className="v2-linkbtn" href={`/market/report?deal=${encodeURIComponent(id)}`}>거래에 문제가 있어요</Link>}
      </div>
    </V2Shell>
  );
}
