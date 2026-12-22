"use client";
// R1 처리 기록 + R3 모의 보낸 편지함 (v1.5). 판단은 /api/cases, 시간순 기록은 /api/records, 모의 발송은 /api/outbox.
import Link from "next/link";
import { useEffect, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { ImpactSummary } from "@/components/impact-summary";
import { ApprovalBundles } from "@/components/approval-bundles";
import { OutboxCopy } from "@/components/submit-guide";
import { ResultReportCard } from "@/components/result-report-card";
import { TdIcon } from "./icon";
import { Fold, State } from "./flow";
import { NoticeList } from "./notice-list";
import { Chip, Dec } from "./ui";
import { api, errorMessage, v15, type LoanView } from "@/lib/api";
import { isDecisionLine, isLoanCaseId, recordDetail, recordLabel, sourceBadge } from "@/lib/inbox";
import { ROUTE_LABEL } from "@/lib/presentation";
import { MOCK_SEND_NOTICE } from "@/lib/copy";
import type { Case, OutboxItem, Record as Log } from "@/lib/types";

type F = "all" | "ACTION" | "HOLD" | "SILENT" | "notices" | "outbox";
const day = (iso: string) => new Date(iso).toLocaleDateString("ko-KR", { timeZone: "Asia/Seoul", month: "long", day: "numeric", weekday: "short" });
const time = (iso: string) => new Date(iso).toLocaleTimeString("ko-KR", { timeZone: "Asia/Seoul", hour: "2-digit", minute: "2-digit", hour12: false });

// 기록 한 줄이 갈 화면. 공지 사건은 사건 화면, 빌려준 돈 사건은 그 약속 화면, 어느 약속인지 모르면 링크 없음.
function recordHref(caseId: string | null | undefined, loanOf: Map<string, string>) {
  if (!caseId) return null;
  if (!isLoanCaseId(caseId)) return `/cases/${encodeURIComponent(caseId)}`;
  const loanId = loanOf.get(caseId);
  return loanId ? `/loans/${encodeURIComponent(loanId)}` : null;
}

// 고른 종류가 화면 밖에 있으면 보이게 옆으로 밀어요.
function showTab(el: HTMLButtonElement | null) { const box = el?.parentElement; if (el && box) box.scrollLeft = Math.max(0, el.offsetLeft - box.offsetLeft - 20); }

export function RecordsView({ initial }: { initial: F }) {
  const [data, setData] = useState<{ logs: Log[]; cases: Case[]; outbox: OutboxItem[]; loanOf: Map<string, string> } | null>(null);
  const [error, setError] = useState("");
  const [f, setView] = useState<F>(initial);
  // 고른 필터를 주소에 남겨, 다녀와도 그대로 있어요.
  const setF = (v: F) => { setView(v); window.history.replaceState(null, "", v === "all" ? "/records" : `/records?f=${v}`); };
  useEffect(() => {
    const abort = new AbortController();
    // 빌려준 돈 목록은 기록의 loancase-… 를 해당 차용 화면으로 잇는 데만 써요. 못 불러와도 기록은 보여 줘요.
    // 목록(/api/loans)에는 사건이 없어서, 약속마다 상세(/api/loans/{id})를 한 번씩 읽어요. 빌려준 돈은 보통 몇 건뿐이에요.
    const quiet = <T,>(job: Promise<T>, fallback: T) => job.catch((e) => { if (e instanceof DOMException && e.name === "AbortError") throw e; return fallback; });
    const loans = quiet(v15.loans(abort.signal), [] as LoanView[])
      .then((list) => Promise.all(list.map((v) => quiet(v15.loan(v.loan.loan_id, abort.signal), v))));
    Promise.all([api.records(abort.signal), v15.cases(abort.signal), api.outbox(abort.signal), loans])
      .then(([logs, cases, outbox, loanViews]) => {
        const loanOf = new Map<string, string>();
        for (const v of loanViews) for (const c of v.cases ?? []) loanOf.set(c.case.case_id, v.loan.loan_id);
        if (!abort.signal.aborted) setData({ logs: logs.slice().reverse(), cases, outbox: outbox.slice().reverse(), loanOf });
      })
      .catch((e) => { if (!abort.signal.aborted) setError(errorMessage(e)); });
    return () => abort.abort();
  }, []);
  const shell = (b: React.ReactNode) => <ProductShell current="/records" title="기록" action={<Link className="ib" href="/notices/new" aria-label="받은 소식 넣기"><TdIcon name="plus" /></Link>}>{b}</ProductShell>;
  if (error) return shell(<div className="td-err" role="alert">{error}</div>);
  if (!data) return shell(<p className="sub" role="status">기록을 불러오고 있어요.</p>);
  const dec = new Map(data.cases.map((c) => [c.case_id, c.decision]));
  // 개정 사건의 기록에도 같은 판정 배지를 붙인다 (목록은 기존 카드 한 장으로 합쳐 보여 줌)
  for (const c of data.cases) if (c.latest_case_id) dec.set(c.latest_case_id, c.decision);
  const rows = data.logs.filter((r) => f === "all" || (f !== "outbox" && r.kind === "decided" && r.case_id && dec.get(r.case_id) === f));
  return shell(<>
    <div className="filters" role="tablist" aria-label="기록 종류">
      {([["all", "전체"], ["notices", "받은 소식"], ["ACTION", "확인할 일"], ["HOLD", "아직 확인 중"], ["SILENT", "별일 없음"], ["outbox", `모의 보낸 편지함 ${data.outbox.length}`]] as [F, string][])
        .map(([v, l]) => <button key={v} type="button" role="tab" aria-selected={f === v} ref={f === v ? showTab : undefined} onClick={() => setF(v)}>{l}</button>)}
    </div>
    {f === "all" && <><p className="sub mt-16">확인한 일 {data.cases.length}건 · <b>실제로 보낸 것 0건</b></p><ApprovalBundles /></>}
    {f === "HOLD" && <p className="sub mt-16">자료가 더 있어야 판단할 수 있는 일이에요. 요청서는 만들지 않았어요.</p>}
    {f === "SILENT" && <p className="sub mt-16">알릴 만한 새 일이 아니라서 조용히 지나갔어요.</p>}
    {f === "notices" ? <NoticeList cases={data.cases} inTab /> :
f === "outbox" ? <>
      <p className="sub mt-12">{MOCK_SEND_NOTICE}</p>
      {data.outbox.length ? data.outbox.map((o) => <div key={o.outbox_id} className="ev"><div className="row between"><b>{ROUTE_LABEL[o.route]} 요청서</b><Chip tone="forest">모의 보낸 편지함에 저장됨</Chip></div>
        <p className="sub mt-8">{new Date(o.saved_at).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" })} 저장</p><OutboxCopy draftId={o.draft_id} /></div>)
        : <State face="E16" title="아직 저장한 요청서가 없어요">요청서를 승인하면 여기에 모여요. 실제로 보내지는 않아요.</State>}
    </> : <div className="mt-8">
      {rows.length ? <ul className="audit">{rows.map((r, i) => { const d = day(r.at); const head = i === 0 || d !== day(rows[i - 1].at); const k = r.case_id ? dec.get(r.case_id) : undefined;
        return <li key={r.record_id} style={{ display: "contents" }}>
          {head && <span className="cap" style={{ display: "block", fontWeight: 700, padding: "20px 0 8px" }}>{d}</span>}
          <div className="audit-row" style={{ display: "grid", gridTemplateColumns: "44px 1fr", gap: 8, padding: "12px 0", borderTop: "1px solid var(--line-2)" }}>
            <time className="cap num">{time(r.at)}</time>
            <div><b style={{ fontSize: 15, lineHeight: 1.5 }}>{(() => { const href = recordHref(r.case_id, data.loanOf); return href ? <Link href={href}>{recordLabel(r)}</Link> : recordLabel(r); })()}</b>
              {(isDecisionLine(r) && k || sourceBadge(r.source_kind)) && <div className="srow" style={{ marginTop: 6, display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                {isDecisionLine(r) && k && <Dec d={k} />}
                {sourceBadge(r.source_kind) && <Chip tone="line">{sourceBadge(r.source_kind)}</Chip>}</div>}
              {recordDetail(r) && <details className="rec-detail"><summary>자세한 기록</summary><p>{recordDetail(r)}</p></details>}</div>
          </div></li>; })}</ul>
        : <State face="E11" title={data.logs.length ? "여기에 맞는 기록이 없어요" : "아직 기록이 없어요"}>{data.logs.length ? "다른 종류를 골라 보세요." : "약속을 등록하면 떼돈이 한 일을 시간순으로 남겨요."}</State>}
    </div>}
    {f === "all" && <div className="folds">{!!data.logs.length && <Fold title="떼돈이 실제로 한 일" sub="센 것만 보여 드려요"><ImpactSummary plain /></Fold>}<ResultReportCard /></div>}
  </>);
}
