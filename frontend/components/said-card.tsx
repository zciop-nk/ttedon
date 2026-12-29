"use client";
// 말로 전한 기록을 확인하고 눌러서 저장하는 칸. 대화(음성·글)의 확인 카드 안에서 쓴다.
// 듣기만으로는 아무것도 바뀌지 않는다. 숫자를 보고 누른 뒤에만 기존 저장 API를 부른다.
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, errorMessage, wave } from "@/lib/api";
import { handTalk, readTalk } from "@/lib/talk";
import { passesFor, timesIn } from "@/lib/said";
import type { Pass } from "@/lib/types";

const today = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" });

export function SaidCard({ action, said, onSaved }: { action: string; said: string; onSaved: () => void }) {
  if (action === "record_usage") return <SaidUsage said={said} onSaved={onSaved} />;
  if (action === "create_loan" || action === "create_pass") return <SaidForm said={said} />;
  return null;
}

function SaidForm({ said }: { said: string }) {
  const router = useRouter();
  const heard = readTalk(said, today());
  if (heard.kind === "unknown" || !heard.found.length) return null;
  return <div className="mt-8"><p className="cap">들은 값: {heard.found.join(", ")}. 말하지 않은 칸은 비워 둘게요.</p>
    <button type="button" className="btn sm pri mt-8" onClick={() => { if (handTalk(heard)) router.push(heard.kind === "loan" ? "/loans/new" : "/register/pass"); }}>칸에 옮겨서 확인하기</button></div>;
}

function SaidUsage({ said, onSaved }: { said: string; onSaved: () => void }) {
  const [passes, setPasses] = useState<Pass[] | null>(null);
  const [picked, setPicked] = useState("");
  const [times, setTimes] = useState(() => timesIn(said));
  const [state, setState] = useState<"idle" | "saving" | "done">("idle");
  const [note, setNote] = useState("");
  useEffect(() => {
    const abort = new AbortController();
    api.passes(abort.signal).then((all) => { const hit = passesFor(said, all); setPasses(hit); if (hit.length === 1) setPicked(hit[0].pass_id); })
      .catch((e) => { if (!abort.signal.aborted) setNote(errorMessage(e)); });
    return () => abort.abort();
  }, [said]);
  if (!passes) return note ? <p className="cap mt-8" role="alert">{note}</p> : null;
  if (!passes.length) return <p className="cap mt-8">횟수를 기록할 수 있는 이용권이 없어요.</p>;
  const pass = passes.find((p) => p.pass_id === picked);
  const used = pass?.usage.used_sessions ?? 0, total = pass?.contract.total_sessions ?? 0, after = used + times;
  async function save() {
    if (!pass || state !== "idle") return;
    setState("saving"); setNote("");
    try { await wave.recordUsage(pass.pass_id, after, today()); setState("done"); setNote(`기록했어요. 이제 ${total - after}회 남았어요.`); onSaved(); }
    catch (e) { setState("idle"); setNote(errorMessage(e)); }
  }
  return <div className="mt-8">
    {state !== "done" && <>
      {passes.length > 1 && <div role="radiogroup" aria-label="어느 이용권인가요?"><p className="cap">어느 이용권인가요?</p>
        {passes.map((p) => <label key={p.pass_id} className="ck" style={{ minHeight: 44 }}><input type="radio" name={`said-${said}`} checked={picked === p.pass_id} onChange={() => setPicked(p.pass_id)} />
          <span>{p.business.name} {p.contract.product_name} · {(p.contract.total_sessions ?? 0) - (p.usage.used_sessions ?? 0)}회 남음</span></label>)}</div>}
      {pass && <>
        <p className="sub"><b>{pass.business.name}</b> 오늘 {times}회 사용 · 남은 횟수 {total - used}회 → <b>{total - after}회</b></p>
        <div className="row mt-8" style={{ gap: 8, alignItems: "center" }}>
          <button type="button" className="btn xs sec" style={{ minHeight: 44, minWidth: 44 }} aria-label="한 번 줄이기" disabled={times <= 1} onClick={() => setTimes(times - 1)}>−</button>
          <button type="button" className="btn xs sec" style={{ minHeight: 44, minWidth: 44 }} aria-label="한 번 늘리기" disabled={after >= total} onClick={() => setTimes(times + 1)}>+</button>
          <button type="button" className="btn sm pri" style={{ flex: 1 }} disabled={state === "saving" || after > total} onClick={save}>{state === "saving" ? "저장 중…" : `${times}회 기록하기`}</button>
        </div></>}
    </>}
    {note && <p className="cap mt-8" role="status">{note}</p>}
  </div>;
}
