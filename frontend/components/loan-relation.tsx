"use client";
// 03-08 차용 관계별 말투 — 관계를 확인된 것만 저장하고, 확인 전에는 기본 말투로 안내한다. 미리보기일 뿐 발송하지 않는다.
import { useCallback, useEffect, useState } from "react";
import { errorMessage, p0b } from "@/lib/api";

export const REL = [
  { value: "family", label: "가족" }, { value: "friend", label: "친구" }, { value: "colleague", label: "동료·업무" },
  { value: "acquaintance", label: "지인" }, { value: "other", label: "기타" }, { value: "unknown", label: "관계 미확인" },
];

export function LoanRelation({ loanId, onSaved }: { loanId: string; onSaved?: () => void }) {
  const [rel, setRel] = useState<string | null>(null);
  const [known, setKnown] = useState(false);
  const [preview, setPreview] = useState<{ rule: string; draft_lines: string[]; note: string } | null>(null);
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback((signal?: AbortSignal) => {
    p0b.loanRelation(loanId, signal).then((r) => { setRel(r.relation); setKnown(r.relation_known); }).catch(() => {});
    p0b.tonePreview(loanId, undefined, signal).then(setPreview).catch(() => setPreview(null));
  }, [loanId]);
  useEffect(() => { const ac = new AbortController(); load(ac.signal); return () => ac.abort(); }, [load]);
  async function pick(value: string) {
    setBusy(true); setMsg(""); setFail("");
    try {
      const r = await p0b.setLoanRelation(loanId, value);
      setRel(r.relation); setKnown(r.relation_known);
      setPreview(await p0b.tonePreview(loanId));
      setMsg(`관계를 '${r.label ?? value}'로 저장했어요.`);
      onSaved?.();
    } catch (e) { setFail(errorMessage(e)); } finally { setBusy(false); }
  }
  return <section aria-label="차용 관계와 말투">
    <h3 className="lbl-s">어떤 사이인가요?</h3>
    <p className="cap">{known ? `저장된 관계: ${REL.find((r) => r.value === rel)?.label ?? rel}` : "관계를 아직 몰라요. 추측하지 않고 기본 말투를 써요."}</p>
    <div className="opts mt-8" role="group" aria-label="차용 관계">
      {REL.map((r) => <button key={r.value} type="button" className="opt" disabled={busy} aria-pressed={rel === r.value} onClick={() => pick(r.value)}>{r.label}</button>)}
    </div>
    {msg && <p className="cap mt-8" role="status">{msg}</p>}
    {fail && <div className="td-err mt-8" role="alert">{fail}</div>}
    {preview && <div className="mt-16">
      <p className="cap">{preview.rule}</p>
      <p className="sub mt-4" style={{ fontWeight: 700 }}>{preview.draft_lines[0]}</p>
      <p className="cap mt-4">미리보기예요. 실제로 보내지 않아요.</p>
    </div>}
  </section>;
}
