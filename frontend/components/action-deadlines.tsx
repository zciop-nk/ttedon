"use client";
// P0-03 실행 가능한 마지막 날짜 — GET /api/award/passes/{id}/deadlines · deadline-impact.
// 날짜를 아는 것부터 보여 주고, 계약서에 없는 것은 한 줄로 모아 '확인 필요'로 둬요. 날짜를 추측하지 않아요.
import { useEffect, useState } from "react";
import { Fold } from "@/components/td/flow";
import { Chip, Kv } from "@/components/td/ui";
import { award, errorMessage, type DeadlineImpact, type Deadlines } from "@/lib/api";
import { dDayLabel, deadlineStatusLabel, deadlineStatusTone } from "@/lib/award";
import { easyDates, formatDate } from "@/lib/copy";
import { DateField } from "@/components/ui/fields";

const date = (d: string | null) => d ? formatDate(d) : "확인 필요";

export function ActionDeadlines({ passId, expiresOn }: { passId: string; expiresOn: string | null }) {
  const [d, setD] = useState<Deadlines | null>(null);
  const [newDate, setNewDate] = useState(expiresOn ?? "");
  const [impact, setImpact] = useState<DeadlineImpact | null>(null);
  const [busy, setBusy] = useState(false);
  const [fail, setFail] = useState("");
  useEffect(() => {
    const ac = new AbortController();
    award.deadlines(passId, undefined, ac.signal).then(setD).catch(() => {});
    return () => ac.abort();
  }, [passId]);
  if (!d) return null;
  const known = d.deadlines.filter((x) => x.date).sort((a, b) => a.date!.localeCompare(b.date!));
  const unknown = d.deadlines.filter((x) => !x.date);
  const next = known.find((x) => (x.days_left ?? -1) >= 0);

  async function preview() {
    if (!newDate) return;
    setBusy(true); setFail("");
    try { setImpact(await award.deadlineImpact(passId, newDate)); }
    catch (e) { setFail(errorMessage(e)); }
    finally { setBusy(false); }
  }

  const changed = impact?.deadlines.filter((x) => x.changed) ?? [];
  const alarms = impact?.notifications.payment_reminder_schedule_after ?? [];
  return <Fold title="놓치면 안 되는 날짜" sub={next ? `${next.label} ${formatDate(next.date!)} · ${dDayLabel(next.days_left)}` : known.length ? "정해 둔 날짜가 지났어요" : "계약서에 적힌 날짜가 없어요"}>
    {known.map((x) => <div className="ev" key={x.kind}>
      <div className="row between" style={{ gap: 8, flexWrap: "wrap" }}><b>{x.label}</b><Chip tone={deadlineStatusTone(x.status)}>{deadlineStatusLabel(x.status)} · {dDayLabel(x.days_left)}</Chip></div>
      <p className="p mt-4">{formatDate(x.date!)}</p>
      <p className="sub mt-4">{x.action}</p>
      <p className="cap mt-4">근거 · {easyDates(x.basis.derivation ?? x.basis.quote ?? "저장된 기록").replace(/\(상태: \w+\)/, "")}</p></div>)}
    {unknown.length > 0 && <><h3 className="lbl-s">계약서에 날짜가 없어요</h3>
      <p className="sub">아직 몰라요. 가게에 물어보고 이용권 정보에 적어 주세요.</p>
      <ul className="plain mt-8">{unknown.map((x) => <li key={x.kind}>{x.label}</li>)}</ul></>}
    <h3 className="lbl-s">만료일이 바뀌면 어떻게 되나요?</h3>
    <DateField id="new-exp" label="바뀐 만료일" value={newDate} onChange={(d) => { setNewDate(d); setImpact(null); }} />
    <button type="button" className="btn sec mt-12" disabled={busy || !newDate} onClick={preview}>{busy ? "계산하고 있어요…" : "미리 보기"}</button>
    {fail && <div className="td-err mt-8" role="alert">{fail}</div>}
    {impact && <div className="mt-12" role="status">
      {changed.length ? changed.map((x) => <Kv key={x.kind} k={x.label} v={date(x.after_date)} small={`지금은 ${date(x.before_date)}`} />) : <p className="sub">바뀌는 날짜가 없어요.</p>}
      {alarms.length > 0 && <Kv k="만료 알림" v={alarms.map((s) => formatDate(s.on)).join(", ")} />}
      {impact.goals.filter((g) => g.affected).length > 0 && <p className="sub mt-8">맡긴 일 {impact.goals.filter((g) => g.affected).length}건도 다시 확인해야 해요.</p>}
      {impact.drafts.filter((x) => x.needs_reapproval).length > 0 && <p className="sub mt-8">기다리는 요청서 {impact.drafts.filter((x) => x.needs_reapproval).length}건은 다시 검토해야 해요.</p>}
      <p className="cap mt-8">아직 저장하지 않았어요. 이용권 정보 고치기에서 바꿀 수 있어요.</p></div>}
  </Fold>;
}
