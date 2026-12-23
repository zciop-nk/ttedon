"use client";
/**
 * /market/deals/[id]/handover — 인계 (UI05-10, v4.1).
 * 인계 확인을 저장하는 API가 아직 없어 '거래를 마쳤어요'를 지어내지 않는다.
 * 대신 인계 전에 확인할 것을 직접 체크해 볼 수 있고, 체크는 이 화면에서만 보인다고 밝힌다.
 */
import Link from "next/link";
import { useState } from "react";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";

const CHECKS = [
  { key: "paid", label: "입금을 확인했어요", hint: "판매자 계좌로 약속한 금액이 들어왔는지 봐요" },
  { key: "name", label: "명의 변경을 확인했어요", hint: "센터에 새 이용자 이름으로 바뀌었는지 봐요" },
  { key: "fee", label: "양도비를 정산했어요", hint: "누가 내기로 했는지와 금액을 다시 봐요" },
] as const;

export function MarketHandoverClient({ id }: { id: string }) {
  const [checked, setChecked] = useState<Record<string, boolean>>({});
  const done = CHECKS.filter((c) => checked[c.key]).length;

  return (
    <V2Shell tab current="/market" back={`/market/deals/${encodeURIComponent(id || "unknown")}`} width="mid" title="인계">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 인계</span>
        <h1 className="v2-h1">인계 전에 하나씩 확인해요</h1>
        <p className="v2-lead">입금·명의 변경·양도비를 확인한 뒤에 거래를 마쳐요.</p>
      </header>

      <ol className="v41-steps" aria-label="거래 단계 안내">
        <li className="v41-step done"><span className="v41-step__n">1</span><span>신청</span></li>
        <li className="v41-step done"><span className="v41-step__n">2</span><span>양측 동의</span></li>
        <li className="v41-step now"><span className="v41-step__n">3</span><span>인계</span></li>
      </ol>

      <div className="v2-row" style={{ marginTop: 14 }}>
        <Sticker tone="lime">마지막 확인</Sticker>
      </div>

      <div className="v2-notice v2-notice--amber v2-mt12" role="note">
        <b>인계 확인은 아직 저장할 수 없어요</b>
        <span>인계 기록 기능이 아직 연결되지 않아 ‘거래를 마쳤어요’를 지어내지 않아요. 아래 체크는 이 화면에서만 보이고 저장되지 않아요.</span>
      </div>

      <section aria-labelledby="handover-check" className="v2-sec">
        <h2 className="v2-h3" id="handover-check">인계 전에 확인할 것 <span className="v2-cap">{done} / {CHECKS.length}</span></h2>
        {CHECKS.map((c) => (
          <label key={c.key} className="v41-check-row" style={{ marginTop: 8 }}>
            <input type="checkbox" checked={!!checked[c.key]} onChange={(e) => setChecked((cur) => ({ ...cur, [c.key]: e.target.checked }))} />
            <span className="t"><b>{c.label}</b><span>{c.hint}</span></span>
          </label>
        ))}
        <button type="button" className="v2-btn v2-btn--block" style={{ marginTop: 16 }} disabled aria-describedby="handover-hold">인계 확인하기 (준비 중)</button>
        <p id="handover-hold" className="v2-micro">인계 기록 기능이 연결되면 이 버튼으로 확인을 저장해요.</p>
      </section>

      <div className="v2-form__actions v41-stack">
        <Link className="v2-btn v2-btn--outline v2-btn--block" href="/market">장터로 돌아가기</Link>
      </div>
    </V2Shell>
  );
}
