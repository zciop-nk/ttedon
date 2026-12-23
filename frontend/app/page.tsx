"use client";
// H1 첫 화면 = 떼돈과의 대화. 떼돈이 오늘 일을 먼저 말하고, 바로 아래에서 이어서 묻고 답해요.
// 처음 온 사람은 대화로 이름을 나눠요(components/onboarding-chat).
// 가장 급한 일 하나만 크게, 나머지는 접어 둬요. 순서는 서버 GET /api/priorities 를 따르고(lib/today.ts), 숫자는 서버 값 그대로예요.
import Link from "next/link";
import { useEffect, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { OpportunityPanel } from "@/components/opportunity-panel";
import { ProactiveVoiceCard } from "@/components/proactive-voice";
import { AgentChat } from "@/components/agent-chat";
import { OnboardingChat } from "@/components/onboarding-chat";
import { firstMeetDone } from "@/lib/first-meet";
import { Sheet } from "@/components/ui";
import { RowLink, State, TodayAction } from "@/components/td/flow";
import { Face, SCENE } from "@/components/td/ui";
import { TdIcon } from "@/components/td/icon";
import { CrayonLine } from "@/components/td/crayon";
import { SecHead } from "@/components/td/v41";
import { api, errorMessage, getCase, request, v15, wave, type Goal, type LoanView, type RefundCheck, type WeeklyBriefing } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import { goalStatus } from "@/lib/goal";
import { activeCasesWithFailures } from "@/lib/inbox";
import { nextCheck, todayItems, type Priority } from "@/lib/today";
import type { Case, Pass } from "@/lib/types";

const won = (n?: number) => n ? `${n.toLocaleString("ko-KR")}원` : undefined;
// 이만큼은 접지 않고 바로 보여 줘요. 한두 개를 접어 두면 한 번 더 눌러야만 알 수 있어요.
const OPEN_ROWS = 2;

type Data = { active: Case[]; all: Case[]; passes: Pass[]; loans: LoanView[]; refunds: RefundCheck[]; goals: Goal[]; priorities: Priority[];
  name: string | null; today: string; label: string; week: WeeklyBriefing | null; partial: boolean };

// 한 가지 자료를 못 불러와도 홈 전체가 깨지지 않게, 자료마다 따로 받아요.
// 중단(AbortError)만 그대로 올리고, 나머지 오류는 기본값으로 바꾼 뒤 partial 로 알려요.
function part<T>(job: Promise<T>, fallback: T, onFail: (e: unknown) => void): Promise<T> {
  return job.catch(e => {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    onFail(e); return fallback;
  });
}

export default function Home() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState("");
  const [more, setMore] = useState(false);
  const [week, setWeek] = useState(false);
  const [met, setMet] = useState(true);
  const [ask, setAsk] = useState<string>();
  useEffect(() => {
    const abort = new AbortController();
    const signal = abort.signal;
    const failures: unknown[] = [];
    const fail = (e: unknown) => { failures.push(e); };
    Promise.all([
      part(api.records(signal).then(records => activeCasesWithFailures(records, id => getCase(id, signal), id => api.drafts(id, signal))),
        { cases: [], failed: 0 }, fail),
      part(v15.cases(signal), [] as Case[], fail), part(api.passes(signal), null as Pass[] | null, fail), part(v15.loans(signal), null as LoanView[] | null, fail),
      part(wave.refundChecks(signal).then(r => r.checks), [] as RefundCheck[], fail),
      part(wave.goals(signal), [] as Goal[], fail),
      request<Priority[]>("/api/priorities", { signal }).catch(() => [] as Priority[]),
      v15.profile(signal).catch(() => ({ display_name: null })),
      wave.weekly(signal).catch(() => null),
    ]).then(([active, all, passes, loans, refunds, goals, priorities, profile, week]) => {
      if (signal.aborted) return;
      // 이용권과 빌려준 돈을 둘 다 못 불러왔으면 보여 줄 게 없어서 전체 오류로 알려요.
      if (passes === null && loans === null) { setError(errorMessage(failures[0])); return; }
      setError("");  // 탭을 오가도 화면 상태가 남아 있어서, 다시 불러왔으면 지난 오류를 지워요.
      const now = new Date();
      setData({ active: active.cases, all, passes: passes ?? [], loans: loans ?? [], refunds, goals, priorities, name: profile.display_name, week,
        partial: failures.length > 0 || active.failed > 0,
        today: now.toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" }),
        label: now.toLocaleDateString("ko-KR", { timeZone: "Asia/Seoul", month: "long", day: "numeric", weekday: "long" }) });
      setMet(!!profile.display_name || firstMeetDone());
    }).catch(e => { if (!signal.aborted) setError(errorMessage(e)); });
    return () => abort.abort();
  }, []);

  if (error) return <ProductShell current="/"><State face={SCENE.check} title="약속을 불러오지 못했어요" alert
    action={<button type="button" className="btn pri" onClick={() => window.location.reload()}>다시 불러오기</button>}>{error}</State></ProductShell>;
  if (!data) return <ProductShell current="/"><div className="home-wait" role="status"><span className="skel-line w40" aria-hidden /><div className="hero" aria-hidden><span className="skel-line w40" /><span className="skel-line w60" /><span className="skel-line w90" /></div><p className="sub">약속을 살펴보고 있어요.</p></div></ProductShell>;

  const empty = !data.passes.length && !data.loans.length;
  if (!met && !data.partial) return <OnboardingChat onDone={(name, first) => { setData({ ...data, name: name ?? data.name }); setAsk(first); setMet(true); window.scrollTo(0, 0); }} />;

  const latest = data.all.filter(c => !data.all.some(o => o.supersedes_case_id === c.case_id));
  const silent = latest.filter(c => c.decision === "SILENT").length;
  const loans = data.loans.filter(l => l.loan.status !== "completed" && l.loan.status !== "cancelled");
  const items = todayItems(data), [first, ...rest] = items;
  const goals = data.goals.filter(g => g.status !== "completed" && g.status !== "cancelled");
  const next = nextCheck({ loans, refunds: data.refunds, week: data.week?.deadlines ?? [], today: data.today, passes: data.passes });
  // 홈 한 줄에는 짧게만 적고, 누구 이용권인지는 눌러서 여는 이번 주 일정에서 보여 줘요.
  const nextShort = nextCheck({ loans, refunds: data.refunds, week: data.week?.deadlines ?? [], today: data.today });
  const promises = data.passes.length + loans.length;
  const days = data.week?.deadlines ?? [];

  const call = data.name ? `${data.name}님, ` : "";
  const doing = goals.length === 1 ? `/goals/${encodeURIComponent(goals[0].goal_id)}` : "/goals";

  return <><AgentChat current="/" first={ask} quiet intro={<div className="brief-today">
    <p className="day">{data.label}</p>
    {data.partial && <div className="td-note" role="status">
      <span>일부 소식을 불러오지 못했어요. 보이는 내용은 그대로 확인할 수 있어요.</span>
      <button type="button" className="btn xs ghost" onClick={() => window.location.reload()}>다시 불러오기</button></div>}

    {first ? <>
      <h2 className="home-lead">{items.length === 1 ? <>{call}오늘은 이것만 봐 주세요.</> : <>{call}오늘 챙길 일이 <span className="cr">{items.length}개<CrayonLine tone="red" /></span> 있어요.</>}</h2>
      <TodayAction tone={first.tone} chip={first.chip} title={first.title} amount={won(first.amount)} reason={first.reason} face={first.face}>
        <Link className="btn pri" href={first.href}>{first.action}</Link>
      </TodayAction>
      {rest.length > 0 && <section className="mt-12" aria-label="다른 할 일">
        {(more ? rest : rest.slice(0, OPEN_ROWS)).map(x => <RowLink key={x.key} href={x.href} chip={x.chip} tone={x.tone} title={x.title} sub={x.amount ? x.meta : undefined} end={won(x.amount) ?? x.meta} />)}
        {rest.length > OPEN_ROWS && <button type="button" className="rowlink more" aria-expanded={more} onClick={() => setMore(!more)}><span className="t"><b>{more ? "접기" : `${rest.length - OPEN_ROWS}개 더 보기`}</b></span></button>}
      </section>}
    </> : <div className="calm">
      <div><h2 className="h-xl">{data.partial ? "일부 약속을 확인하지 못했어요." : empty ? <>{call}아직<br />챙길 약속이 없어요.</> : <>{call}오늘은<br /><span className="cr">별일 없어요.<CrayonLine /></span></>}</h2>
        <p className="p dim">{data.partial ? "빠진 일정이 있을 수 있어요. 다시 불러와 주세요." : empty ? "이용권이나 빌려준 돈을 하나만 알려 주세요." : "돈 걱정은 잠시 떼어 두세요. 새 소식이 오면 먼저 말할게요."}</p></div>
      <Face k={data.partial ? SCENE.check : empty ? SCENE.empty : SCENE.calm} />
      {empty && !data.partial && <Link className="btn pri" href="/register">첫 약속 등록하기</Link>}
    </div>}

    <div className="quick" role="group" aria-label="바로 하기">
      <Link href="/register"><TdIcon name="plus" />약속 등록</Link>
      <Link href="/notices/new"><TdIcon name="paste" />소식 넣기</Link>
      <button type="button" onClick={() => setWeek(true)}><TdIcon name="cal" />이번 주</button>
    </div>
    {empty && !data.partial && <section className="how" aria-labelledby="how-title">
      <h3 id="how-title">떼돈은 이렇게 챙겨요</h3>
      <ol>
        <li><span><b>약속을 알려 주세요</b>계약서 사진이나 말 한마디면 돼요.</span></li>
        <li><span><b>날짜와 소식을 살펴봐요</b>만료일, 갚을 날, 문 닫는 소식을 봐요.</span></li>
        <li><span><b>할 일이 생기면 먼저 말해요</b>승인 전에는 아무것도 보내지 않아요.</span></li>
      </ol>
      <Link className="link" href="/guide">사용 방법 더 보기</Link>
    </section>}
    {!empty && <section className="watch" aria-label="챙기는 중"><SecHead title="챙기는 중" />
      <RowLink href="/passes" title="내 약속" end={`${promises}건`} />
      {goals.length > 0 && <RowLink href={doing} title="떼돈이 맡은 일" end={`${goals.length}건${goals.length === 1 ? ` · ${goalStatus(goals[0].status).label}` : ""}`} />}
      {next && <RowLink onClick={() => setWeek(true)} title="다음 확인" sub={nextShort?.what} end={formatDate(next.date)} />}
      {silent > 0 && <RowLink href="/records?f=SILENT" title="조용히 지나간 소식" sub="왜 알리지 않았는지 볼 수 있어요" end={`${silent}건`} />}
    </section>}
    <OpportunityPanel />
    <ProactiveVoiceCard />
  </div>} />
    <div className="sj"><Sheet open={week} title="이번 주 일정" onClose={() => setWeek(false)}
      footer={<Link className="sj-btn sj-btn--outline sj-btn--block" href="/refunds">환불 달력 보기</Link>}>
      <div className="td">
        {data.week && <p className="sub">{formatDate(data.week.week_start)} ~ {formatDate(data.week.week_end)}</p>}
        {days.length ? days.map((d, i) => <div className="kv" key={i}><span className="k" style={{ flex: 1 }}>{d.title}{deadlineOwner(data, d)}</span><span className="v num">{formatDate(d.date)}</span></div>)
          : <p className="p mt-12">이번 주에는 정해진 날짜가 없어요.</p>}
        {next && !days.some(d => d.date.slice(0, 10) === next.date) && <div className="kv"><span className="k" style={{ flex: 1 }}>그다음 · {next.what}</span><span className="v num">{formatDate(next.date)}</span></div>}
        {!!data.week?.counts.refunds_in_progress && <div className="kv"><span className="k">환불 기다리는 중</span><span className="v num">{data.week.counts.refunds_in_progress}건</span></div>}
        {!!data.week?.counts.refunds_partial && <div className="kv"><span className="k">일부만 받은 환불</span><span className="v num">{data.week.counts.refunds_partial}건</span></div>}
      </div>
    </Sheet></div>
  </>;
}

// 같은 가게의 기한이 여러 이용권에 있으면(예: 사용자 A·D) 누구 이용권인지 붙여 중복처럼 보이지 않게 해요.
function deadlineOwner(data: Data, d: WeeklyBriefing["deadlines"][number]): string {
  const same = data.week?.deadlines.filter(x => x.title === d.title && x.date === d.date).length ?? 0;
  if (same < 2 || !d.pass_id) return "";
  const owner = data.passes.find(p => p.pass_id === d.pass_id)?.member?.display_name;
  return owner ? ` (${owner})` : "";
}
