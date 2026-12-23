"use client";
// F05-04·F05-06 상대에게 확인받기. 링크를 만들어 직접 보내고, 상대의 답을 여기서 봐요.
// 날짜 변경 요청은 내가 '이 날짜로 바꾸기'를 눌러야만 약속에 반영돼요. 앱이 상대에게 대신 보내지 않아요.
import { useState } from "react";
import { Fold } from "@/components/td/flow";
import { Chip } from "@/components/td/ui";
import { errorMessage, type LoanView } from "@/lib/api";
import { linkState, loanShare, proposalState, sharePath, type OwnerShare } from "@/lib/loan-share";
import { copyText } from "@/lib/submit";
import { formatDateKo } from "@/lib/v2-format";

const PERIOD = [[24, "1일"], [72, "3일"], [168, "7일"]] as const;

export function LoanShare({ v, shares, failed, onChange }: { v: LoanView; shares: OwnerShare[] | null; failed: boolean; onChange: () => void }) {
  const L = v.loan;
  const [hours, setHours] = useState<number>(72);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const [asking, setAsking] = useState<string | null>(null);
  async function go(fn: () => Promise<unknown>, ok: string) {
    if (busy) return;
    setBusy(true); setErr(""); setNote("");
    try { await fn(); setNote(ok); setAsking(null); } catch (e) { setErr(errorMessage(e)); }
    finally { setBusy(false); onChange(); }
  }
  const copy = async (token: string) => {
    setErr("");
    const done = await copyText(`${window.location.origin}${sharePath(token)}`);
    setNote(done ? "주소를 복사했어요. 상대에게 직접 보내 주세요." : "복사하지 못했어요. 주소를 길게 눌러 복사해 주세요.");
  };
  const items = shares ?? [], open = items.filter((s) => linkState(s) === "open"), answered = items.filter((s) => linkState(s) === "answered");
  const waiting = answered.filter((s) => proposalState(s.response, L) === "ready");
  const past = items.length - open.length - answered.length;
  return <Fold title="상대에게 확인받기" id="share" open={waiting.length > 0 || open.length > 0 || failed || !!note || !!err}
    sub={waiting.length ? "날짜를 바꾸자는 답이 왔어요" : answered.length ? "답이 왔어요" : open.length ? "답을 기다리고 있어요" : "링크를 보내면 상대가 직접 답해요"}>
    {failed && <div className="td-err" role="alert">보낸 링크를 불러오지 못했어요. <button type="button" className="link" onClick={onChange}>다시 불러오기</button></div>}
    {answered.map((s) => {
      const r = s.response!, state = proposalState(r, L);
      return <div className="card mt-8" style={{ padding: 16 }} key={s.token}>
        <Chip tone={r.action === "confirm" ? "forest" : "amber"} sm>{r.action === "confirm" ? "맞다고 했어요" : "바꾸고 싶대요"}</Chip>
        <p className="cap mt-4">{formatDateKo(r.responded_at)}에 답함</p>
        {r.proposed_due_on && <p className="mt-8"><b>{formatDateKo(r.proposed_due_on)}</b>로 바꾸자고 했어요.</p>}
        {r.message && <p className="sub mt-8" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{r.message}</p>}
        {state === "ready" && L.status === "active" && <><p className="help mt-8">누르기 전에는 약속이 바뀌지 않아요. 지금은 {L.due_on ? formatDateKo(L.due_on) : "날짜 미정"}이에요.</p>
          <button type="button" className="btn pri sm mt-8" disabled={busy} onClick={() => go(() => loanShare.acceptDate(L.loan_id, r.proposed_due_on!, L.terms_version), `갚기로 한 날을 ${formatDateKo(r.proposed_due_on!)}로 바꿨어요.`)}>이 날짜로 바꾸기</button></>}
        {state === "applied" && <p className="cap mt-8">지금 약속에 반영된 날짜예요.</p>}
        {state === "outdated" && <p className="cap mt-8">이 답을 받은 뒤에 약속이 바뀌어서 바로 반영할 수 없어요.</p>}
      </div>;
    })}
    {open.map((s) => <div className="card mt-8" style={{ padding: 16 }} key={s.token}>
      <Chip tone="line" sm>답 기다리는 중</Chip>
      <p className="cap mt-8" style={{ overflowWrap: "anywhere", userSelect: "all" }}>{typeof window === "undefined" ? "" : window.location.origin}{sharePath(s.token)}</p>
      <p className="cap mt-4">{formatDateKo(s.expires_at)}까지 · {s.views}번 열림</p>
      {asking === s.token ? <><p className="mt-8">닫으면 상대가 더 볼 수 없어요. 닫을까요?</p><div className="btn-row mt-8">
        <button type="button" className="btn sec sm" disabled={busy} onClick={() => setAsking(null)}>그대로 두기</button>
        <button type="button" className="btn pri sm" disabled={busy} onClick={() => go(() => loanShare.close(s.token), "링크를 닫았어요.")}>링크 닫기</button></div></>
        : <div className="btn-row mt-8"><button type="button" className="btn pri sm" onClick={() => copy(s.token)}>주소 복사</button>
          <button type="button" className="btn sec sm" disabled={busy} onClick={() => setAsking(s.token)}>링크 닫기</button></div>}
    </div>)}
    <h3 className="lbl-s">{items.length ? "새 링크 만들기" : "링크를 며칠 동안 열어 둘까요?"}</h3>
    <div className="seg" role="group" aria-label="링크를 열어 둘 기간">{PERIOD.map(([h, t]) => <button key={h} type="button" aria-pressed={hours === h} disabled={busy} onClick={() => setHours(h)}>{t}</button>)}</div>
    <button type="button" className="btn sec sm mt-12" disabled={busy} onClick={() => go(() => loanShare.create(L.loan_id, hours), "링크를 만들었어요. 주소를 복사해 상대에게 보내 주세요.")}>{busy ? "처리 중…" : "확인 링크 만들기"}</button>
    <p className="help mt-8">상대는 로그인 없이 금액과 갚을 날을 보고 답해요. 주소를 아는 사람은 누구나 열 수 있으니 상대에게만 보내 주세요. 기록이나 날짜가 바뀌면 새 링크를 만들어야 해요.</p>
    {past > 0 && <p className="cap mt-8">닫았거나 기간이 끝난 링크 {past}개</p>}
    {note && <p className="guard mt-12" role="status">{note}</p>}
    {err && <div className="td-err mt-12" role="alert">{err}</div>}
  </Fold>;
}
