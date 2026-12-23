"use client";
/**
 * /r/loan/[token] — 상대방이 여는 돈 약속 확인 (F05-04·F05-06). 로그인도 세션도 없어요.
 * 답은 한 번만 보낼 수 있고, 날짜 변경은 요청일 뿐 보낸 사람이 받아들여야 약속이 바뀌어요.
 */
import { useEffect, useRef, useState } from "react";
import { DateField } from "@/components/ui/fields";
import { V2Shell } from "@/components/v2";
import { ApiError } from "@/lib/api";
import { loanShare, shareError, type PublicShare, type ShareAction } from "@/lib/loan-share";
import { formatDateKo } from "@/lib/v2-format";

const won = (n: number | null) => n == null ? "확인 필요" : `${n.toLocaleString("ko-KR")}원`;
const newKey = () => Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join("");

export function LoanConfirmClient({ token }: { token: string }) {
  const [share, setShare] = useState<PublicShare | null>(null);
  const [error, setError] = useState<ReturnType<typeof shareError> | null>(null);
  const [sendError, setSendError] = useState<ReturnType<typeof shareError> | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [mode, setMode] = useState<"choose" | "change">("choose");
  const [date, setDate] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  // 같은 답을 다시 보내도 한 번만 저장되게, 답 내용마다 열쇠 하나를 써요.
  const sent = useRef<{ body: string; key: string } | null>(null);
  const lock = useRef(false);

  useEffect(() => {
    const abort = new AbortController();
    loanShare.view(token, abort.signal).then((s) => { if (!abort.signal.aborted) { setShare(s); setError(null); } })
      .catch((e) => { if (!abort.signal.aborted) setError(shareError(e)); });
    return () => abort.abort();
  }, [token, attempt]);

  async function send(action: ShareAction) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setSendError(null);
    const body = { action, ...(action === "request_change" && message.trim() ? { message: message.trim() } : {}), ...(action === "request_change" && date ? { proposed_due_on: date } : {}) };
    const text = JSON.stringify(body);
    if (sent.current?.body !== text) sent.current = { body: text, key: newKey() };
    try { setShare((await loanShare.respond(token, { ...body, idempotency_key: sent.current.key })).share); }
    catch (e) {
      setSendError(shareError(e));
      // 앞서 보낸 답이 이미 저장된 경우엔 저장된 답을 다시 읽어 보여 줘요.
      if (e instanceof ApiError && e.data.error === "already_responded") setAttempt((n) => n + 1);
    } finally { lock.current = false; setBusy(false); }
  }

  if (error || !share) return <V2Shell where="돈 약속 확인">
    <div className="v2-state" role={error ? "alert" : "status"}>
      <h2>{error ? error.title : "약속을 불러오고 있어요"}</h2>
      <p>{error ? error.detail : "잠시만 기다려 주세요."}</p>
      {error?.retry && <button type="button" className="v2-btn v2-btn--sm" onClick={() => { setError(null); setAttempt((n) => n + 1); }}>다시 불러오기</button>}
    </div>
  </V2Shell>;

  const { loan, response } = share;
  const borrowed = loan.role === "lender"; // 보낸 사람이 빌려준 쪽이면, 보는 사람은 빌린 쪽이에요.
  const today = new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" });
  const validDate = !date || (date >= today && date !== loan.due_on);
  const canSend = validDate && (!!date || !!message.trim());
  const row = (k: string, val: string) => <div className="v2-mrow" key={k}><div className="v2-mrow__main"><div className="v2-mrow__label">{k}</div></div><div className="v2-mrow__amount v2-num">{val}</div></div>;

  return <V2Shell where="돈 약속 확인">
    <header className="v2-pagehead">
      <h1 className="v2-h1">{response ? "답을 전했어요" : `${borrowed ? "빌린" : "빌려준"} 돈, 이 내용이 맞나요?`}</h1>
      <p className="v2-lead">{response ? "보낸 분이 떼돈에서 이 답을 볼 수 있어요." : "돈 약속을 함께 확인하자고 상대가 보낸 링크예요. 로그인하지 않아도 답할 수 있어요."}</p>
    </header>
    <section className="v2-ledger v2-ledger--plain v2-mt16" aria-label="약속 내용"><div className="v2-ledger__body">
      {row(borrowed ? "빌린 돈" : "빌려준 돈", won(loan.principal))}
      {row(`아직 ${borrowed ? "갚을" : "받을"} ${loan.interest_kind === "agreed" ? "원금" : "돈"}`, won(loan.balance))}
      {loan.interest_kind === "agreed" && row("이자 모두", loan.interest_total == null ? "아직 안 정함" : won(loan.interest_total))}
      {loan.interest_kind === "agreed" && loan.interest_remaining != null && row("남은 이자", won(loan.interest_remaining))}
      {row("갚기로 한 날", loan.due_on ? formatDateKo(loan.due_on) : "확인 필요")}</div>
    </section>

    {response ? <section className="v2-sec" aria-live="polite" aria-label="내가 보낸 답">
      <h2 className="v2-h3">{response.action === "confirm" ? "내용이 맞다고 답했어요" : "바꾸고 싶다고 답했어요"}</h2>
      {response.proposed_due_on && <p className="v2-p v2-mt8">바꾸고 싶은 날: <b>{formatDateKo(response.proposed_due_on)}</b></p>}
      {response.message && <p className="v2-p v2-mt8" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{response.message}</p>}
      <p className="v2-cap v2-mt12">{response.action === "confirm" ? "돈이 오가거나 약속이 바뀌지는 않아요." : "보낸 분이 받아들여야 약속이 바뀌어요. 그 전까지는 지금 약속 그대로예요."} 답을 바꾸려면 새 링크를 부탁해 주세요.</p>
    </section> : <section className="v2-sec" aria-label="답하기">
      {sendError && <div className="v2-notice" role="alert"><b>{sendError.title}</b><span>{sendError.detail}</span></div>}
      {mode === "choose" ? <>
        <button type="button" className="v2-btn v2-btn--block v2-mt12" disabled={busy} onClick={() => send("confirm")}>{busy ? "보내는 중…" : "네, 맞아요"}</button>
        <button type="button" className="v2-btn v2-btn--outline v2-btn--block v2-mt12" disabled={busy} onClick={() => { setSendError(null); setMode("change"); }}>다르거나 날짜를 바꾸고 싶어요</button>
      </> : <div className="td">
        <DateField label="바꾸고 싶은 날 (선택)" value={date} min={today} disabled={busy} optional onChange={setDate} error={date && date === loan.due_on ? "지금 약속과 같은 날이에요." : undefined} />
        <div className="field mt-16"><label htmlFor="loan-say">하고 싶은 말 (선택)</label>
          <textarea id="loan-say" className="inp" rows={3} maxLength={500} value={message} disabled={busy} placeholder="예: 월급날 이후로 미루고 싶어요" onChange={(e) => setMessage(e.target.value)} />
          <p className="help">둘 중 하나는 적어 주세요. 전화번호나 계좌번호는 적지 말아 주세요.</p></div>
        <button type="button" className="v2-btn v2-btn--block v2-mt12" disabled={busy || !canSend} onClick={() => send("request_change")}>{busy ? "보내는 중…" : "바꾸자고 답하기"}</button>
        <button type="button" className="v2-btn v2-btn--outline v2-btn--block v2-mt12" disabled={busy} onClick={() => { setSendError(null); setMode("choose"); }}>돌아가기</button>
      </div>}
      <p className="v2-cap v2-mt12">답은 한 번만 보낼 수 있어요. {formatDateKo(share.expires_at)}까지 열려요.</p>
    </section>}
    <p className="v2-micro v2-mt16">떼돈은 송금이나 자동이체를 하지 않아요. 이 화면은 두 사람이 약속을 확인하는 용도예요.</p>
  </V2Shell>;
}
