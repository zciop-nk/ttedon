"use client";
// B. 복수 증빙 자동 연결 — POST /api/evidence-items · GET /api/passes/{id}/evidence · confirm·relink·unlink.
// 증빙의 핵심 정보가 맞으면 자동 연결, 애매하거나 값이 다르면 사용자 확인을 기다려요.
// 자동 승인·자동 변경·외부 발송은 하지 않고, 증빙이 바뀌면 다시 확인할 것만 표시해요.
import { useCallback, useEffect, useState } from "react";
import { EvidenceBundleButton } from "@/components/evidence-bundle-button";
import { EvidenceCard, Fold } from "@/components/td/flow";
import { Chip } from "@/components/td/ui";
import { core4, errorMessage, type EvidenceItem, type PassEvidence } from "@/lib/api";
import {
  confidencePct,
  evidenceFieldLabel,
  evidenceKindLabel,
  evidenceStatusLabel,
  evidenceStatusTone,
  EVIDENCE_KINDS,
} from "@/lib/award";
import { formatDate } from "@/lib/copy";
import { DateField } from "@/components/ui/fields";

const shortDate = (iso?: string | null) => (iso ? formatDate(iso.slice(0, 10)) : "");

export function EvidencePanel({ passId }: { passId: string }) {
  const [data, setData] = useState<PassEvidence | null>(null);
  const [others, setOthers] = useState<EvidenceItem[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [fail, setFail] = useState("");
  const [msg, setMsg] = useState("");
  const [kind, setKind] = useState("receipt");
  const [filename, setFilename] = useState("");
  const [bizName, setBizName] = useState("");
  const [amount, setAmount] = useState("");
  const [signedOn, setSignedOn] = useState("");
  const [text, setText] = useState("");

  const load = useCallback((signal?: AbortSignal) => {
    Promise.all([core4.passEvidence(passId, signal), core4.allEvidence(signal).catch(() => ({ items: [] as EvidenceItem[], count: 0 }))])
      .then(([ev, all]) => {
        if (signal?.aborted) return;
        setData(ev);
        setOthers(all.items.filter((i) => i.pass_id !== passId && (i.status !== "linked" || i.candidates.some((c) => c.pass_id === passId))));
      })
      .catch((e) => { if (!signal?.aborted) setFail(errorMessage(e)); });
  }, [passId]);
  useEffect(() => { const ac = new AbortController(); void load(ac.signal); return () => ac.abort(); }, [load]);

  async function run(key: string, job: () => Promise<string | null>) {
    setBusy(key); setFail(""); setMsg("");
    try {
      const m = await job();
      if (m) setMsg(m);
      load();
    } catch (e) { setFail(errorMessage(e)); } finally { setBusy(null); }
  }

  const canAdd = !!(filename.trim() || text.trim() || bizName.trim() || amount.trim() || signedOn);
  const add = () => run("add", async () => {
    const identifiers: Record<string, unknown> = {};
    if (bizName.trim()) identifiers.business_name = bizName.trim();
    const won = amount.trim() ? Number(amount.replace(/[^\d]/g, "")) : NaN;
    if (Number.isFinite(won) && won > 0) identifiers.amount = won;
    if (signedOn) identifiers.signed_on = signedOn;
    const out = await core4.addEvidence({
      kind,
      ...(filename.trim() ? { filename: filename.trim() } : {}),
      ...(text.trim() ? { text: text.trim() } : {}),
      ...(Object.keys(identifiers).length ? { identifiers } : {}),
    });
    setFilename(""); setBizName(""); setAmount(""); setSignedOn(""); setText("");
    if (out.duplicate) return "이미 등록한 증빙이에요. 중복으로 세지 않았어요.";
    if (out.status === "linked" && out.pass_id === passId) return `${out.message ?? "증빙을 이 이용권에 자동으로 연결했어요"} · 신뢰도 ${confidencePct(out.confidence)}`;
    if (out.status === "linked") return `다른 이용권에 연결됐어요${out.message ? ` · ${out.message}` : ""}. 이 이용권이 맞으면 아래에서 다시 연결해 주세요.`;
    if (out.status === "needs_confirmation") return `확인 필요 · ${out.message ?? "일부 정보만 맞아서 사용자 확인을 기다려요"}`;
    return out.message ?? "맞는 이용권을 찾지 못했어요. 이 이용권이 맞으면 아래에서 연결해 주세요.";
  });

  if (!data) return null;
  const re = data.recheck;
  const reItems = re.drafts.length + re.goals.length + re.refund_checks.length;
  const reConflicts = re.conflicts?.length ?? 0;
  const sub = data.count
    ? `증빙 ${data.count}개 · 연결 ${data.linked_count}${data.pending_confirmation_count ? ` · 확인 대기 ${data.pending_confirmation_count}` : ""}${data.conflict_count ? ` · 값 충돌 ${data.conflict_count}` : ""}`
    : "계약서·영수증·문자를 넣으면 이용권에 자동으로 연결해요";

  const itemCard = (x: EvidenceItem, mine: boolean) => {
    const matched = (x.basis ?? []).filter((b) => b.matched !== false);
    return <EvidenceCard key={x.evidence_id} source={`${evidenceKindLabel(x.kind)}${x.filename ? ` · ${x.filename}` : ""}`} where={shortDate(x.created_at)}
      status={<Chip tone={evidenceStatusTone(x.status)} sm>{evidenceStatusLabel(x.status)}</Chip>}>
      {x.message && <p className="p mt-8">{x.message}</p>}
      <p className="cap mt-4">신뢰도 {confidencePct(x.confidence)}{matched.length ? ` · ${matched.map((b) => b.detail ?? evidenceFieldLabel(b.field)).join(" · ")}` : ""}</p>
      {x.status === "linked" && x.linked_by === "user" && <p className="cap mt-4">내가 확인해서 연결했어요.</p>}
      {(x.conflicts ?? []).map((c, i) => <p key={i} className="guard amber mt-8" role="note">{c.message ?? `${evidenceFieldLabel(c.field)} 값이 달라요`}</p>)}
      {x.text_excerpt && <p className="cap mt-4">{x.text_excerpt.slice(0, 140)}</p>}
      {mine ? <div className="btn-row mt-12">
        {x.status === "needs_confirmation" && <button type="button" className="btn pri sm" disabled={!!busy} onClick={() => run(`confirm-${x.evidence_id}`, async () => {
          await core4.confirmEvidence(x.evidence_id, { pass_id: passId });
          return "이용권에 연결했어요. 연결된 증빙이 바뀌어 관련 요청서·맡긴 일을 다시 확인해요.";
        })}>{busy === `confirm-${x.evidence_id}` ? "연결하고 있어요…" : "이 이용권에 연결하기"}</button>}
        {x.status === "unlinked" && <button type="button" className="btn sec sm" disabled={!!busy} onClick={() => run(`relink-${x.evidence_id}`, async () => {
          await core4.relinkEvidence(x.evidence_id, passId);
          return "다시 연결했어요.";
        })}>다시 연결하기</button>}
        {x.status === "linked" && <button type="button" className="btn text sm" disabled={!!busy} onClick={() => run(`unlink-${x.evidence_id}`, async () => {
          await core4.unlinkEvidence(x.evidence_id);
          return "연결을 풀었어요. 증빙 기록은 지우지 않고 남겨 둬요.";
        })}>연결 해제</button>}
      </div> : <button type="button" className="btn sec sm mt-12" disabled={!!busy} onClick={() => run(`relink-${x.evidence_id}`, async () => {
        await core4.relinkEvidence(x.evidence_id, passId);
        return "이 이용권에 연결했어요.";
      })}>{busy === `relink-${x.evidence_id}` ? "연결하고 있어요…" : "이 이용권으로 연결하기"}</button>}
    </EvidenceCard>;
  };

  return <Fold title="증빙으로 연결하기" sub={sub}>
    {msg && <p className="guard mt-12" role="status">{msg}</p>}
    {fail && <div className="td-err mt-12" role="alert">{fail}</div>}
    {re.needs_revalidation && <div className="guard amber mt-12" role="status">
      <div>{reItems > 0
        ? `증빙이 바뀌어 다시 확인할 것이 ${reItems}건 있어요 (요청서 ${re.drafts.length} · 맡긴 일 ${re.goals.length} · 환불 확인 ${re.refund_checks.length}).`
        : reConflicts > 0
          ? `증빙 값과 이용권 값이 달라 다시 확인이 필요한 부분이 ${reConflicts}건 있어요.`
          : "증빙이 바뀌어 다시 확인할 것이 있어요."} 자동으로 바꾸지 않아요.</div>
    </div>}

    {data.items.length > 0 && <div className="mt-8">
      <h3 className="lbl-s">이 이용권에 연결된 증빙</h3>
      <EvidenceBundleButton passId={passId} />
      {data.items.map((x) => itemCard(x, true))}
    </div>}

    {others.length > 0 && <div className="mt-8">
      <h3 className="lbl-s">연결을 기다리는 증빙</h3>
      <p className="sub">다른 이용권에 붙었거나 아직 어디에도 연결되지 않은 증빙이에요. 이 이용권이 맞으면 연결해 주세요.</p>
      {others.slice(0, 8).map((x) => itemCard(x, false))}
    </div>}

    <h3 className="lbl-s">증빙 추가</h3>
    <div className="field"><label htmlFor="ev-kind">증빙 종류</label>
      <select id="ev-kind" className="inp" value={kind} disabled={!!busy} onChange={(e) => setKind(e.target.value)}>
        {EVIDENCE_KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
      </select></div>
    <div className="field mt-12"><label htmlFor="ev-biz">업체 이름</label>
      <input id="ev-biz" className="inp" maxLength={80} placeholder="예: A필라테스 연남점" value={bizName} disabled={!!busy} onChange={(e) => setBizName(e.target.value)} /></div>
    <div className="field mt-12"><label htmlFor="ev-amt">금액 (원)</label>
      <input id="ev-amt" className="inp" inputMode="numeric" placeholder="예: 2400000" value={amount} disabled={!!busy} onChange={(e) => setAmount(e.target.value)} /></div>
    <DateField id="ev-date" className="mt-12" label="계약일 · 결제일" value={signedOn} disabled={!!busy} onChange={setSignedOn} />
    <div className="field mt-12"><label htmlFor="ev-name">파일 이름 (선택)</label>
      <input id="ev-name" className="inp" maxLength={200} placeholder="예: receipt.pdf" value={filename} disabled={!!busy} onChange={(e) => setFilename(e.target.value)} /></div>
    <div className="field mt-12"><label htmlFor="ev-text">증빙에 적힌 내용 (선택)</label>
      <textarea id="ev-text" className="inp" rows={3} maxLength={5000} value={text} disabled={!!busy} placeholder="예: 영수증 A필라테스 연남점 2,400,000원" onChange={(e) => setText(e.target.value)} /></div>
    <button type="button" className="btn sec mt-12" disabled={!!busy || !canAdd} onClick={add}>{busy === "add" ? "살펴보고 있어요…" : "증빙으로 추가하기"}</button>
    <p className="cap mt-8">넣은 증빙은 이용권의 업체명·금액·계약일·횟수와 맞춰 봐요. 신뢰도가 높으면 자동으로 연결하고, 애매하면 확인을 기다려요.</p>
  </Fold>;
}
