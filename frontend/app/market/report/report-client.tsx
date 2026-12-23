"use client";
/**
 * /market/report — 허위 매물 신고 (UI05-11, v4.1).
 * POST /api/reports. 접수 번호와 처리 기한은 서버가 돌려준 값만 보여 준다.
 * ?listing= 매물 · ?chat= 대화 · ?deal= 거래(분쟁) 신고.
 */
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";
import { ErrorNotice, useMarketAction, useMarketData } from "@/components/market/market-parts";
import { v2Api, type AbuseReport, type ReportInput } from "@/lib/v2-api";
import { formatDateKo } from "@/lib/v2-format";

const KINDS: { label: string; category: ReportInput["category"] }[] = [
  { label: "허위 매물이 의심돼요", category: "fraud" },
  { label: "연락처를 먼저 요구해요", category: "abuse" },
  { label: "실제와 다른 조건을 적었어요", category: "fraud" },
  { label: "기타", category: "other" },
];

const DEAL_KINDS: typeof KINDS = [
  { label: "합의한 조건과 달라요", category: "dispute" },
  { label: "입금이나 명의 변경이 안 됐어요", category: "dispute" },
  { label: "기타", category: "dispute" },
];

const STATUS: Record<string, string> = { received: "접수됨", dispute_received: "분쟁 접수됨", reviewing: "확인 중", resolved: "처리 완료", rejected: "반려됨" };

export function MarketReportClient() {
  const params = useSearchParams();
  const listing = params.get("listing") ?? "";
  const chat = params.get("chat") ?? "";
  const deal = params.get("deal") ?? "";
  const target: Pick<ReportInput, "target_type" | "target_id"> = deal
    ? { target_type: "transaction", target_id: deal }
    : chat
      ? { target_type: "chat", target_id: chat }
      : { target_type: "listing", ...(listing ? { target_id: listing } : {}) };
  const what = deal ? "거래" : chat ? "대화" : "매물";
  const kinds = deal ? DEAL_KINDS : KINDS;
  const [kind, setKind] = useState(kinds[0].label);
  const [text, setText] = useState("");
  const [checked, setChecked] = useState(false);
  const [done, setDone] = useState<AbuseReport | null>(null);
  const { busy, error, run } = useMarketAction();
  const history = useMarketData((signal) => v2Api.listReports({ signal }));
  // 매물 주소 없이 들어오면 어느 매물인지 알 수 없으므로 상황 메모를 꼭 받는다
  const needText = !target.target_id && !text.trim();

  function submit(e: FormEvent) {
    e.preventDefault();
    const picked = kinds.find((k) => k.label === kind) ?? kinds[0];
    void run(async () => {
      const made = await v2Api.createReport({ ...target, category: picked.category, reason: picked.label, ...(text.trim() ? { details: text.trim() } : {}) });
      setDone(made);
      setText("");
      setChecked(false);
      history.reload();
    });
  }

  return (
    <V2Shell tab current="/market" back={deal ? `/market/deals/${encodeURIComponent(deal)}` : chat ? `/market/chats/${encodeURIComponent(chat)}` : listing ? `/market/listings/${encodeURIComponent(listing)}/detail` : "/market"} width="mid" title={`${what} 신고`}>
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 신고</span>
        <h1 className="v2-h1">{deal ? "거래에 문제가 생겼나요?" : chat ? "대화에서 불편한 일이 있었나요?" : "허위 매물이라고 느껴졌나요?"}</h1>
        <p className="v2-lead">무슨 일이 있었는지 알려 주시면 운영팀이 확인해요. 신고한 사실은 상대방에게 알리지 않아요.</p>
      </header>

      <div className="v2-row" style={{ marginBottom: 4 }}>
        <Sticker tone="sun">신고 전에 확인</Sticker>
      </div>

      {target.target_id && <p className="v2-cap">{what} 번호 <span className="v2-num">{target.target_id}</span></p>}

      <div className="v2-notice v2-notice--amber v2-mt12" role="note">
        <b>돈을 이미 보냈거나 급한 피해가 있다면</b>
        <span>여기 접수를 기다리지 말고 경찰(112)·소비자원(1372)에 먼저 알려 주세요.</span>
      </div>

      <form className="v2-form v2-mt16" onSubmit={submit} noValidate>
        <div className="v2-field">
          <label className="v2-label" htmlFor="report-kind">어떤 점이 문제인가요?</label>
          <select id="report-kind" className="v2-select" value={kind} onChange={(e) => setKind(e.target.value)}>
            {kinds.map((k) => <option key={k.label} value={k.label}>{k.label}</option>)}
          </select>
        </div>
        <div className="v2-field">
          <label className="v2-label" htmlFor="report-text">상황 메모{target.target_id ? " (선택)" : ""}</label>
          <textarea id="report-text" className="v2-textarea v2-textarea--short" value={text} maxLength={1000} placeholder="예) 판매글에 적힌 남은 횟수와 센터에서 확인한 횟수가 달라요." onChange={(e) => setText(e.target.value)} />
          <p className="v2-help">이름·연락처·계좌처럼 개인정보는 적지 마세요.</p>
        </div>
        <label className="v2-check">
          <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
          <span>허위 신고가 아니며, 사실만 적었어요</span>
        </label>
        <ErrorNotice error={error} />
        {done && (
          <div className="v2-notice v2-notice--success" role="status">
            <b>신고를 접수했어요</b>
            <span>접수 번호 {done.report_id}{done.sla_due_at ? ` · ${formatDateKo(done.sla_due_at)}까지 확인하는 게 목표예요` : ""}</span>
          </div>
        )}
        <div className="v2-form__actions v41-stack">
          <button type="submit" className="v2-btn v2-btn--block" disabled={busy || !checked || needText}>{busy ? "접수하는 중…" : needText ? "상황을 적어 주세요" : checked ? "신고 접수하기" : "확인에 체크해 주세요"}</button>
          <Link className="v2-btn v2-btn--outline v2-btn--block" href="/guide">양도 전 확인할 것 보기</Link>
          <Link className="v2-btn v2-btn--outline v2-btn--block" href="/market">장터로 돌아가기</Link>
        </div>
      </form>

      <section className="v2-sec" aria-label="내 신고">
        <h2 className="v2-h3">내가 접수한 신고</h2>
        <ErrorNotice error={history.error} onRetry={history.reload} />
        {history.data?.length === 0 && <p className="v2-p">접수한 신고가 없어요.</p>}
        {history.data && history.data.length > 0 && (
          <div className="v41-doc-ledger">
            {history.data.map((r) => <div className="v41-doc-row" key={r.report_id}><span className="k">{r.reason}</span><span className="v">{STATUS[r.status] ?? r.status}<br /><small className="v2-cap">{r.report_id}</small></span></div>)}
          </div>
        )}
      </section>
    </V2Shell>
  );
}
