"use client";
// D. 생활 일정 변화 기반 재계획 — POST/GET /api/portfolio (가용 시간·changed·changed_fields).
// 요일별 주당 가용 횟수를 저장하면 서버가 만료 전 소진 가능성을 다시 계산하고,
// 바뀐 조건이 있으면 changed_fields로 알려 줘요. 외부 캘린더에 일정을 만들지 않아요.
import { useEffect, useState } from "react";
import { Chip } from "@/components/td/ui";
import { core4, errorMessage, type PortfolioAnalysis } from "@/lib/api";
import { changedFieldsLabel, feasibilitySummary, slotsToAvailability, WEEKDAYS, weeklyToSlots } from "@/lib/award";
import { formatDate } from "@/lib/copy";

const MAX_SLOTS = 7;

export function AvailabilityEditor() {
  const [slots, setSlots] = useState<number[]>(() => WEEKDAYS.map(() => 0));
  const [analysis, setAnalysis] = useState<PortfolioAnalysis | null>(null);
  const [badge, setBadge] = useState<{ tone: "amber" | "forest" | "line"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [fail, setFail] = useState("");

  useEffect(() => {
    const ac = new AbortController();
    (async () => {
      try {
        const got = await core4.portfolioGet(ac.signal);
        let weekly: [number, number][] | undefined;
        if ("stored" in got && got.stored) weekly = got.stored.weekly;
        const init = weeklyToSlots(weekly);
        if (ac.signal.aborted) return;
        setSlots(init);
        const res = await core4.portfolioAnalyze({ availability: slotsToAvailability(init), save: false });
        if (!ac.signal.aborted) setAnalysis(res);
      } catch (e) {
        if (!ac.signal.aborted) setFail(errorMessage(e));
      }
    })();
    return () => ac.abort();
  }, []);

  const change = (weekday: number, delta: number) => {
    setSlots((cur) => cur.map((n, i) => (i === weekday ? Math.max(0, Math.min(MAX_SLOTS, n + delta)) : n)));
    setBadge(null);
  };

  async function save() {
    setBusy(true); setFail(""); setBadge(null);
    try {
      const out = await core4.portfolioAnalyze({ availability: slotsToAvailability(slots), save: true });
      setAnalysis(out);
      const label = changedFieldsLabel(out.changed_fields ?? []);
      if (out.changed) {
        setBadge({ tone: "amber", text: label ? `${label}이 바뀌어 다시 계산했어요` : "조건이 바뀌어 다시 계산했어요" });
      } else {
        setBadge({ tone: "forest", text: "저장했어요. 달라진 건 없어요." });
      }
    } catch (e) { setFail(errorMessage(e)); } finally { setBusy(false); }
  }

  const any = slots.some((n) => n > 0);
  return <section className="mt-12" aria-label="일주일에 몇 번 갈 수 있나요?">
    <div className="row between" style={{ gap: 8, flexWrap: "wrap" }}>
      <h3 className="lbl-s" style={{ margin: 0 }}>일주일에 몇 번 쓸 수 있나요?</h3>
      {badge ? <Chip tone={badge.tone} sm>{badge.text}</Chip> : analysis?.calendar.availability_confirmed ? <Chip tone="forest" sm>적은 요일로 계산했어요</Chip> : null}
    </div>
    <p className="sub mt-4">요일마다 몇 번 갈 수 있는지 적으면, 만료일까지 다 쓸 수 있는지 알려 드려요.</p>
    <div className="mt-8">
      {WEEKDAYS.map((label, i) => <div key={label} style={{ display: "grid", gridTemplateColumns: "28px 1fr", alignItems: "center", gap: 8, marginTop: 6 }}>
        <b style={{ fontSize: 15 }}>{label}</b>
        <div className="stepper">
          <button type="button" aria-label={`${label}요일 한 번 줄이기`} disabled={busy || slots[i] <= 0} onClick={() => change(i, -1)}>−</button>
          <output aria-live="polite">{slots[i]}회</output>
          <button type="button" aria-label={`${label}요일 한 번 늘리기`} disabled={busy || slots[i] >= MAX_SLOTS} onClick={() => change(i, 1)}>+</button>
        </div>
      </div>)}
    </div>
    {fail && <div className="td-err mt-12" role="alert">{fail}</div>}
    <button type="button" className="btn sec sm mt-12" disabled={busy} onClick={save}>{busy ? "다시 계산하고 있어요…" : "저장하고 계산하기"}</button>
    {!any && <p className="cap mt-8">아직 적은 요일이 없어요. 하루라도 적어 주세요.</p>}

    {analysis?.items?.length ? <div className="mt-12">
      <h3 className="lbl-s">만료 전에 다 쓸 수 있을까요?</h3>
      {analysis.items.map((it) => <div className="ev" key={it.pass_id}>
        <b>{it.business_name}</b>
        <p className="sub mt-4">{feasibilitySummary(it.feasibility)}</p>
        {it.feasibility.computed && it.feasibility.basis && <p className="cap mt-4">근거 · {it.feasibility.basis}</p>}
        {it.feasibility.busy_days && it.feasibility.busy_days.length > 0 && <p className="cap mt-4">개인 일정과 겹친 날 · {it.feasibility.busy_days.map((d) => formatDate(d)).join(", ")}</p>}
        {it.schedule_conflicts.map((c, i) => <p key={i} className="guard amber mt-8">{formatDate(c.date)} {c.deadline} 마감일에 다른 일정이 있어요{c.event_title ? ` (${c.event_title})` : ""}</p>)}
      </div>)}
      <p className="cap mt-8">{analysis.calendar.note ?? "다른 달력에 일정을 만들지 않아요"}</p>
    </div> : null}
  </section>;
}
