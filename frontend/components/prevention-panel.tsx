"use client";
// C. 갱신·휴회·자동결제 예방 — GET /api/passes/{id}/prevention-plan · POST …/recompute.
// 위험·임박 마감일·불리 조항·할부 항변을 보여 주고, 조건이 바뀌면 다시 계산해 알림을 만들어요.
// 스케줄러(tick)도 같은 recompute를 주기적으로 돌려요. 외부 발송·자동 결제 변경은 하지 않아요.
import { useCallback, useEffect, useState } from "react";
import { Fold } from "@/components/td/flow";
import { Chip, Kv } from "@/components/td/ui";
import { core4, errorMessage, type PreventionPlan } from "@/lib/api";
import {
  dDayLabel,
  defenseRequirementLabel,
  preventionChangedFieldsLabel,
  preventionRiskLabel,
  preventionRiskTone,
  wonKrw,
} from "@/lib/award";
import { easyDates, formatDate } from "@/lib/copy";

export function PreventionPanel({ passId }: { passId: string }) {
  const [plan, setPlan] = useState<PreventionPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [fail, setFail] = useState("");
  const [msg, setMsg] = useState("");

  const load = useCallback((signal?: AbortSignal) => core4.preventionPlan(passId, signal)
    .then((p) => { if (!signal?.aborted) setPlan(p); })
    .catch((e) => { if (!signal?.aborted) setFail(errorMessage(e)); }), [passId]);
  useEffect(() => { const ac = new AbortController(); void load(ac.signal); return () => ac.abort(); }, [load]);

  async function recompute() {
    setBusy(true); setFail(""); setMsg("");
    try {
      const out = await core4.recomputePrevention(passId, { notify: true });
      const notes = out.notifications?.length ?? 0;
      if (out.changed && (out.changed_fields?.length ?? 0) > 0) {
        setMsg(`바뀐 조건(${preventionChangedFieldsLabel(out.changed_fields ?? [])})이 있어 다시 계산했어요.${notes ? ` 새 알림 ${notes}개를 만들었어요.` : ""}`);
      } else if (out.changed) {
        setMsg(`예방 계획을 처음 계산했어요.${notes ? ` 새 알림 ${notes}개를 만들었어요.` : ""}`);
      } else {
        setMsg("바뀐 조건이 없어요. 다시 계산한 결과는 그대로예요.");
      }
      await core4.preventionPlan(passId).then(setPlan);
    } catch (e) { setFail(errorMessage(e)); } finally { setBusy(false); }
  }

  if (!plan) return null;
  const risks = plan.risks.filter((r) => r.severity === "high" || r.severity === "info");
  const quiet = plan.risks.filter((r) => r.severity !== "high" && r.severity !== "info");
  const computed = plan.deadlines.filter((d) => d.computed && d.date);
  const unconfirmed = plan.deadlines.filter((d) => !d.computed);
  const top = risks[0];
  const upcoming = plan.upcoming_deadlines.filter((d) => d.days_left >= 0);
  const sub = top
    ? `${preventionRiskLabel(top.kind)} · ${top.title}`
    : upcoming.length
      ? `${upcoming[0].label} ${dDayLabel(upcoming[0].days_left)}`
      : "지금은 급한 위험이 없어요";
  const def = plan.installment_defense;
  const ddayTone = (days: number) => (days < 0 ? "coral" : days <= 3 ? "amber" : days <= 7 ? "amber" : "forest");

  return <Fold title="갱신·자동결제 미리 막기" sub={sub}>
    {msg && <p className="guard mt-12" role="status">{msg}</p>}
    {fail && <div className="td-err mt-12" role="alert">{fail}</div>}

    <h3 className="lbl-s">지금 살펴볼 위험</h3>
    {risks.length === 0 && <p className="sub">{quiet[0]?.detail ?? "지금은 예측하지 않아요. 이용 기록이 쌓이면 다시 계산해요."}</p>}
    {risks.map((r, i) => <div className="ev" key={`${r.kind}-${i}`}>
      <div className="row between" style={{ gap: 8, flexWrap: "wrap" }}>
        <b>{r.title}</b><Chip tone={preventionRiskTone(r.severity)} sm>{preventionRiskLabel(r.kind)}</Chip>
      </div>
      {r.detail && <p className="sub mt-4">{r.detail}</p>}
      {r.basis && <p className="cap mt-4">근거 · {easyDates(r.basis)}</p>}
      {r.projected_unused_sessions != null && <p className="cap mt-4">못 쓸 수 있는 횟수 약 {r.projected_unused_sessions}회{r.projected_unused_value != null ? ` · 약 ${wonKrw(r.projected_unused_value)}` : ""}</p>}
    </div>)}

    <h3 className="lbl-s">가까운 마감일</h3>
    {upcoming.length === 0
      ? <p className="sub">14일 안에 다가오는 날짜는 없어요.</p>
      : upcoming.map((d, i) => <div className="ev" key={`${d.kind}-${d.date}-${i}`}>
        <div className="row between" style={{ gap: 8, flexWrap: "wrap" }}><b>{d.label}</b><Chip tone={ddayTone(d.days_left)} sm>{dDayLabel(d.days_left)}</Chip></div>
        <p className="cap mt-4">{formatDate(d.date)}</p>
      </div>)}
    {computed.length > 0 && <details className="rec-detail"><summary>전체 날짜 {computed.length}개</summary>
      <ul className="plain">{computed.map((d, i) => <li key={`${d.kind}-${d.date}-${i}`}>
        <b>{d.label}</b> · {formatDate(d.date!)} ({dDayLabel(d.days_left)}){d.basis || d.derivation ? <span className="cap"> — {easyDates(d.derivation ?? d.basis ?? "")}</span> : null}
      </li>)}</ul>
    </details>}
    {unconfirmed.length > 0 && <p className="cap mt-8">날짜를 모르는 항목 {unconfirmed.length}개는 아직 확인이 필요해요.</p>}

    <h3 className="lbl-s">내게 불리할 수 있는 조항</h3>
    {plan.unfavorable_clauses.length === 0
      ? <p className="sub">자주 문제가 되는 표현은 계약서에서 찾지 못했어요.</p>
      : plan.unfavorable_clauses.map((c) => <div className="ev" key={c.clause_id ?? c.title}>
        <b>{c.title || "조항"}</b>
        {(c.flags ?? []).map((f, i) => <p key={i} className="sub mt-4">{f.detail ?? f.kind}</p>)}
        {c.text_excerpt && <p className="cap mt-4">“{c.text_excerpt.slice(0, 160)}”</p>}
      </div>)}

    <h3 className="lbl-s">카드 할부로 냈다면</h3>
    <Kv k="할부 항변권" v={def.label} small={def.possible_amount != null ? `${wonKrw(def.possible_amount)}${def.amount_note ? ` · ${def.amount_note}` : ""}` : undefined} />
    {(def.requirements ?? []).length > 0 && <ul className="plain mt-8">{def.requirements.map((r) => <li key={r.id}>
      <b>{r.label}</b> · {defenseRequirementLabel(r.status)}{r.detail ? <span className="cap"> — {r.detail}</span> : null}
    </li>)}</ul>}

    <button type="button" className="btn sec mt-12" disabled={busy} onClick={recompute}>{busy ? "다시 계산하고 있어요…" : "지금 다시 계산"}</button>
    <p className="cap mt-8">{plan.state?.checked_on ? `마지막 확인 ${formatDate(plan.state.checked_on)}` : "아직 다시 계산한 기록이 없어요"} · 바뀐 게 있을 때만 알려 드려요.</p>
  </Fold>;
}
