"use client";
/**
 * /admin/reconciliation — 담당자용 정산 대사 화면 (B16).
 * PG 정산 CSV를 올리면 내부 결제 기록과 일치·금액불일치·내부누락·PG누락으로 결정형 대조한다.
 * 관리자 키는 이 화면의 메모리에만 둔다(저장·주소 금지). 실제 PG API는 호출하지 않는다.
 */
import Link from "next/link";
import { useRef, useState, type FormEvent } from "react";
import { V2Shell } from "@/components/v2";
import { ErrorNotice, useMarketAction } from "@/components/market/market-parts";
import {
  batchLabel,
  canRunReconciliation,
  formatKrwOrDash,
  formatSignedKrw,
  internalSourceNote,
  reconciliationRowViews,
  reconciliationRunHeadline,
  reconciliationStatusNote,
  reconciliationSummaryCards,
} from "@/lib/admin-reconciliation";
import { v2Api, type ReconciliationOverview, type ReconciliationRun } from "@/lib/v2-api";

export function AdminReconciliationClient() {
  const [draftKey, setDraftKey] = useState("");
  const [key, setKey] = useState("");
  const [overview, setOverview] = useState<ReconciliationOverview | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [message, setMessage] = useState("");
  const fileRef = useRef<HTMLInputElement | null>(null);
  const { busy, error, run } = useMarketAction();

  const load = (token: string) =>
    run(async () => {
      const next = await v2Api.adminReconciliationOverview(token);
      setOverview(next);
      setKey(token);
      setDraftKey("");
    });

  function open(e: FormEvent) {
    e.preventDefault();
    if (draftKey.trim()) void load(draftKey.trim());
  }

  function refresh() {
    setMessage("");
    void load(key);
  }

  function leave() {
    setKey("");
    setOverview(null);
    setFile(null);
    setMessage("");
    if (fileRef.current) fileRef.current.value = "";
  }

  function upload(e: FormEvent) {
    e.preventDefault();
    if (!file) return;
    setMessage("");
    void run(async () => {
      const result = await v2Api.adminUploadSettlement(key, file);
      setMessage(
        result.duplicate
          ? "같은 내용의 정산 CSV가 이미 있어 처음 배치를 그대로 사용했어요."
          : `정산 내역 ${result.row_count}건을 저장했어요. 이제 대조를 실행할 수 있어요.`,
      );
      setFile(null);
      if (fileRef.current) fileRef.current.value = "";
      setOverview(await v2Api.adminReconciliationOverview(key));
    });
  }

  function execute() {
    if (!overview) return;
    setMessage("");
    void run(async () => {
      const result: ReconciliationRun = await v2Api.adminRunReconciliation(key);
      setOverview({ ...overview, latest_run: result });
      setMessage(`대조를 마쳤어요 · ${reconciliationRunHeadline(result)}`);
    });
  }

  if (!overview) {
    return (
      <V2Shell where="정산 대사" width="narrow">
        <header className="v2-pagehead">
          <span className="v2-eyebrow">담당자 전용</span>
          <h1 className="v2-h1">정산 대사를 열어요</h1>
          <p className="v2-lead">
            서버에 넣어 둔 관리자 키를 입력하면 PG 정산 CSV를 올리고 내부 결제 기록과 대조할 수 있어요.
          </p>
        </header>
        <form className="v2-form" onSubmit={open} noValidate>
          <div className="v2-field">
            <label className="v2-label" htmlFor="recon-key">관리자 키</label>
            <input id="recon-key" className="v2-input" type="password" autoComplete="current-password" value={draftKey} onChange={(e) => setDraftKey(e.target.value)} />
            <p className="v2-help">키는 저장하지 않아요. 새로고침하면 다시 입력해야 해요.</p>
          </div>
          <ErrorNotice error={error} />
          <div className="v2-form__actions">
            <button type="submit" className="v2-btn v2-btn--block" disabled={busy || !draftKey.trim()}>{busy ? "확인하는 중…" : "열기"}</button>
          </div>
        </form>
        <div className="v2-row v2-mt16">
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/admin/analytics">운영 분석으로</Link>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/admin/support">문의·신고 처리로</Link>
        </div>
      </V2Shell>
    );
  }

  const runResult = overview.latest_run;
  const rows = runResult ? reconciliationRowViews(runResult) : [];
  const cards = runResult ? reconciliationSummaryCards(runResult) : [];

  return (
    <V2Shell where="정산 대사" width="wide">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">담당자 전용 · 정산 대사</span>
        <h1 className="v2-h1">정산 대사</h1>
        <p className="v2-lead">{reconciliationStatusNote(overview)}</p>
        <div className="v2-row v2-mt12" style={{ flexWrap: "wrap" }}>
          <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" disabled={busy} onClick={refresh}>새로 불러오기</button>
          <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={leave}>나가기</button>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/admin/analytics">운영 분석</Link>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/admin/support">문의·신고 처리</Link>
        </div>
      </header>

      <ErrorNotice error={error} />
      {message && <div className="v2-notice v2-mt12" role="status">{message}</div>}

      <section aria-labelledby="recon-upload" className="v2-mt24">
        <h2 className="v2-h3" id="recon-upload">PG 정산 CSV 올리기</h2>
        <p className="v2-p v2-mt8">
          첫 줄에 헤더 <b>payment_id</b>, <b>amount_krw</b>를 넣어 주세요. <b>pg_tx_id</b>·<b>settled_at</b>은
          있어도 되고 없어도 돼요. 원본 파일은 보관하지 않고 파싱한 행만 저장해요.
        </p>
        <form className="v2-form v2-mt8" onSubmit={upload}>
          <div className="v2-field">
            <label className="v2-label" htmlFor="recon-file">정산 CSV 파일</label>
            <input
              id="recon-file"
              ref={fileRef}
              className="v2-input"
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
            <p className="v2-help">UTF-8 CSV · 최대 1,000,000바이트 · 5,000행까지</p>
          </div>
          <div className="v2-form__actions">
            <button type="submit" className="v2-btn" disabled={busy || !file}>{busy ? "처리하는 중…" : "정산 CSV 올리기"}</button>
          </div>
        </form>
      </section>

      <section aria-labelledby="recon-batches" className="v2-mt24">
        <h2 className="v2-h3" id="recon-batches">정산 배치 ({overview.settlement_batch_count}개)</h2>
        {overview.batches.length === 0 ? (
          <p className="v2-p v2-mt8">{internalSourceNote(overview)} 정산 CSV를 먼저 올려 주세요.</p>
        ) : (
          <>
            <div className="v2-row v2-mt8" style={{ flexWrap: "wrap" }}>
              <button type="button" className="v2-btn" disabled={busy || !canRunReconciliation(overview)} onClick={execute}>
                {busy ? "대조하는 중…" : "최신 배치로 대조 실행"}
              </button>
            </div>
            <div style={{ overflowX: "auto" }} className="v2-mt8">
              <table className="v2-table" style={{ minWidth: 640 }}>
                <caption>올린 정산 배치예요. 최신 배치로 대조를 실행합니다.</caption>
                <thead>
                  <tr>
                    <th scope="col">배치</th>
                    <th scope="col" className="v2-num">행</th>
                    <th scope="col" className="v2-num">합계</th>
                    <th scope="col">올린 시각</th>
                  </tr>
                </thead>
                <tbody>
                  {overview.batches.map((b) => (
                    <tr key={b.batch_id} data-batch={b.batch_id}>
                      <th scope="row">{batchLabel(b)}</th>
                      <td className="v2-num">{b.row_count}건</td>
                      <td className="v2-num">{formatKrwOrDash(b.total_krw)}</td>
                      <td>{b.uploaded_at ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="v2-micro v2-mt8">{internalSourceNote(overview)}</p>
          </>
        )}
      </section>

      {runResult && (
        <>
          <section aria-labelledby="recon-summary" className="v2-mt24">
            <h2 className="v2-h3" id="recon-summary">대조 결과</h2>
            <p className="v2-p v2-mt8">{reconciliationRunHeadline(runResult)}</p>
            <div className="v2-grid v2-mt8" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 8 }}>
              {cards.map((c) => (
                <div key={c.key} className="v2-listing" data-metric={c.key}>
                  <span className="v2-cap">{c.label}</span>
                  <b className="v2-num" style={{ display: "block", fontSize: 20, fontWeight: 800 }}>{c.value}</b>
                  <span className="v2-micro">{c.amount}</span>
                </div>
              ))}
            </div>
            <p className="v2-micro v2-mt8">
              정산 합계 {formatKrwOrDash(runResult.summary.settlement_total_krw)} · 내부 합계{" "}
              {formatKrwOrDash(runResult.summary.internal_total_krw)} · 합계 차이{" "}
              {formatSignedKrw(runResult.summary.difference_krw)}
            </p>
          </section>

          <section aria-labelledby="recon-rows" className="v2-mt24">
            <h2 className="v2-h3" id="recon-rows">대조 행 ({runResult.rows.length}건)</h2>
            {rows.length === 0 ? (
              <p className="v2-p v2-mt8">대조할 행이 없어요.</p>
            ) : (
              <div style={{ overflowX: "auto" }} className="v2-mt8">
                <table className="v2-table" style={{ minWidth: 860 }}>
                  <caption>불일치와 누락이 먼저 나와요. 환불액은 내부 환불액으로 따로 표시만 해요.</caption>
                  <thead>
                    <tr>
                      <th scope="col">결제번호</th>
                      <th scope="col">분류</th>
                      <th scope="col" className="v2-num">정산 금액</th>
                      <th scope="col" className="v2-num">내부 금액</th>
                      <th scope="col" className="v2-num">차액</th>
                      <th scope="col">메모</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.key} data-classification={r.label}>
                        <th scope="row">{r.paymentId}{r.testMode ? " · 테스트" : ""}</th>
                        <td><span className="v2-badge">{r.label}</span></td>
                        <td className="v2-num">{r.settlementAmount}</td>
                        <td className="v2-num">{r.internalAmount}</td>
                        <td className="v2-num">{r.difference}</td>
                        <td>{r.note || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {runResult.notes.length > 0 && (
              <ul className="v2-mt8">
                {runResult.notes.map((n) => (
                  <li key={n} className="v2-micro">{n}</li>
                ))}
              </ul>
            )}
            {overview.note && <p className="v2-micro v2-mt8">{overview.note}</p>}
          </section>
        </>
      )}
    </V2Shell>
  );
}
