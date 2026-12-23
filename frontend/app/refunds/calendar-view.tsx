"use client";
// 환불 달력. 환불뿐 아니라 갚는 날 · 할부 청구일 · 만료일까지 돈과 얽힌 날짜를 한 달력에 모아요 (lib/money-calendar).
// 한 칸에는 이름 2개까지, 3개부터는 '+n 더 보기'. 칸을 누르면 그날 일정이 아래에서 모두 올라와요.
// 상태 바꾸기는 여기서 하지 않고, 일정을 누르면 해당 화면으로 가요.
import Link from "next/link";
import { useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { CrayonCircle, CrayonLine } from "@/components/td/crayon";
import { State } from "@/components/td/flow";
import { TdIcon } from "@/components/td/icon";
import { Failed, Loading, useServer } from "@/components/td/state";
import { Face, SCENE, man } from "@/components/td/ui";
import { Sheet } from "@/components/ui";
import { api, v15, wave, type LoanView } from "@/lib/api";
import { KIND_LABEL, PER_DAY, moneyEvents, whenLabel, type MoneyEvent, type MoneyKind } from "@/lib/money-calendar";
import { calendarEntries, kstDay, ledgerSummary, monthGrid, shiftMonth } from "@/lib/refund-calendar";
import { passTag, placeOf } from "@/lib/today";
import type { Pass } from "@/lib/types";
import s from "./calendar.module.css";

const WEEK = ["일", "월", "화", "수", "목", "금", "토"];
const KINDS = Object.keys(KIND_LABEL) as MoneyKind[];
const dayName = (d: string) => `${Number(d.slice(5, 7))}월 ${Number(d.slice(8))}일 ${WEEK[new Date(`${d}T00:00:00Z`).getUTCDay()]}요일`;

export function RefundCalendar() {
  const { data, error, reload } = useServer(async (signal) => {
    const [checks, passes, loans] = await Promise.all([wave.refundChecks(signal), api.passes(signal).catch(() => [] as Pass[]), v15.loans(signal).catch(() => [] as LoanView[])]);
    const nameOf = (id: string) => { const p = passes.find((x) => x.pass_id === id); if (!p) return "이용권"; const t = passTag(p, passes); return t ? `${placeOf(p)} (${t})` : placeOf(p); };
    const refunds = calendarEntries(checks.checks);
    // 오늘(KST)은 불러올 때 계산해요 — 렌더 중 new Date()는 미리 렌더에 굳어 버려요.
    return { events: moneyEvents(refunds, passes, loans, nameOf), sum: ledgerSummary(refunds), refunds: refunds.length, today: kstDay(new Date().toISOString()) };
  });
  const [ym, setYm] = useState<{ y: number; m: number } | null>(null);
  const [day, setDay] = useState<string | null>(null);
  const [only, setOnly] = useState<MoneyKind | null>(null);

  const shell = (body: React.ReactNode) => <ProductShell current="/refunds" title="환불 달력">{body}</ProductShell>;
  if (error) return shell(<Failed message={error} onRetry={reload} />);
  if (!data) return shell(<Loading>달력을 펼치고 있어요.</Loading>);
  const { events, sum, today } = data;
  if (!events.length) return shell(<State face={SCENE.wait} title="달력이 아직 하얘요" action={<Link className="btn pri" href="/register">약속 등록하기</Link>}>환불 날짜나 갚기로 한 날을 적으면 여기에 표시해 둘게요.</State>);

  const [ty, tm] = today.split("-").map(Number), cur = ym ?? { y: ty, m: tm };
  const prefix = `${cur.y}-${String(cur.m).padStart(2, "0")}-`;
  const month = events.filter((e) => e.date.startsWith(prefix)), used = KINDS.filter((k) => month.some((e) => e.kind === k));
  const pick = only && used.includes(only) ? only : null;
  const seen = month.filter((e) => !pick || e.kind === pick);
  const byDay = new Map<string, MoneyEvent[]>();
  for (const e of seen) byDay.set(e.date, [...(byDay.get(e.date) ?? []), e]);
  const move = (by: number) => { setYm(shiftMonth(cur, by)); setDay(null); };
  const list = day ? byDay.get(day) ?? [] : [];

  return shell(<>
    <div className={s.top}><div>{data.refunds ? <>
      <span className="cap">아직 못 받은 환불</span>
      <div className="amt">{sum.due ? <>{sum.due.toLocaleString("ko-KR")}<small>원</small></> : sum.unknownDue ? "확인 필요" : <>0<small>원</small></>}</div>
      <p className="sub">{sum.open}건 기다리는 중 · 받은 돈 {man(sum.received)}{sum.unknownDue && sum.due ? " · 금액을 모르는 건 뺐어요" : ""}</p></>
      : <><h2 className="h-xl">돈 얽힌 날,<br />여기 다 있어요.</h2></>}</div></div>

    <section className={s.cal} aria-label="달력">
      <span className={s.peek} aria-hidden="true"><Face k={month.some((e) => !e.done) ? SCENE.speak : SCENE.empty} /></span>
      <div className={s.head}>
        <button type="button" className="ib" aria-label="이전 달" onClick={() => move(-1)}><TdIcon name="back" /></button>
        <h2 aria-live="polite"><span className="sr">{cur.y}년 </span><span className="cr crayon-type">{cur.m}월<CrayonLine /></span>{cur.y !== ty && <small>{cur.y}</small>}</h2>
        <button type="button" className="ib" aria-label="다음 달" onClick={() => move(1)}><TdIcon name="right" /></button>
        {(cur.y !== ty || cur.m !== tm) && <button type="button" className={s.now} onClick={() => setYm(null)}>오늘로</button>}
      </div>
      {used.length > 1 && <div className={s.kinds} role="group" aria-label="일정 종류">{used.map((k) =>
        <button key={k} type="button" aria-pressed={pick === k} onClick={() => setOnly(pick === k ? null : k)}><i className={s[k]} aria-hidden="true" />{KIND_LABEL[k]}</button>)}</div>}
      <div className={s.week} aria-hidden="true">{WEEK.map((w, i) => <span key={w} className={i === 0 ? s.sun : ""}>{w}</span>)}</div>
      <div role="group" aria-label={`${cur.y}년 ${cur.m}월`}>{monthGrid(cur.y, cur.m).map((wk, i) => <div key={i} className={s.row}>
        {wk.map((d, j) => {
          if (!d) return <span key={j} className={s.day} />;
          const all = byDay.get(d) ?? [], isToday = d === today;
          // 같은 이름표가 여러 번 나오면(예: 이용권 둘 다 같은 날 할부) 한 번만 보여 주고 나머지는 '+n'으로 접어요.
          const uniq = [...new Map(all.map((e) => [e.short, e])).values()];
          const show = uniq.slice(0, PER_DAY), more = Math.max(0, all.length - show.length);
          const inner = <><span className={`${s.n} ${isToday ? s.today : ""} ${j === 0 ? s.sun : ""}`}>{isToday && <CrayonCircle />}<b>{Number(d.slice(8))}</b></span>
            {show.map((e) => <span key={e.key} className={`${s.tag} ${s[e.kind]} ${e.done ? s.over : ""}`}>{e.short}</span>)}
            {more > 0 && <span className={s.more}>+{more} 더 보기</span>}</>;
          return all.length ? <button key={d} type="button" className={s.day} aria-label={`${dayName(d)}${isToday ? ", 오늘" : ""}, 일정 ${all.length}개: ${all.map((e) => e.title).join(", ")}`} onClick={() => setDay(d)}>{inner}</button>
            : <span key={d} className={s.day} aria-label={isToday ? `${dayName(d)}, 오늘` : undefined}>{inner}</span>;
        })}
      </div>)}</div>
    </section>

    <section aria-label={`${cur.m}월 일정`}><h2 className="lbl-s">{cur.m}월에 챙길 날</h2>
      {byDay.size ? [...byDay].map(([d, l]) => <div className={s.agenda} key={d}>
        <div className={`${s.date} ${d === today ? s.isToday : ""}`}><b>{Number(d.slice(8))}</b><span>{WEEK[new Date(`${d}T00:00:00Z`).getUTCDay()]}</span></div>
        <div className={s.items}>{l.map((e) => <Item key={e.key} e={e} />)}</div></div>)
        : <p className="p dim">{cur.m}월은 아직 하얘요. 옆으로 넘겨 다른 달을 볼 수 있어요.</p>}</section>
    <p className="help mt-24">계좌는 보지 않아요. 직접 알려 준 날짜와 금액만 표시해요.</p>

    <div className="sj"><Sheet open={!!day && list.length > 0} title={day ? dayName(day) : ""} onClose={() => setDay(null)}>
      <div className="td"><p className={s.when}><span className="crayon-type">{day && whenLabel(day, today)}</span><span>일정 {list.length}개</span></p>{list.map((e) => <Item key={e.key} e={e} />)}</div>
    </Sheet></div>
  </>);
}

function Item({ e }: { e: MoneyEvent }) {
  return <Link className={`${s.item} ${e.done ? s.over : ""}`} href={e.href}>
    <i className={s[e.kind]} aria-hidden="true" /><span className={s.tx}><b>{e.title}</b><span>{e.sub}</span></span>
    {e.amount != null && e.amount > 0 && <span className={`${s.won} num`}>{man(e.amount)}</span>}<TdIcon name="right" /></Link>;
}
