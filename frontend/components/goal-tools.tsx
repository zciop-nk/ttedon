"use client";
// 04-12 캘린더 초안(ICS) · 05-08 포기 기준 · 05-10 목표 기록 내보내기. 서버 데이터만 표시하고 자동 발송·자동 종료는 없다.
import { useCallback, useEffect, useState } from "react";
import { Fold } from "@/components/td/flow";
import { Button, Sheet } from "@/components/ui";
import { ApiError, downloadFromApi, errorMessage, p0b, type GiveUpCriteria } from "@/lib/api";
import { AmountFieldUncontrolled, DateFieldUncontrolled } from "@/components/ui/fields";

export function GoalTools({ goalId, version, status, onChanged }: { goalId: string; version?: number; status: string; onChanged: () => void }) {
  const [criteria, setCriteria] = useState<GiveUpCriteria | null>(null);
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");
  const [busy, setBusy] = useState("");
  const [ask, setAsk] = useState(false);
  const load = useCallback((signal?: AbortSignal) => {
    p0b.giveUpCriteria(goalId, signal).then(setCriteria).catch(() => setCriteria(null));
  }, [goalId]);
  useEffect(() => { const ac = new AbortController(); load(ac.signal); return () => ac.abort(); }, [load]);
  const final = status === "completed" || status === "cancelled";
  const c = criteria?.criteria;
  const g = criteria?.give_up;
  async function job(key: string, work: () => Promise<string>) {
    setBusy(key); setMsg(""); setFail("");
    try { setMsg(await work()); load(); onChanged(); }
    catch (e) {
      const detail = e instanceof ApiError && typeof e.data.detail === "string" ? e.data.detail : "";
      setFail(detail || errorMessage(e));
    } finally { setBusy(""); }
  }
  return <>
    {msg && <p className="cap mt-8" role="status">{msg}</p>}
    {fail && <div className="td-err mt-8" role="alert">{fail}</div>}
    <Fold title="기록 내려받기" sub="PDF · 문서 · 캘린더 파일">
      <button type="button" className="btn sec sm mt-8" disabled={!!busy} onClick={() => job("pdf", async () => {
        await downloadFromApi(`/api/goals/${encodeURIComponent(goalId)}/export?format=pdf`, `떼돈-수행기록-${goalId}.pdf`);
        return "기록을 PDF로 내려받았어요. 개인정보는 가렸어요.";
      })}>{busy === "pdf" ? "만드는 중…" : "PDF로 받기"}</button>
      <button type="button" className="btn sec sm mt-8" disabled={!!busy} onClick={() => job("md", async () => {
        await downloadFromApi(`/api/goals/${encodeURIComponent(goalId)}/export?format=markdown`, `${goalId}-report.md`);
        return "기록을 글 파일로 내려받았어요. 개인정보는 가렸어요.";
      })}>{busy === "md" ? "만드는 중…" : "글 파일(마크다운)로 받기"}</button>
      <button type="button" className="btn sec sm mt-8" disabled={!!busy} onClick={() => job("ics", async () => {
        try {
          const d = await p0b.calendarDraft(goalId);
          await downloadFromApi(`/api/goals/${encodeURIComponent(goalId)}/calendar-draft?format=ics`, `ttedon-${goalId}.ics`);
          return `${d.date} 다음 확인일을 캘린더 파일(.ics)로 내려받았어요. 캘린더에 자동으로 넣지는 않았어요.`;
        } catch (e) {
          if (e instanceof ApiError && e.data.error === "no_next_check_date") return "다음 확인일이 정해지면 캘린더 파일을 만들 수 있어요.";
          throw e;
        }
      })}>{busy === "ics" ? "만드는 중…" : "다음 확인일을 캘린더 파일로 받기"}</button>
    <button type="button" className="btn text" onClick={() => window.print()}>이 화면 인쇄하기</button></Fold>

    {!final && criteria && <>
      <Fold title="언제 그만둘지 정해 두기" sub={c ? "정해 뒀어요" : "아직 안 정했어요"}>
        {c && <p className="cap mt-8">{[
          c.deadline ? `마감 ${c.deadline}` : "", c.max_follow_ups != null ? `다시 요청 최대 ${c.max_follow_ups}회` : "",
          c.stop_below_amount != null ? `남은 금액 ${c.stop_below_amount.toLocaleString("ko-KR")}원 이하` : "",
          c.no_response_days != null ? `답 없음 ${c.no_response_days}일` : "",
        ].filter(Boolean).join(" · ")}</p>}
        <form key={criteria.version} className="mt-8" onSubmit={async (e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          const num = (k: string) => { const v = String(f.get(k) ?? "").trim(); return v ? Number(v) : null; };
          const deadline = String(f.get("deadline") ?? "").trim() || null;
          const max_follow_ups = num("max_follow_ups"), stop_below_amount = num("stop_below_amount"), no_response_days = num("no_response_days");
          if (!f.has("confirmed")) { setFail("기준을 확인했다는 칸을 먼저 체크해 주세요."); return; }
          if (deadline === null && max_follow_ups === null && stop_below_amount === null && no_response_days === null) {
            setFail("기준을 하나 이상 적어 주세요."); return;
          }
          await job("criteria", async () => {
            await p0b.setGiveUpCriteria(goalId, { version: criteria.version, confirmed: true, deadline, max_follow_ups, stop_below_amount, no_response_days });
            return "저장했어요. 기준을 넘으면 먼저 여쭤보고, 답을 들은 뒤에만 끝내요.";
          });
        }}>
          <p className="cap">기준을 넘으면 멈추고 그만둘지 여쭤봐요. 답하기 전에는 끝내지 않아요.</p>
          <DateFieldUncontrolled id="gu-deadline" className="mt-8" label="마감일 (선택)" name="deadline" optional defaultValue={c?.deadline} />
          <div className="field mt-8"><label htmlFor="gu-follow">다시 요청하는 횟수 (선택)</label><input id="gu-follow" className="inp num" type="text" inputMode="numeric" pattern="[0-9]*" maxLength={2} name="max_follow_ups" defaultValue={c?.max_follow_ups ?? ""}/><p className="help">0~10회</p></div>
          <AmountFieldUncontrolled id="gu-amount" className="mt-8" label="남은 금액이 이보다 적으면 (선택)" name="stop_below_amount" defaultValue={c?.stop_below_amount} placeholder="예: 10,000" />
          <div className="field mt-8"><label htmlFor="gu-days">답이 없는 날 수 (선택)</label><input id="gu-days" className="inp num" type="text" inputMode="numeric" pattern="[0-9]*" maxLength={3} name="no_response_days" defaultValue={c?.no_response_days ?? ""}/><p className="help">1~120일</p></div>
          <label className="ck mt-12">
            <input type="checkbox" name="confirmed"/><span><b>이 기준이 맞아요</b></span>
          </label>
          <div className="btn-row mt-8">
            <button type="submit" className="btn sec sm" disabled={!!busy}>{busy === "criteria" ? "저장 중…" : "기준 저장하기"}</button>
            <button type="button" className="btn sec sm" disabled={!!busy} onClick={() => job("eval", async () => {
              const r = await p0b.evaluateGiveUp(goalId);
              if (!r.triggered) return "아직 기준을 넘지 않았어요.";
              return `정해 둔 기준을 넘었어요: ${r.reasons.map((x) => x.message ?? x.code).join(" / ")}`;
            })}>{busy === "eval" ? "확인 중…" : "지금 기준과 비교"}</button>
          </div>
        </form>
      </Fold>
      {g?.triggered && <div className="mt-12">
        <p className="sub" style={{ fontWeight: 700 }}>정해 둔 기준을 넘었어요. 여기서 그만둘까요?</p>
        <div className="btn-row mt-8">
          <button type="button" className="btn sec sm" disabled={!!busy} onClick={() => job("decline", async () => {
            await p0b.confirmGiveUp(goalId, false, version);
            return "알겠어요. 계속 챙길게요.";
          })}>계속 챙기기</button>
          <button type="button" className="btn sec sm" disabled={!!busy} onClick={() => setAsk(true)}>여기서 그만두기</button>
        </div>
      </div>}
    </>}
    <div className="sj"><Sheet open={ask} title="여기서 그만둘까요?" onClose={() => { if (!busy) setAsk(false); }}
      footer={<><Button variant="outline" disabled={!!busy} onClick={() => setAsk(false)}>돌아가기</Button><Button disabled={!!busy} onClick={() => job("accept", async () => {
        await p0b.confirmGiveUp(goalId, true, version); setAsk(false);
        return "정해 둔 기준에 따라 맡긴 일을 끝냈어요.";
      })}>{busy === "accept" ? "끝내는 중…" : "그만두기"}</Button></>}>
      <p>이제 확인하거나 요청서를 준비하지 않아요. 지금까지의 기록은 남아요.</p></Sheet></div>
  </>;
}
