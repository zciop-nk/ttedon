"use client";
/**
 * /admin/analytics — 담당자용 운영 분석 화면 (B18 일별 운영 지표 · B09 공유 유입 · B10 실험 · B15 제휴).
 * GET /api/admin/analytics/overview?days=… — 관리자 키는 이 화면의 메모리에만 둔다(저장·주소 금지).
 */
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { V2Shell } from "@/components/v2";
import { ErrorNotice, useMarketAction } from "@/components/market/market-parts";
import {
  analyticsPeriodLabel,
  dailyRowsNewestFirst,
  experimentRows,
  partnerRows,
  shareFunnelSummary,
  summaryCards,
  formatMetric,
  formatRate,
} from "@/lib/admin-analytics";
import { v2Api, type AdminAnalyticsOverview } from "@/lib/v2-api";

const DAY_OPTIONS = [7, 14, 30] as const;

export function AdminAnalyticsClient() {
  const [draftKey, setDraftKey] = useState("");
  const [key, setKey] = useState("");
  const [days, setDays] = useState<number>(14);
  const [data, setData] = useState<AdminAnalyticsOverview | null>(null);
  const { busy, error, run } = useMarketAction();

  const load = (token: string, d: number) =>
    run(async () => {
      setData(await v2Api.adminAnalyticsOverview(token, d));
      setKey(token);
      setDraftKey("");
    });

  function open(e: FormEvent) {
    e.preventDefault();
    if (draftKey.trim()) void load(draftKey.trim(), days);
  }

  function changeDays(next: number) {
    setDays(next);
    if (key) void load(key, next);
  }

  function leave() {
    setKey("");
    setData(null);
  }

  if (!data) {
    return (
      <V2Shell where="운영 분석" width="narrow">
        <header className="v2-pagehead">
          <span className="v2-eyebrow">담당자 전용</span>
          <h1 className="v2-h1">운영 분석을 열어요</h1>
          <p className="v2-lead">서버에 넣어 둔 관리자 키를 입력하면 일별 운영 지표·공유 유입·실험·제휴 집계를 볼 수 있어요.</p>
        </header>
        <form className="v2-form" onSubmit={open} noValidate>
          <div className="v2-field">
            <label className="v2-label" htmlFor="analytics-days">기간</label>
            <select id="analytics-days" className="v2-select" value={days} onChange={(e) => setDays(Number(e.target.value))}>
              {DAY_OPTIONS.map((d) => (
                <option key={d} value={d}>최근 {d}일</option>
              ))}
            </select>
          </div>
          <div className="v2-field">
            <label className="v2-label" htmlFor="analytics-key">관리자 키</label>
            <input id="analytics-key" className="v2-input" type="password" autoComplete="current-password" value={draftKey} onChange={(e) => setDraftKey(e.target.value)} />
            <p className="v2-help">키는 저장하지 않아요. 새로고침하면 다시 입력해야 해요.</p>
          </div>
          <ErrorNotice error={error} />
          <div className="v2-form__actions">
            <button type="submit" className="v2-btn v2-btn--block" disabled={busy || !draftKey.trim()}>{busy ? "확인하는 중…" : "열기"}</button>
          </div>
        </form>
        <div className="v2-row v2-mt16">
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/admin/support">문의·신고 처리로</Link>
        </div>
      </V2Shell>
    );
  }

  const { daily, share_funnel: funnel, experiments, partners } = data;
  const cards = summaryCards(daily);
  const rows = dailyRowsNewestFirst(daily);
  const expRows = experimentRows(experiments);
  const pRows = partnerRows(partners);

  return (
    <V2Shell where="운영 분석" width="wide">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">담당자 전용 · 운영 분석</span>
        <h1 className="v2-h1">최근 {daily.days}일 운영 지표</h1>
        <p className="v2-lead">{analyticsPeriodLabel(daily)} · 저장된 기록만 KST 날짜로 묶어 센 값이에요.</p>
        <div className="v2-row v2-mt12" style={{ flexWrap: "wrap" }}>
          {DAY_OPTIONS.map((d) => (
            <button key={d} type="button" className="v2-btn v2-btn--outline v2-btn--sm" aria-pressed={days === d} disabled={busy} onClick={() => changeDays(d)}>
              최근 {d}일
            </button>
          ))}
          <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" disabled={busy} onClick={() => void load(key, days)}>새로 불러오기</button>
          <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={leave}>나가기</button>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/admin/support">문의·신고 처리</Link>
        </div>
      </header>

      <ErrorNotice error={error} />

      <section aria-labelledby="an-totals" className="v2-mt16">
        <h2 className="v2-h3" id="an-totals">기간 합계</h2>
        <div className="v2-grid v2-mt8" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))", gap: 8 }}>
          {cards.map((c) => (
            <div key={c.key} className="v2-listing" data-metric={c.key}>
              <span className="v2-cap">{c.label}</span>
              <b className="v2-num" style={{ display: "block", fontSize: 20, fontWeight: 800 }}>{c.value}</b>
            </div>
          ))}
        </div>
        {daily.note && <p className="v2-micro v2-mt8">{daily.note}</p>}
      </section>

      <section aria-labelledby="an-daily" className="v2-mt24">
        <h2 className="v2-h3" id="an-daily">일별 운영 지표</h2>
        <div style={{ overflowX: "auto" }} className="v2-mt8">
          <table className="v2-table" style={{ minWidth: 980 }}>
            <caption>최신 날짜가 맨 위예요. 결제·환불·공유 유입·실험·문의·제휴를 날짜별로 셌어요.</caption>
            <thead>
              <tr>
                <th scope="col">날짜</th>
                {daily.metrics.map((m) => (
                  <th key={m.key} scope="col" className="v2-num">{m.label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.date} data-day={row.date}>
                  <th scope="row">{row.label}</th>
                  {daily.metrics.map((m) => (
                    <td key={m.key} className="v2-num">{formatMetric(Number(row[m.key] ?? 0), m.key)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="an-funnel" className="v2-mt24">
        <h2 className="v2-h3" id="an-funnel">공유 유입 (B09)</h2>
        <div className="v2-row v2-mt8" style={{ flexWrap: "wrap" }}>
          {shareFunnelSummary(funnel).map((x) => (
            <span key={x.label} className="v2-badge">{x.label} {x.value}</span>
          ))}
        </div>
        {funnel.shares.length === 0 ? (
          <p className="v2-p v2-mt8">아직 공유 링크가 없어요.</p>
        ) : (
          <div style={{ overflowX: "auto" }} className="v2-mt8">
            <table className="v2-table" style={{ minWidth: 720 }}>
              <caption>공유 링크별 유입 단계와 전환율이에요. 토큰은 뒤 6자만 보여요.</caption>
              <thead>
                <tr>
                  <th scope="col">공유 링크</th>
                  <th scope="col">점검</th>
                  <th scope="col">상태</th>
                  <th scope="col" className="v2-num">클릭</th>
                  <th scope="col" className="v2-num">무료</th>
                  <th scope="col" className="v2-num">유료</th>
                  <th scope="col" className="v2-num">클릭→유료</th>
                </tr>
              </thead>
              <tbody>
                {funnel.shares.map((s, i) => (
                  <tr key={`${s.token ?? "share"}-${i}`}>
                    <th scope="row">…{s.token_suffix || "—"}</th>
                    <td>{s.check_id || "—"}</td>
                    <td>{s.revoked ? "철회됨" : s.active ? "열림" : "만료됨"}</td>
                    <td className="v2-num">{formatMetric(s.counts.click ?? 0, "click")}</td>
                    <td className="v2-num">{formatMetric(s.counts.free ?? 0, "free")}</td>
                    <td className="v2-num">{formatMetric(s.counts.paid ?? 0, "paid")}</td>
                    <td className="v2-num">{formatRate(s.conversion.click_to_paid)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {funnel.note && <p className="v2-micro v2-mt8">{funnel.note}</p>}
      </section>

      <section aria-labelledby="an-exp" className="v2-mt24">
        <h2 className="v2-h3" id="an-exp">전환 실험 (B10)</h2>
        {expRows.length === 0 ? (
          <p className="v2-p v2-mt8">아직 배정된 실험이 없어요.</p>
        ) : (
          <div style={{ overflowX: "auto" }} className="v2-mt8">
            <table className="v2-table" style={{ minWidth: 640 }}>
              <caption>실험군별 배정·노출·전환과 전환율이에요.</caption>
              <thead>
                <tr>
                  <th scope="col">실험</th>
                  <th scope="col">군</th>
                  <th scope="col" className="v2-num">배정</th>
                  <th scope="col" className="v2-num">노출</th>
                  <th scope="col" className="v2-num">전환</th>
                  <th scope="col" className="v2-num">전환율</th>
                </tr>
              </thead>
              <tbody>
                {expRows.map((r, i) => (
                  <tr key={`${r.experiment}-${r.variant}-${i}`}>
                    <th scope="row">{r.experiment}</th>
                    <td>{r.variant}</td>
                    <td className="v2-num">{r.assigned}</td>
                    <td className="v2-num">{r.exposed}</td>
                    <td className="v2-num">{r.converted}</td>
                    <td className="v2-num">{r.rate}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {experiments.note && <p className="v2-micro v2-mt8">{experiments.note}</p>}
      </section>

      <section aria-labelledby="an-partner" className="v2-mt24">
        <h2 className="v2-h3" id="an-partner">제휴 클릭·예약 (B15)</h2>
        <p className="v2-p v2-mt8">
          클릭 {formatMetric(partners.clicks, "clicks")} · 예약 {formatMetric(partners.bookings, "bookings")} · 전환율 {formatRate(partners.conversion_rate)}
        </p>
        {pRows.length > 0 && (
          <div style={{ overflowX: "auto" }} className="v2-mt8">
            <table className="v2-table" style={{ minWidth: 560 }}>
              <caption>제휴 항목별 클릭·예약 기록이에요.</caption>
              <thead>
                <tr>
                  <th scope="col">제휴 항목</th>
                  <th scope="col" className="v2-num">클릭</th>
                  <th scope="col" className="v2-num">예약</th>
                  <th scope="col" className="v2-num">전환율</th>
                </tr>
              </thead>
              <tbody>
                {pRows.map((r, i) => (
                  <tr key={`${r.offer}-${i}`}>
                    <th scope="row">{r.offer}</th>
                    <td className="v2-num">{r.clicks}</td>
                    <td className="v2-num">{r.bookings}</td>
                    <td className="v2-num">{r.rate}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {partners.note && <p className="v2-micro v2-mt8">{partners.note}</p>}
      </section>
    </V2Shell>
  );
}
