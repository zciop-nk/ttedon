"use client";
import { changeConditions } from "@/lib/decision-change";
import { CorrectionImpact } from "@/components/correction-impact";
import { EvidenceBundleButton } from "@/components/evidence-bundle-button";
import { RecoveryCompare } from "@/components/recovery-compare";
import { DisputeRoutes } from "@/components/dispute-routes";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Button, TextArea } from "@/components/ui";
import { ApprovalSheet, EvidenceCard, Fold, Lead, Needs, RowLink, TaskTimeline } from "@/components/td/flow";
import { TdIcon } from "@/components/td/icon";
import { won } from "@/components/td/promise-card";
import { Chip } from "@/components/td/ui";
import { ProductShell } from "./product-shell";
import { NoticeForm } from "./notice-form";
import { SubmitGuide } from "@/components/submit-guide";
import { GoalEntry } from "./goal-entry";
import { api, API_BASE, ApiError, errorMessage, getCase, v15 } from "@/lib/api";
import { compareDrafts, deadlineText, looksExpired, nowMs, type DraftCheck } from "@/lib/approval";
import { caseStartedAt, clearCaseStart, monitorCase, STEPS } from "@/lib/case-monitor";
import { canApprove, invalidatePending, DRAFT_LABEL, holdTitle, isPending, missingLabel, ROUTE_LABEL } from "@/lib/presentation";
import { DECISION_LABEL, MOCK_SEND_NOTICE, formatDate, sourceName } from "@/lib/copy";
import { josa, placeOf } from "@/lib/today";
import type { Case, Draft, Pass, ProgressEvent } from "@/lib/types";

const STEP_LABELS = ["공지를 받았어요", "이전 기록과 관련성을 확인했어요", "계약·결제 기록을 확인했어요", "근거 자료 연결 상태를 확인했어요", "금액과 요건을 확인했어요", "요청서를 준비했어요"];
export function CaseScreen({ id }: { id: string }) {
  const [editing, setEditing] = useState<string | null>(null);
  const [body, setBody] = useState("");
  const router = useRouter();
  const [data, setData] = useState<Case | null>(null);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [passes, setPasses] = useState<Pass[]>([]);
  const [events, setEvents] = useState<ProgressEvent[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [missing, setMissing] = useState<string[]>([]);
  const [fallback, setFallback] = useState(false);
  const [slow, setSlow] = useState(false);
  const view = useSearchParams().get("view");
  const [selected, setSelected] = useState<Draft | null>(null);
  const [pending, setPending] = useState(false);
  const [reload, setReload] = useState(0);
  const [latestCase, setLatestCase] = useState<string | null>(null);
  // 승인 기간: 서버가 만료라고 답했거나(true) 아직 기간 안이라고 답한(false) 요청서. 답이 없으면 검증 시각으로 짐작해요.
  const [said, setSaid] = useState<Record<string, boolean>>({});
  const [now, setNow] = useState(nowMs);
  const [checked, setChecked] = useState<Record<string, DraftCheck>>({});
  const [changes, setChanges] = useState<string[]>([]);
  const lock = useRef(false);
  useEffect(() => {
    const abort = new AbortController();
    api.passes(abort.signal).then(setPasses).catch(() => {});
    const stop = monitorCase({ caseId: id, streamUrl: `${API_BASE}/api/cases/${encodeURIComponent(id)}/stream`,
      read: (signal) => getCase(id, signal), createStream: (url) => new EventSource(url, { withCredentials: true }),
      onStep: (event) => setEvents((old) => [...old.filter((e) => e.step !== event.step), event]),
      onReady: (value) => {
        clearCaseStart(id);
        setData(value);
        api.drafts(id, abort.signal).then(setDrafts).catch((e) => { if (!abort.signal.aborted) setError(errorMessage(e)); });
        // 정정 공지로 새 사건이 생겼다면 옛 사건에서 먼저 알려요 (승인은 서버가 409 stale로도 막아요).
        // 목록은 갱신된 카드를 기존 case_id로 합쳐 보여 주고 latest_case_id로 최신 개정 사건을 가리킨다.
        v15.cases(abort.signal).then((all) => {
          const mine = all.find((c) => c.case_id === id && c.latest_case_id);
          const next = mine?.latest_case_id ? { case_id: mine.latest_case_id } : all.find((c) => c.supersedes_case_id === id);
          if (next) setLatestCase(next.case_id);
        }).catch(() => {});
      },
      onError: setError, onFallback: () => setFallback(true), onSlow: () => setSlow(true), startedAt: caseStartedAt(id),
    });
    return () => { abort.abort(); stop(); };
  }, [id, reload]);
  const ready = data?.decision === "ACTION";
  // 다른 창에서 목표를 바꾸거나 승인했을 수 있어요. 이 화면으로 돌아오면 요청서 상태를 다시 읽어 옛 승인 버튼을 남기지 않아요.
  useEffect(() => {
    if (!ready) return;
    const abort = new AbortController();
    const again = () => { if (document.visibilityState !== "visible" || lock.current) return; setNow(nowMs());
      api.drafts(id, abort.signal).then((list) => { if (lock.current) return; setDrafts(list); setSelected((s) => s && list.some((d) => d.draft_id === s.draft_id && isPending(d)) ? s : null); }).catch(() => {}); };
    const clock = window.setInterval(() => setNow(nowMs()), 60_000);
    window.addEventListener("focus", again); window.addEventListener("pageshow", again); document.addEventListener("visibilitychange", again);
    return () => { abort.abort(); window.clearInterval(clock); window.removeEventListener("focus", again); window.removeEventListener("pageshow", again); document.removeEventListener("visibilitychange", again); };
  }, [id, ready]);
  const over = (d: Draft) => isPending(d) && (said[d.draft_id] ?? looksExpired(d, now));
  const pass = passes.find((p) => p.pass_id === data?.pass_id);
  function retry() { setError(""); setFallback(false); setSlow(false); setReload((n) => n + 1); }
  // 승인·수정·다시 확인이 실패했을 때. 서버가 알려 준 이유와 지금 상태를 그대로 옮겨요.
  async function failed(e: unknown, draft: Draft) {
    setSelected(null);
    if (e instanceof ApiError && ["approval_expired", "approval_not_expired"].includes(e.data.error ?? "")) {
      const past = e.data.error === "approval_expired";
      setSaid((old) => ({ ...old, [draft.draft_id]: past })); setNow(nowMs());
      if (!past) setNotice("아직 승인 기간이 남아 있어요. 내용을 보고 승인해 주세요.");
      return;
    }
    setError(errorMessage(e));
    if (e instanceof ApiError) {
      const fail = e.data;
      if (fail.error === "banned_words" && fail.words?.length) {
        setError("다음 표현을 바꿔 주세요. " + fail.words.join(", "));
      }
      if (fail.draft) setDrafts((old) => old.map((d) => d.draft_id === fail.draft!.draft_id ? fail.draft! : d));
      setMissing(fail.missing_info || fail.draft?.missing_info || []);
      if (fail.error === "incomplete" && !fail.draft?.citations?.length) setMissing((old) => [...old, "검증된 근거 인용"]);
      // 고친 본문이 확인된 금액을 빠뜨리거나 확인되지 않은 금액을 넣으면 서버가 이유를 돌려줘요 (UI-08)
      if (fail.error === "incomplete" && fail.info_issues?.length) setMissing((old) => [...old, ...fail.info_issues!]);
      if (fail.error === "incomplete" && fail.citation_issues?.length) setMissing((old) => [...old, "근거 원문이 바뀌었거나 확인되지 않아요"]);
      if (fail.error === "stale") {
        setEditing(null);
        setChanges(fail.reverify_issues ?? []);
        setLatestCase(fail.new_case_id || null);
        if (fail.new_case_id) setDrafts(invalidatePending);
        if (!fail.new_case_id && !fail.new_draft_id) {
          setDrafts([]);
          setReload(n => n + 1);
        }
        if (!fail.new_case_id && fail.new_draft_id) {
          try {
            const updated = await api.draft(fail.new_draft_id);
            setDrafts((old) => old.map((d) => d.draft_id === draft.draft_id ? updated : d));
          } catch { setError("새 요청서를 불러오지 못했어요. 사건을 다시 불러와 주세요."); }
        }
      }
    }
  }
  // 승인 기간이 지난 요청서: 서버가 다시 검증한 요청서를 새 번호로 줘요. 자동으로 승인하지 않고, 달라진 점을 보여 준 뒤 다시 승인받아요.
  async function reverify(draft: Draft) {
    if (lock.current) return;
    lock.current = true; setPending(true); setError(""); setNotice(""); setMissing([]); setChanges([]);
    try {
      const next = await api.reverify(draft.draft_id);
      setDrafts((old) => old.map((d) => d.draft_id === draft.draft_id ? next : d));
      setChecked((old) => ({ ...old, [next.draft_id]: compareDrafts(draft, next) })); setNow(nowMs());
      setNotice("지금 자료로 다시 확인했어요. 내용을 보고 다시 승인해 주세요.");
      api.passes().then(setPasses).catch(() => {});
      getCase(id).then((c) => { if (c) setData(c); }).catch(() => {});
    } catch (e) { await failed(e, draft); } finally { lock.current = false; setPending(false); }
  }
  async function act(draft: Draft, action: "approve" | "reject" | "edit") {
    if (lock.current || latestCase || (action === "approve" && !canApprove(draft)) || !isPending(draft) || data?.decision !== "ACTION") return;
    lock.current = true; setPending(true); setError(""); setNotice(""); setMissing([]); setChanges([]); setLatestCase(null);
    try {
      const result = action === "edit" ? await api.edit(draft.draft_id, body.trim()) : await api.act(draft.draft_id, action);
      setDrafts((old) => old.map((d) => d.draft_id === draft.draft_id ? result : d));
      setSelected(null);
      setEditing(null);
      setNotice(action === "edit" ? "새 버전으로 저장했어요. 내용을 다시 확인해 주세요." : action === "approve" ? "모의 보낸 편지함에 저장했어요. 실제 제출은 직접 해 주세요." : "요청서를 거절했어요. 모의 보낸 편지함에는 저장하지 않았어요.");
    } catch (e) { await failed(e, draft); } finally { lock.current = false; setPending(false); }
  }
  const clauses = pass?.contract.clauses?.filter(c => !c.text.includes("데이터·도메인이 채움")) ?? [];
  const cites = drafts.flatMap((d) => d.citations || []).filter((c, i, all) => all.findIndex((other) => other.citation_id === c.citation_id) === i);
  const place = pass ? placeOf(pass) : "이용권";
  const back = () => window.history.pushState(null, "", window.location.pathname);
  const review = () => { window.history.pushState(null, "", "?view=drafts"); window.scrollTo(0, 0); };
  const feedback = <>
    {error && <div className="td-err mt-12" role="alert" ref={el => { el?.scrollIntoView({ block: "nearest" }); }}>
      <b>{error}</b>{missing.length > 0 && <Needs items={missing.map(missingLabel)} />}
      {changes.length > 0 && <p className="sub mt-4">바뀐 것 · {changes.join(", ")}</p>}
      <button type="button" className="btn sec sm mt-12" onClick={() => latestCase ? router.push(`/cases/${encodeURIComponent(latestCase)}`) : retry()}>{latestCase ? "최신 사건 확인하기" : "다시 불러오기"}</button></div>}
    {notice && <div className="guard mt-12" role="status" ref={el => { el?.scrollIntoView({ block: "nearest" }); }}><div><b>{notice}</b><br /><Link className="link" href="/records?f=outbox">처리 기록 보기<TdIcon name="right" /></Link></div></div>}
  </>;
  const title = place === "이용권" ? "확인 결과" : place;

  if (!data) return <ProductShell current="/cases" back="/" title="확인하는 중"><div className="td-case">
    {error ? feedback : <>
      <Lead face="E07" title="내 이용권과 대조하고 있어요.">{slow ? "평소보다 오래 걸리고 있어요. 이 화면을 닫아도 계속 확인해요." : fallback ? "연결이 느려서 2초마다 다시 확인하고 있어요." : "끝난 단계만 표시해요. 닫아도 계속 확인해요."}</Lead>
      <section aria-label="확인 진행 상황" role="status"><TaskTimeline groups={[{ title: "끝낸 일", steps: events.filter((e) => STEPS.includes(e.step as typeof STEPS[number])).map((e) => ({ key: e.step, state: "done" as const, title: STEP_LABELS[STEPS.indexOf(e.step as typeof STEPS[number])] })) }]} /></section></>}
  </div></ProductShell>;

  const m = data.money, action = data.decision === "ACTION", hold = data.decision === "HOLD", closure = data.classification?.notice_type === "closure";
  // 목표나 기록이 바뀌어 서버가 요청서를 모두 무효로 한 경우. 같은 소식을 다시 넣으면 지금 기준으로 새로 준비해요.
  const dead = action && !latestCase && drafts.length > 0 && drafts.every((d) => d.status === "invalidated");
  const waiting = drafts.filter(isPending).length, sent = drafts.filter((d) => d.status === "mock_sent").length;
  const correction = !latestCase && <Fold title="정정 공지가 왔나요?" sub="내용이 바뀌면 다시 확인해요"><NoticeForm correctsNoticeId={data.notice_id} passId={data.pass_id} /></Fold>;
  const evidence = <Fold title={action ? `확인한 근거 ${cites.length + clauses.length + (data.classification?.evidence_quote ? 1 : 0)}개` : "살펴본 내용"} sub="받은 소식 · 계약서 · 관련 기준">
    {data.classification?.evidence_quote && <EvidenceCard source="받은 소식" where="내가 전달한 원문에서" quote={data.classification.evidence_quote} />}
    {clauses.map((c) => <EvidenceCard key={c.clause_id} source={`계약서 · ${c.title}`} where={`${pass?.contract.version ?? 1}번째 판`} quote={c.text} />)}
    {cites.map((c) => <EvidenceCard key={c.citation_id} source={`${sourceName(c.source_id)} ${c.article}`} where={c.source_version ? `${c.source_version.replaceAll("-", ".")} 판` : undefined} quote={c.quote} />)}
    {action && !cites.length && <p className="sub">요청서에 연결된 근거가 아직 없어요. 근거를 확인할 때까지 승인할 수 없어요.</p>}
    <EvidenceBundleButton caseId={data.case_id} className="btn sec sm mt-12" />
  </Fold>;
  const corrected = <>
    {data.supersedes_case_id && <div className="guard mt-16"><div><b>정정 공지를 기준으로 다시 확인했어요.</b> 이전 요청서는 쓸 수 없어요.</div></div>}
    {data.supersedes_case_id && <CorrectionImpact caseId={id} />}
    {dead && <div className="guard amber mt-16"><div><b>전에 만든 요청서는 승인할 수 없어요.</b> 목표나 기록이 바뀌었어요. 같은 소식을 다시 넣으면 지금 기준으로 새로 준비해요.{changes.length > 0 && <><br />바뀐 것 · {changes.join(", ")}</>}<br />
      <Link className="link" href={`/notices/new?pass=${encodeURIComponent(data.pass_id)}`}>받은 소식 다시 넣기<TdIcon name="right" /></Link></div></div>}
    {latestCase && !error && <div className="guard amber mt-16"><div><b>정정 공지로 다시 판단했어요.</b> 이 사건의 요청서는 더 이상 승인할 수 없어요.<br />
      <button type="button" className="link" onClick={() => router.push(`/cases/${encodeURIComponent(latestCase)}`)}>최신 사건 확인하기<TdIcon name="right" /></button></div></div>}
  </>;

  // 확인 필요(보류)·별일 없음: 초안은 0개. 무엇이 있으면 다시 판단하는지 먼저 말해요.
  if (!action) return <ProductShell current="/cases" back="/" title={title} cta={hold && !latestCase ? <Link className="btn pri" href={`/notices/new?pass=${encodeURIComponent(data.pass_id)}`}>자료 추가하기</Link> : undefined}><div className="td-case">
    <Lead face={hold ? "E12" : "E11"} chip={DECISION_LABEL[data.decision]} tone={hold ? "amber" : ""} title={hold ? data.reasons.includes("missing_notice_source") ? "공식 공지가 필요해요." : holdTitle(data.reasons) : "새로 할 일이 없어요."}>{data.summary}</Lead>
    {!dead && feedback}{corrected}
    {hold && !!data.checklist?.length && <section className="hold-guide" aria-labelledby="hold-guide-title">
      <h2 id="hold-guide-title" className="lbl-s">이 내용을 확인해 주세요</h2>
      <ul>{data.checklist.map((item) => <li key={item}>{missingLabel(item)}</li>)}</ul>
      {!latestCase && <p className="help mt-8">새로 받은 공지나 자료는 아래 ‘자료 추가하기’에서 알려 주세요.</p>}
    </section>}
    {hold && <p className="help mt-12">확인이 끝날 때까지 요청서를 만들지 않아요. 확인되지 않은 소식은 사실로 치지 않아요.</p>}
    <div className="folds">
      <Fold title={hold ? "왜 보류했나요?" : "왜 알리지 않았나요?"}>
        <p className="p">{data.summary}</p>{changeConditions(data.reasons).map((x) => <p className="sub mt-8" key={x}>{x}</p>)}
        <Link href="/records" className="link">처리 기록 보기<TdIcon name="right" /></Link></Fold>
      {evidence}
      {hold && !latestCase && <Fold title="떼돈에게 계속 맡기기" sub="자료가 오면 이어서 확인해요"><GoalEntry caseId={id} /></Fold>}
      {correction}
    </div>
  </div></ProductShell>;

  if (view === "drafts") return <ProductShell current="/cases" back={`/cases/${encodeURIComponent(id)}`} title="요청서 검토"><div className="td-case">
    <Lead title={waiting ? `요청서 ${waiting}건을 봐 주세요.` : dead ? "이 요청서는 이제 쓸 수 없어요." : sent && !latestCase ? "이제 복사해서 직접 내면 돼요." : "검토할 요청서가 없어요."}>{MOCK_SEND_NOTICE}</Lead>
    {!dead && feedback}{corrected}
    {drafts.map((draft) => { const open = isPending(draft); return <article className="letter-card" key={draft.draft_id} aria-label={draft.title}>
      <div className="row between"><span className="who">{ROUTE_LABEL[draft.route]}에 보낼 요청서</span><Chip tone={draft.status === "mock_sent" ? "forest" : open ? "amber" : ""}>{DRAFT_LABEL[draft.status ?? "pending_approval"]}</Chip></div>
      <h2 className="h-lg mt-8">{draft.title}</h2>
      {editing === draft.draft_id ? <div className="sj">
        <TextArea maxLength={5000} label="요청서 본문 수정" value={body} disabled={pending} onChange={(e) => setBody(e.target.value)} />
        <div className="btn-row mt-12"><button type="button" className="btn sec" disabled={pending} onClick={() => setEditing(null)}>수정 취소</button>
          <button type="button" className="btn pri" disabled={pending || !body.trim() || body.trim() === draft.body} onClick={() => act(draft, "edit")}>{pending ? "저장 중…" : "새 버전 저장"}</button></div>
      </div> : <div className="paper product-draft-body mt-8">{draft.body}</div>}
      {draft.status === "mock_sent" && !latestCase && <SubmitGuide text={draft.body} route={draft.route} primary={!waiting && draft === drafts.find((d) => d.status === "mock_sent")} />}
      {open && checked[draft.draft_id] && <Checked c={checked[draft.draft_id]} />}
      {open && over(draft) && <div className="guard amber mt-12"><div><b>승인할 수 있는 24시간이 지났어요.</b> 금액과 근거가 그대로인지 다시 확인해야 승인할 수 있어요.</div></div>}
      {open && !over(draft) && deadlineText(draft) && <p className="cap mt-8">{deadlineText(draft)}까지 승인할 수 있어요.</p>}
      {open && !draft.citations?.length && <p className="guard amber mt-12">근거를 확인할 때까지 승인할 수 없어요.</p>}
      {!!draft.missing_info?.length && <><h3 className="lbl-s">채워야 할 것</h3><Needs items={draft.missing_info.map(missingLabel)} /></>}
      {(draft.evidence || []).length > 0 && <p className="cap mt-8">함께 볼 자료 · {draft.evidence!.map((e) => e.label).join(", ")}</p>}
      {open && editing !== draft.draft_id && <>
        {over(draft) ? <button type="button" className="btn pri mt-16" disabled={pending || !!editing || !!latestCase} onClick={() => reverify(draft)}>{pending ? "다시 확인하고 있어요…" : "지금 자료로 다시 확인하기"}</button>
          : <button type="button" className="btn pri mt-16" disabled={pending || !!editing || !canApprove(draft)} onClick={() => setSelected(draft)}>내용 확인했어요</button>}
        <div className="btn-row"><button type="button" className="btn text" disabled={pending || !!editing} onClick={() => { setBody(draft.body); setEditing(draft.draft_id); }}>본문 수정</button>
          <button type="button" className="btn text" style={{ color: "var(--ink-3)" }} disabled={pending || !!editing} onClick={() => act(draft, "reject")}>이 요청서 거절하기</button></div></>}
    </article>; })}
    <button type="button" className="btn sec" onClick={back}>확인 결과로 돌아가기</button>
    <div className="sj"><ApprovalSheet open={!!selected} busy={pending} onClose={() => setSelected(null)} title="모의 보낸 편지함에 저장할까요?" note={<><b>실제로 보내지 않아요.</b> {selected ? ROUTE_LABEL[selected.route] : ""} 제출은 직접 해 주세요.</>}
      rows={selected ? [["보낼 곳", ROUTE_LABEL[selected.route]], ["금액", selected.route === "card_company" ? `${won(m?.remaining_installment_principal)} · 남은 할부` : `${won(m?.unused_value)} · 단순 환산`],
        ["근거", `${[...new Set(selected.citations?.map((c) => c.article))].slice(0, 2).join(" · ") || "없음"}${(selected.citations?.length ?? 0) > 2 ? ` 외 ${selected.citations!.length - 2}개` : ""}`], ["버전", checked[selected.draft_id] ? "다시 확인한 새 버전" : selected.supersedes_draft_id ? "고친 버전" : "처음 버전"]] : []}
      footer={<><Button variant="outline" disabled={pending} onClick={() => setSelected(null)}>돌아가기</Button><Button disabled={pending || !selected || !canApprove(selected) || over(selected)} onClick={() => selected && act(selected, "approve")}>{pending ? "저장 중…" : "승인하고 모의 저장"}</Button></>}>
      <details className="fold mt-12"><summary>본문 다시 보기</summary><div className="paper product-draft-body">{selected?.body}</div></details>
    </ApprovalSheet></div>
  </div></ProductShell>;

  return <ProductShell current="/cases" back="/" title={title} cta={latestCase ? <Link className="btn pri" href={`/cases/${encodeURIComponent(latestCase)}`}>최신 사건 보기</Link>
    : waiting ? <button type="button" className="btn pri" onClick={review}>요청서 {waiting}건 검토하기</button>
    : drafts.length ? <><Link className="btn pri" href={`/cases/${encodeURIComponent(id)}/refund`}>환불 받았는지 기록하기</Link><button type="button" className="btn text" onClick={review}>요청서 다시 보기</button></> : undefined}><div className="td-case">
    <Lead chip={DECISION_LABEL.ACTION} tone="coral" title={closure ? <>{josa(place, "이", "가")} 문을 닫아요.<br />내 이용권에 영향이 있어요.</> : data.summary} />
    {!dead && feedback}{corrected}
    <div className="keys">
      <div className="kv"><span className="k">못 받은 수업 가치</span><span className="v num">{won(m?.unused_value)}<small>남은 {m?.remaining_sessions ?? "?"}회 · 단순 환산</small></span></div>
      <div className="kv"><span className="k">앞으로 낼 할부</span><span className="v num">{m?.remaining_installment_principal == null ? "해당 없음" : won(m.remaining_installment_principal)}{m?.next_billing_on && <small>다음 청구 {formatDate(m.next_billing_on)}</small>}</span></div>
    </div>
    <p className="help">두 금액은 성격이 달라 더하지 않아요. 실제로 돌려받는 금액은 아직 정해지지 않았어요.</p>
    <h2 className="lbl-s">떼돈이 준비한 것</h2>
    {drafts.map((d) => <RowLink key={d.draft_id} onClick={review} title={d.title} end={d.status === "mock_sent" ? "저장함" : d.status === "rejected" ? "거절함" : isPending(d) ? "요청서" : "쓸 수 없음"} />)}
    {!drafts.length && <p className="sub">아직 준비된 요청서가 없어요.</p>}
    {!latestCase && <><h2 className="lbl-s">보낸 뒤에는</h2>
      {data.reasons.includes("expiry_shortened") ? <p className="sub">가게가 기한을 되돌리거나 남은 횟수를 돌려주겠다고 답하면, 그 답을 새 소식으로 넣어 주세요. 다시 확인할게요.</p>
        : <RowLink href={`/cases/${encodeURIComponent(id)}/refund`} title="환불 예정일·받았는지 기록하기" sub={sent ? "가게가 약속한 날을 적으면 그날 여쭤볼게요" : "가게가 날짜를 약속했다면 적어 두세요"} />}
      <GoalEntry caseId={id} /></>}
    <div className="folds">
      {evidence}
      <Fold title="금액은 이렇게 계산했어요"><p className="sub">{m?.basis || "계산 근거를 더 확인해야 해요."}</p></Fold>
      <Fold title="요청할 수 있는 곳과 금액" sub="카드사 · 센터 · 소비자 상담 비교">
        {(data.excluded_routes || []).map((r) => <p className="sub" key={r.route}><b>{ROUTE_LABEL[r.route]}</b>은(는) 뺐어요 · {r.reason}</p>)}
        <RecoveryCompare caseId={id} /><DisputeRoutes caseId={id} /></Fold>
      {!!data.checklist?.length && <Fold title="더 있으면 좋은 자료" sub={`${data.checklist.length}가지`}><Needs items={data.checklist.map(missingLabel)} /></Fold>}
      {correction}
    </div>
  </div></ProductShell>;
}

/** 다시 확인한 결과: 금액·근거·글이 그대로인지, 바뀌었다면 무엇이 바뀌었는지 승인 버튼 앞에서 보여 줘요. */
function Checked({ c }: { c: DraftCheck }) {
  const row = (k: string, same: boolean, was: string, now: string) => <div className="kv"><span className="k">{k}</span><span className="v num">{same ? "그대로예요" : now}{!same && <small>전에는 {was}</small>}</span></div>;
  return <section className="mt-12" aria-label="다시 확인한 결과">
    <h3 className="lbl-s">{c.same ? "다시 확인했어요. 바뀐 것이 없어요" : "다시 확인했더니 바뀐 것이 있어요"}</h3>
    {row("금액", c.money.same, c.money.was.join(", ") || "없음", c.money.now.join(", ") || "없음")}
    {row("근거", c.evidence.same, `${c.evidence.was}개`, c.evidence.was === c.evidence.now ? `${c.evidence.now}개, 내용이 바뀜` : `${c.evidence.now}개`)}
    {row("요청서 글", c.body.same, "다른 글이었어요", "바뀌었어요")}
    <p className="cap mt-8">전에 한 승인은 이어지지 않아요. 다시 승인해 주세요.</p>
  </section>;
}
