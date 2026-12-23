"use client";
// 소진 예측 (02-02 · 추가 기획 11). 실제 기록으로 계산한 속도는 서버(GET /api/passes/{id}/usage-pace) 문장 그대로 보여 주고,
// 슬라이더는 '가정'이라 저장하지 않아요. 예약 데이터가 없어서 실제 예약 가능한 횟수는 말하지 않아요.
import { useEffect, useState } from "react";
import { Fold } from "@/components/td/flow";
import { UsageProgress } from "@/components/td/progress";
import { Chip } from "@/components/td/ui";
import { p0b } from "@/lib/api";
import type { Pass } from "@/lib/types";
import { forecast, neededPerWeek, weeksLeft } from "@/lib/usage-forecast";

type Pace = { pass_id: string; status: string; message: string; reason?: string; basis?: string };

export function UsagePace({ p, today }: { p: Pass; today: string }) {
  const [pace, setPace] = useState<Pace | null>(null);
  const [per, setPer] = useState(2);
  useEffect(() => {
    const ac = new AbortController();
    p0b.usagePace(p.pass_id, ac.signal).then(setPace).catch(() => setPace(null));
    return () => ac.abort();
  }, [p.pass_id, p.usage.used_sessions]);
  const total = p.contract.total_sessions, used = p.usage.used_sessions;
  const weeks = weeksLeft(p.contract.expires_on, today);
  if (total == null || used == null || used >= total) return null;
  const left = total - used;
  if (weeks == null) return <Fold title="만료 전에 다 쓸 수 있을까요?" sub="만료일을 알면 계산해 드려요">
    <p className="sub">{pace?.message ?? "만료일이 없어 예측하지 않아요."} 계약서에 이용 기간이 적혀 있다면 이용권 정보에 넣어 주세요.</p></Fold>;
  const f = forecast(left, weeks, per), need = neededPerWeek(left, weeks);
  return <Fold title="만료 전에 다 쓸 수 있을까요?" sub="예측 · 실제 기록 아님" open={!f.enough && weeks <= 12}>
    <Chip tone="forest">예측 · 실제 기록 아님</Chip>
    <h3 className="h-lg mt-8" aria-live="polite">{f.enough ? <>이대로라면 다 쓸 수 있어요.</> : <>이대로라면 <span className="hl-coral">{f.left}회</span> 남을 수 있어요.</>}</h3>
    <UsageProgress used={used} total={total} guess={f.expected} left={<>사용 <b>{used}</b> · 예상 <b>{f.expected}</b></>} right={`전체 ${total}`} />
    <div className="field mt-16"><label htmlFor="per">일주일에 몇 번 갈 수 있을까요? <span className="dim">(가정)</span></label>
      <input id="per" type="range" min={1} max={7} step={1} value={per} aria-valuetext={`주 ${per}회`} onChange={(e) => setPer(Number(e.target.value))} />
      <div className="mp"><div className="ends" style={{ marginTop: 0 }}><span>주 1회</span><b>주 {per}회</b><span>주 7회</span></div></div></div>
    <p className="sub mt-12">{need ? `주 ${need}회 가면 만료 전에 다 쓸 수 있어요.` : "매일 가도 만료 전에 다 쓰기 어려워요. 연장이나 이월이 되는지 물어보세요."} 실제로 예약할 수 있는지는 센터에 확인해 주세요.</p>
    {pace && <p className="cap mt-8">지금까지의 기록으로는: {pace.message}{pace.basis ? ` (${pace.basis})` : ""}</p>}
  </Fold>;
}
