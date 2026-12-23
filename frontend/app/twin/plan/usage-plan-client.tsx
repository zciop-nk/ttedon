"use client";
/**
 * /twin/plan — 이용 계획 (F02-01·06·07·08, E06).
 * 이용 습관, 다 못 쓸 이용권, 구매 전 확인, 일정 초안과 승인, 예측과 실제 비교를 한곳에서 본다.
 * 일정은 이용자가 저장을 누른 뒤에만 앱 안 달력에 기록한다. 외부 달력에는 쓰지 않는다.
 */
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed, Loading, useAction, useServer } from "@/components/td/state";
import { Bar, Guard } from "@/components/td/ui";
import { AmountField, DateField, amountOf, todayKst } from "@/components/ui/fields";
import { Select } from "@/components/ui/select";
import { api, request } from "@/lib/api";
import {
  downloadFile, failText, leftover, sessionsText, skipReason,
  type PredictionMatch, type Prepurchase, type SchedulePlan, type SpendWarnings, type UsagePattern,
} from "@/lib/plan-price";
import { passTag, placeOf } from "@/lib/today";
import type { Pass } from "@/lib/types";
import { formatDateKo } from "@/lib/v2-format";

type Data = { passes: Pass[]; pattern: UsagePattern; warnings: SpendWarnings; match: PredictionMatch };
const post = <T,>(path: string, body: unknown) => request<T>(path, { method: "POST", body: JSON.stringify(body) });
const nameOf = (p: Pass) => `${placeOf(p)} · ${p.contract.product_name}${p.contract.expires_on ? ` (${formatDateKo(p.contract.expires_on)}까지)` : ""}`;

export function UsagePlanClient() {
  const { data, error, reload } = useServer<Data>(async (signal) => {
    const [passes, pattern, warnings, match] = await Promise.all([
      api.passes(signal),
      request<UsagePattern>("/api/twin/usage-pattern", { signal }),
      request<SpendWarnings>("/api/twin/spend-warnings", { signal }),
      request<PredictionMatch>("/api/twin/predictions/match", { signal }),
    ]);
    return { passes, pattern, warnings, match };
  });

  return (
    <ProductShell current="/twin" back="/twin" title="이용 계획">
      <p className="p mt-8">내 이용 기록으로 습관을 보고, 앞으로 갈 일정을 만들어요.</p>
      {error ? <Failed message={error} onRetry={reload} /> : !data ? <Loading>이용 기록을 모으고 있어요.</Loading> : <>
        <PatternSection pattern={data.pattern} />
        <WarningSection data={data.warnings} />
        <ScheduleSection passes={data.passes} />
        <PredictionSection passes={data.passes} match={data.match} onSaved={reload} />
      </>}
      <PrepurchaseSection />
    </ProductShell>
  );
}

function PatternSection({ pattern }: { pattern: UsagePattern }) {
  return (
    <section aria-labelledby="up-pattern">
      <h2 className="grp" id="up-pattern">내 이용 습관</h2>
      <p className="sub">{pattern.message}</p>
      {pattern.status === "ok" && ([["요일", pattern.by_weekday?.map((x) => ({ ...x, key: String(x.weekday) }))], ["시간대", pattern.by_hour_band?.map((x) => ({ ...x, key: x.band }))]] as const).map(([title, rows]) => rows && (
        <div key={title}>
          <h3 className="lbl-s mt-12">{title}</h3>
          <ul>{rows.map((r) => (
            <li key={r.key} style={{ display: "grid", gridTemplateColumns: "112px 1fr 44px", gap: 10, alignItems: "center", padding: "6px 0" }}>
              <span>{r.label}</span><span aria-hidden="true"><Bar ratio={r.share} /></span><span className="num" style={{ textAlign: "right" }}>{r.count}번</span>
            </li>
          ))}</ul>
        </div>
      ))}
      {pattern.basis && <p className="cap mt-8">{pattern.basis}</p>}
    </section>
  );
}

function WarningSection({ data }: { data: SpendWarnings }) {
  return (
    <section aria-labelledby="up-warn">
      <h2 className="grp" id="up-warn">다 못 쓸 수 있는 이용권</h2>
      {data.warnings.length === 0 ? <p className="sub">지금 기록으로는 찾지 못했어요. 기록이 적은 이용권은 빠졌을 수 있어요.</p> : (
        <ul>{data.warnings.map((w) => (
          <li key={w.pass_id}>
            <Link className="rowlink" href={`/passes/${encodeURIComponent(w.pass_id)}`}>
              <span className="t"><b>{w.product_name}</b><span>{w.message}</span>
              </span>
            </Link>
          </li>
        ))}</ul>
      )}
      <p className="cap mt-8">{data.note}</p>
    </section>
  );
}

function ScheduleSection({ passes }: { passes: Pass[] }) {
  const { busy, run } = useAction();
  const [days, setDays] = useState(30);
  const [plan, setPlan] = useState<SchedulePlan | null>(null);
  const [saved, setSaved] = useState(false);
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");
  const act = (key: string, job: () => Promise<string>) => run(key, async () => {
    setMsg(""); setFail("");
    try { setMsg(await job()); } catch (e) { setFail(failText(e)); }
  });
  const skipped = plan?.breakdown.filter((b) => b.scheduled === 0) ?? [];
  const unused = plan?.breakdown.flatMap((b) => { const n = leftover(b, days, todayKst()); return n > 0 ? [{ id: b.pass_id, n }] : []; }) ?? [];
  const passName = (id: string) => { const p = passes.find((x) => x.pass_id === id); return p ? nameOf(p) : "이용권"; };

  return (
    <section aria-labelledby="up-plan">
      <h2 className="grp" id="up-plan">이용 일정 만들기</h2>
      <p className="sub">평소 이용 속도에 맞춰 갈 날을 나눠 드려요. 예약을 대신 하지는 않아요.</p>
      <div className="seg mt-12" role="group" aria-label="일정 기간">
        {[14, 30, 60].map((d) => <button key={d} type="button" aria-pressed={days === d} disabled={!!busy} onClick={() => { setDays(d); setPlan(null); setSaved(false); setMsg(""); }}>{d}일</button>)}
      </div>
      <button type="button" className="btn pri mt-12" disabled={!!busy || passes.length === 0} onClick={() => act("make", async () => {
        const out = await post<SchedulePlan>("/api/twin/schedule", { horizon_days: days });
        setPlan(out); setSaved(false);
        return out.event_count ? `일정 ${out.event_count}개를 만들었어요. 확인한 뒤 저장해 주세요.` : "지금은 넣을 일정이 없어요.";
      })}>{busy === "make" ? "만드는 중…" : plan ? "다시 만들기" : "일정 초안 만들기"}</button>
      {passes.length === 0 && <p className="cap mt-8">먼저 이용권을 등록해 주세요. <Link className="link" href="/register">등록하기</Link></p>}
      <div aria-live="polite">{msg && <Guard icon="check">{msg}</Guard>}</div>
      {fail && <div className="td-err mt-12" role="alert">{fail}</div>}
      {plan && plan.events.length > 0 && <>
        <ul className="mt-12" style={{ maxHeight: 360, overflowY: "auto" }} tabIndex={0} aria-label="일정 초안">
          {plan.events.map((e) => (
            <li key={`${e.pass_id}-${e.date}-${e.title}`} className="rowlink"><span className="t"><b>{formatDateKo(e.date)} ({e.weekday})</b><span>{e.title}</span></span></li>
          ))}
        </ul>
        <div className="btn-row mt-12">
          <button type="button" className="btn sec sm" disabled={!!busy} onClick={() => act("ics", async () => {
            await downloadFile(`/api/twin/schedule/${encodeURIComponent(plan.plan_id)}.ics`, "ttedon-schedule.ics");
            return "달력 파일 내려받기를 시작했어요. 파일을 열면 내 달력에 넣을 수 있어요.";
          })}>{busy === "ics" ? "받는 중…" : "달력 파일 받기"}</button>
          <button type="button" className="btn pri sm" disabled={!!busy || saved} onClick={() => act("save", async () => {
            await post(`/api/twin/schedule/${encodeURIComponent(plan.plan_id)}/approve`, { approved: true });
            setSaved(true);
            return "떼돈에 저장했어요. 다른 달력에는 넣지 않았어요.";
          })}>{busy === "save" ? "저장하는 중…" : saved ? "저장했어요" : "이 일정 저장하기"}</button>
        </div>
      </>}
      {unused.length > 0 && <Guard tone="amber">
        <b>이 일정대로면 다 못 써요</b>
        {unused.map((u) => <p key={u.id}>{passName(u.id)}: {u.n}회가 남아요. 더 자주 가거나 양도·연장을 알아보세요.</p>)}
      </Guard>}
      {skipped.length > 0 && <>
        <h3 className="lbl-s mt-12">일정에 넣지 못한 이용권</h3>
        <ul>{skipped.map((b) => <li key={b.pass_id} className="cap">{passName(b.pass_id)}: {skipReason(b.reason)}</li>)}</ul>
      </>}
    </section>
  );
}

function PredictionSection({ passes, match, onSaved }: { passes: Pass[]; match: PredictionMatch; onSaved: () => void }) {
  const { busy, run } = useAction();
  const [passId, setPassId] = useState("");
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");
  const chosen = passId || passes[0]?.pass_id || "";
  const passName = (id: string) => { const p = passes.find((x) => x.pass_id === id); return p ? nameOf(p) : "지운 이용권"; };
  return (
    <section aria-labelledby="up-match">
      <h2 className="grp" id="up-match">예측과 실제 비교</h2>
      <p className="sub">저장해 두면 30일 뒤 실제로 얼마나 갔는지 비교해 드려요.</p>
      {passes.length > 0 && <form onSubmit={(e: FormEvent) => {
        e.preventDefault();
        void run("save", async () => {
          setMsg(""); setFail("");
          try {
            const out = await post<{ predicted_used_sessions: number | null; target_on: string }>("/api/twin/predictions", { pass_id: chosen, horizon_days: 30 });
            setMsg(`${formatDateKo(out.target_on)}까지 ${sessionsText(out.predicted_used_sessions)} 쓸 것으로 저장했어요.`);
            onSaved();
          } catch (err) { setFail(failText(err)); }
        });
      }}>
        <div className="field mt-12"><label htmlFor="up-pass">이용권</label>
          <Select id="up-pass" label="이용권" value={chosen} onChange={setPassId}
            options={passes.map((p) => ({ value: p.pass_id, label: nameOf(p), description: passTag(p, passes) || undefined }))} /></div>
        <button type="submit" className="btn sec mt-12" disabled={!!busy}>{busy ? "저장하는 중…" : "지금 예측 저장하기"}</button>
      </form>}
      <div aria-live="polite">{msg && <Guard icon="check">{msg}</Guard>}</div>
      {fail && <div className="td-err mt-12" role="alert">{fail}</div>}
      {match.matched_count > 0 && <p className="p mt-12">비교한 {match.matched_count}건 중 {match.hit_count}건이 맞았어요. 평균 차이는 {match.mean_abs_error_sessions}회예요.</p>}
      {match.items.length === 0 ? <p className="sub mt-12">아직 저장한 예측이 없어요.</p> : (
        <ul className="mt-12">{match.items.map((i) => (
          <li key={i.snapshot_id} className="rowlink"><span className="t"><b>{passName(i.pass_id)}</b>
            <span>{formatDateKo(i.as_of)}에 예측 · {sessionsText(i.predicted_used_sessions)}</span>
            <span>{i.status === "pending" ? `${formatDateKo(i.target_on)}에 비교해요` : i.message}</span></span></li>
        ))}</ul>
      )}
    </section>
  );
}

function PrepurchaseSection() {
  const { busy, run } = useAction();
  const [price, setPrice] = useState("");
  const [sessions, setSessions] = useState("");
  const [until, setUntil] = useState("");
  const [weekly, setWeekly] = useState("");
  const [out, setOut] = useState<Prepurchase | null>(null);
  const [fail, setFail] = useState("");
  // 오늘 날짜는 날짜를 고른 뒤에만 읽는다. 미리 만든 화면에 빌드한 날이 굳지 않게 한다.
  const won = amountOf(price), count = amountOf(sessions);
  const pace = weekly.trim() ? Number(weekly) : undefined;
  const ready = won != null && won > 0 && count != null && count > 0 && !!until && until > todayKst() && (pace === undefined || (Number.isFinite(pace) && pace >= 0 && pace <= 14));
  const change = (set: (v: string) => void) => (v: string) => { set(v); setOut(null); };
  return (
    <section aria-labelledby="up-buy">
      <h2 className="grp" id="up-buy">사기 전에 확인하기</h2>
      <p className="sub">새 이용권을 끝까지 쓸 수 있을지, 지금까지의 이용 속도와 비교해요.</p>
      <form onSubmit={(e: FormEvent) => {
        e.preventDefault();
        if (!ready) return;
        void run("check", async () => {
          setFail(""); setOut(null);
          try {
            setOut(await post<Prepurchase>("/api/twin/prepurchase-warning", { price: won, total_sessions: count, expires_on: until, ...(pace !== undefined ? { weekly_uses: pace } : {}) }));
          } catch (err) { setFail(failText(err)); }
        });
      }}>
        <AmountField id="up-price" className="mt-12" label="가격" value={price} onChange={change(setPrice)} disabled={!!busy} />
        <AmountField id="up-count" className="mt-12" label="횟수" unit="회" value={sessions} onChange={change(setSessions)} max={10_000} placeholder="예: 30" disabled={!!busy} />
        <DateField id="up-until" className="mt-12" label="끝나는 날" value={until} onChange={change(setUntil)} disabled={!!busy} />
        <div className="field mt-12"><label htmlFor="up-weekly">일주일에 갈 횟수 (선택)</label>
          <input id="up-weekly" className="inp num" inputMode="decimal" value={weekly} maxLength={4} placeholder="예: 2" disabled={!!busy} onChange={(e) => change(setWeekly)(e.target.value.replace(/[^\d.]/g, ""))} />
          <p className="help">비워 두면 내 이용 기록으로 계산해요.</p></div>
        <button type="submit" className="btn pri mt-12" disabled={!!busy || !ready}>{busy ? "계산하는 중…" : "다 쓸 수 있을지 보기"}</button>
      </form>
      {fail && <div className="td-err mt-12" role="alert">{fail}</div>}
      <div aria-live="polite">{out && <Guard icon={out.level === "ok" ? "check" : "shield"} tone={out.level === "warn" ? "coral" : out.level === "unknown" ? "amber" : ""}>
        <b>{out.level === "warn" ? "다 못 쓸 수 있어요" : out.level === "ok" ? "이 속도면 다 쓸 수 있어요" : "아직 비교할 수 없어요"}</b>
        {out.messages.map((m) => <p key={m}>{m}</p>)}
        {out.level === "unknown" && <p>일주일에 갈 횟수를 적으면 계산할 수 있어요.</p>}
      </Guard>}</div>
    </section>
  );
}
