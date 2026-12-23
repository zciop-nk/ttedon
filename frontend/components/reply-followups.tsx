"use client";
// P0-05 상대 답변 뒤 이어 가기 — /api/award/gmail/links · replies · prepare-request.
// 답장을 붙여 넣으면 서버가 금액·날짜·조건을 읽어 내 요청과 비교해요. 환불 기록이나 발송은 자동으로 바꾸지 않아요.
// 사용자가 대화 번호를 몰라도 쓸 수 있게, 직접 붙여 넣은 답장은 이 일 전용 묶음에 담아요. 실제 Gmail 대화 연결은 접어 두었어요.
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Fold } from "@/components/td/flow";
import { Chip, Kv } from "@/components/td/ui";
import { award, core4, errorMessage, type CanonicalReply, type GmailLink, type GmailReply } from "@/lib/api";
import { replyConfirmMessage, replyStatusLabel, replyStatusTone, replyTrustLabel, replyTrustTone, wonKrw } from "@/lib/award";
import { formatDate } from "@/lib/copy";
import { replyId } from "@/lib/submit";

export function ReplyFollowups({ goalId, caseId }: { goalId: string; caseId: string }) {
  const own = `pasted:${caseId}`;
  const [links, setLinks] = useState<GmailLink[]>([]);
  const [threadId, setThreadId] = useState("");
  const [body, setBody] = useState("");
  const [reply, setReply] = useState<GmailReply | null>(null);
  const [confirmed, setConfirmed] = useState<CanonicalReply | null>(null);
  const [selfConfirmed, setSelfConfirmed] = useState(false);
  const [prepared, setPrepared] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [fail, setFail] = useState("");
  const [msg, setMsg] = useState("");
  const load = useCallback((signal?: AbortSignal) => award.gmailLinks(signal)
    .then((out) => { if (!signal?.aborted) setLinks(out.links.filter((l) => l.goal_id === goalId || l.case_id === caseId)); }).catch(() => { /* 목록이 없어도 화면은 유지 */ }), [goalId, caseId]);
  useEffect(() => { const ac = new AbortController(); void load(ac.signal); return () => ac.abort(); }, [load]);

  async function run(key: string, job: () => Promise<void>) {
    setBusy(key); setFail(""); setMsg("");
    try { await job(); await load(); } catch (e) { setFail(errorMessage(e)); } finally { setBusy(null); }
  }
  const submit = () => run("reply", async () => {
    if (!links.some((l) => l.thread_id === own)) await award.linkGmail({ thread_id: own, goal_id: goalId, case_id: caseId });
    // "내가 직접 받은 답장"을 체크한 경우에만 source_trust=user_confirmed로 보내요.
    // 체크하지 않으면 서버가 출처 미확인(flagged)으로 기록하고 계획을 바꾸지 않아요.
    const messageId = `${own}:${replyId(body)}${selfConfirmed ? ":self" : ""}`;
    const out = await award.recordReply({ message_id: messageId, thread_id: own, body: body.trim(), ...(selfConfirmed ? { source_trust: "user_confirmed" as const } : {}) });
    setReply(out); setPrepared(!!out.prepared_draft_id); setConfirmed(null);
    if (out.duplicate) setMsg("전에 넣은 답장이라 다시 세지 않았어요.");
    else if (out.trusted === false || out.status === "flagged") setMsg("출처가 확인되지 않았어요. 내가 직접 받은 답장이면 아래 확인을 체크하고 다시 비교해 주세요.");
    else setBody("");
  });
  const confirmNow = () => run("confirm", async () => {
    if (!reply) return;
    const out = await core4.confirmReply(reply.message_id, { confirm: true });
    setConfirmed(out);
    setMsg(replyConfirmMessage(out.applied_detail));
  });
  const past = links.filter((l) => l.last_reply), gmail = links.filter((l) => l.thread_id !== own);
  const c = reply?.comparison;
  const status = confirmed?.status ?? reply?.status;
  const trusted = confirmed ? confirmed.trusted : reply?.trusted;
  const flagged = !!reply && (trusted === false || status === "flagged");
  const needsConfirm = !!reply && !flagged && !confirmed && !reply.applied_to_refund_check && status !== "confirmed";
  const warnings = [...new Set([...(reply?.warnings ?? []), ...(confirmed?.warnings ?? [])])];
  return <Fold title="답장이 왔나요?" sub={past.length ? `최근 답장 · ${replyStatusLabel(past[past.length - 1].reply_status ?? past[past.length - 1].last_status)}` : "붙여 넣으면 내 요청과 비교해요"} open={!!reply || !!fail}>
    <div className="field"><label htmlFor="rep-b">받은 답장 붙여 넣기</label>
      <textarea id="rep-b" className="inp" rows={3} maxLength={5000} value={body} disabled={!!busy} placeholder="예: 30만 원만 입금해 드리겠습니다." onChange={(e) => setBody(e.target.value)} /></div>
    <label className="ck" htmlFor="rep-own"><input id="rep-own" type="checkbox" checked={selfConfirmed} disabled={!!busy} onChange={(e) => setSelfConfirmed(e.target.checked)} /><span><b>내가 직접 받은 답장이에요</b><small>직접 받은 답장이면 체크해 주세요. 체크해야 계획에 넣을 수 있어요.</small></span></label>
    <button type="button" className="btn sec mt-12" disabled={!!busy || !body.trim()} onClick={submit}>{busy === "reply" ? "비교하고 있어요…" : "내 요청과 비교하기"}</button>
    {msg && <p className="sub mt-8" role="status">{msg}</p>}
    {fail && <div className="td-err mt-8" role="alert">{fail}</div>}
    {reply && c && <div className="mt-16" role="status">
      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        <Chip tone={replyStatusTone(reply.classification)}>{replyStatusLabel(reply.classification)}</Chip>
        <Chip tone={replyTrustTone(status, trusted)} sm>{replyTrustLabel(status, trusted)}</Chip>
        {confirmed?.applied && <Chip tone="forest" sm>계획에 넣었어요</Chip>}
      </div>
      {flagged && <div className="guard amber mt-12" role="alert">
        <div>
          <b>출처가 확인되지 않은 답장이에요.</b> 누가 보낸 답장인지 확인되지 않아 계획에 넣지 않았어요.
          {warnings.length > 0 && <ul className="plain mt-8">{warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
          <p className="cap mt-8">내가 업체에게 직접 받은 답장이면 “내가 직접 받은 답장이에요”를 켜고 다시 비교해 주세요.</p>
        </div>
      </div>}
      {warnings.length > 0 && !flagged && <ul className="plain mt-8">{warnings.map((w) => <li key={w} className="cap">{w}</li>)}</ul>}
      <Kv k="상대가 말한 금액" v={reply.extracted.amounts.length ? reply.extracted.amounts.map((a) => wonKrw(a.value)).join(", ") : "없음"} />
      <Kv k="내가 받을 금액" v={wonKrw(c.baseline_amount)} small={c.amount_difference == null ? undefined : c.amount_difference === 0 ? "금액이 같아요" : `${wonKrw(Math.abs(c.amount_difference))} ${c.amount_difference < 0 ? "적어요" : "많아요"}`} />
      {reply.extracted.dates.length > 0 && <Kv k="상대가 말한 날짜" v={reply.extracted.dates.map((x) => formatDate(x.date)).join(", ")} />}
      {reply.extracted.conditions.length > 0 && <Kv k="붙은 조건" v={reply.extracted.conditions.map((x) => x.text).join(", ")} />}
      <p className="p mt-8">{reply.suggested_action.replace("환불 확인 응답에", "환불 진행에").replace("환불 확인 응답으로", "환불 진행에")}</p>
      {needsConfirm && <button type="button" className="btn pri mt-12" disabled={!!busy} onClick={confirmNow}>{busy === "confirm" ? "넣고 있어요…" : "이 답장대로 계획 바꾸기"}</button>}
      {needsConfirm && <p className="cap mt-8">누르기 전에는 계획이 바뀌지 않아요.</p>}
      <Link className="link" href={`/cases/${encodeURIComponent(caseId)}/refund`}>환불 진행에 기록하기</Link>
      {prepared ? <p className="guard mt-12"><span>다음 요청서를 준비했어요. 승인하기 전에는 저장되거나 보내지지 않아요. <Link className="link" href={`/cases/${encodeURIComponent(caseId)}?view=drafts`}>요청서 보기</Link></span></p>
        : <button type="button" className="btn sec mt-12" disabled={!!busy} onClick={() => run("prep", async () => { await award.prepareReplyRequest(reply.reply_id); setPrepared(true); })}>{busy === "prep" ? "준비하고 있어요…" : "다음 요청서 준비하기"}</button>}
    </div>}
    {past.length > 0 && !reply && <ul className="plain mt-12">{past.map((l) => <li key={l.link_id}>{l.last_reply!.summary}</li>)}</ul>}
    <details className="rec-detail"><summary>Gmail 대화로 연결하기</summary>
      <p className="sub">Gmail 대화 번호를 아는 경우에만 써요. {gmail.length ? `연결한 대화 ${gmail.length}개` : "아직 연결한 대화가 없어요."}</p>
      <div className="field mt-8"><label htmlFor="rep-t">대화 번호</label><input id="rep-t" className="inp" maxLength={240} value={threadId} onChange={(e) => setThreadId(e.target.value)} /></div>
      <button type="button" className="btn sec sm mt-8" disabled={!!busy || !threadId.trim()} onClick={() => run("link", async () => { await award.linkGmail({ thread_id: threadId.trim(), goal_id: goalId, case_id: caseId }); setThreadId(""); setMsg("대화를 연결했어요."); })}>{busy === "link" ? "연결하고 있어요…" : "연결하기"}</button></details>
  </Fold>;
}
