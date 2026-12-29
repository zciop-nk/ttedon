"use client";
// 카톡 글을 붙여 넣거나 캡처에서 글자만 읽어요. 캡처와 읽은 글은 서버에 저장하지 않아요.
import { useEffect, useState } from "react";
import { Fold } from "@/components/td/flow";
import { ApiError, errorMessage, p0b, v15, type OcrCapability } from "@/lib/api";

export function ChatImport({ text, onText, onDone }: { text: string; onText: (t: string) => void; onDone: (t: string) => void }) {
  const [cap, setCap] = useState<OcrCapability | null>(null);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => { const ac = new AbortController(); p0b.capability(ac.signal).then((c) => { if (!ac.signal.aborted) setCap(c); }).catch(() => {}); return () => ac.abort(); }, []);
  const closed = !cap || (cap.external && !consent);
  async function read(file: File | null) {
    if (!file || busy) return;
    setBusy(true); setErr("");
    try { const r = await v15.readLoanCapture(file, consent); const t = r.text.slice(0, 2000); onText(t); onDone(t); }
    catch (e) { setErr(e instanceof ApiError && typeof e.data.detail === "string" ? e.data.detail : errorMessage(e)); }
    finally { setBusy(false); }
  }
  return <div className="folds"><Fold title="카톡에서 가져오기" sub="붙여 넣거나 캡처를 올려 주세요">
    <div className="field"><label htmlFor="chat-text">카톡 내용</label>
      <textarea id="chat-text" className="inp" rows={4} maxLength={2000} value={text} disabled={busy} placeholder="예: 언니 나 30만 원만 빌려줘. 1월 25일까지 갚을게" onBlur={() => onDone(text)}
        onChange={(e) => { onText(e.target.value); if ((e.nativeEvent as InputEvent).inputType === "insertFromPaste") onDone(e.target.value); }} />
      <p className="help">빈칸을 채울 때만 읽고 저장하지 않아요.</p></div>
    {cap?.external && <label className="ocr-consent"><input type="checkbox" checked={consent} disabled={busy} onChange={(e) => setConsent(e.target.checked)} />
      <span>캡처를 읽으려고 원본 사진을 외부 AI({cap.model ?? "OpenAI"})로 보내는 데 동의해요</span></label>}
    <label className="btn sec mt-8 file-pick" aria-disabled={busy || closed}><input type="file" accept="image/jpeg,image/png,image/webp" disabled={busy || closed} aria-label="카톡 캡처 고르기"
      onChange={(e) => { const f = e.target.files?.[0] ?? null; e.target.value = ""; void read(f); }} />{busy ? "글자를 읽고 있어요…" : "캡처 고르기"}</label>
    {err && <div className="td-err mt-8" role="alert">{err}</div>}
  </Fold></div>;
}
