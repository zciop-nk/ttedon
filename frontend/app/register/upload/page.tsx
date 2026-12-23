"use client";
// A2-1 촬영·문서 → A2-2 원문↔추출 항목 비교·확인·수정 → DONE(AI 관리 시작).
// - 모바일 카메라 직접 촬영(capture="environment")과 갤러리·파일 선택을 따로 둔다.
// - POST /api/passes/intake/uploads (초안만 만들고 원본은 저장 안 함, 외부 전송 전 동의 게이트)
// - 사진 글자를 실제로 읽지 않았으면 읽지 않았다고 그대로 말한다(lib/ocr-compare.ts).
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { OcrCompare, type ReadView } from "@/components/ocr-compare";
import { ProductShell } from "@/components/product-shell";
import { RegisterDone } from "@/components/td/pass-form";
import { TdIcon } from "@/components/td/icon";
import { Face, SCENE } from "@/components/td/ui";
import { Sticker } from "@/components/td/v41";
import { Fold, Lead } from "@/components/td/flow";
import { ApiError, errorMessage, p0b, wave, type Intake, type OcrCapability } from "@/lib/api";
import { fieldLabel, formErrors, fromDraft, missingKeys, toPayload, type PassForm } from "@/lib/pass-form";
import { isMethodNote, ocrStatusInfo, qualitySummary } from "@/lib/ocr-compare";
import type { Pass } from "@/lib/types";

const ACCEPT = "image/jpeg,image/png,image/webp,application/pdf,.jpg,.jpeg,.png,.webp,.pdf";

export default function UploadPass() {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState("");
  const [intake, setIntake] = useState<Intake | null>(null);
  const [f, setF] = useState<PassForm | null>(null);
  const [show, setShow] = useState(false);
  const [view, setView] = useState<ReadView>("source");
  const [busy, setBusy] = useState<"" | "upload" | "save">("");
  const [error, setError] = useState("");
  const [done, setDone] = useState<Pass | null>(null);
  const [cap, setCap] = useState<OcrCapability | null>(null);
  const [consent, setConsent] = useState(false);
  const [inputKey, setInputKey] = useState(0);
  const lock = useRef(false);
  const previewRef = useRef("");

  useEffect(() => {
    const ac = new AbortController();
    p0b.capability(ac.signal).then((c) => { if (!ac.signal.aborted) setCap(c); }).catch(() => {});
    return () => ac.abort();
  }, []);

  useEffect(() => () => { if (previewRef.current) URL.revokeObjectURL(previewRef.current); }, []);

  async function job(kind: "upload" | "save", work: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true; setBusy(kind); setError("");
    try { await work(); } catch (e) {
      const detail = e instanceof ApiError && typeof e.data.detail === "string" && [400, 413, 415, 422, 428].includes(e.status) ? e.data.detail : "";
      setError(detail || errorMessage(e));
    } finally { lock.current = false; setBusy(""); }
  }

  const doorClosed = Boolean(cap?.external) && !consent;
  const makePreview = (next: File | null) => {
    if (previewRef.current) URL.revokeObjectURL(previewRef.current);
    previewRef.current = next && next.type.startsWith("image/") ? URL.createObjectURL(next) : "";
    setPreview(previewRef.current);
  };
  const pick = (next: File | null) => {
    makePreview(next); setFile(next); setError(""); setIntake(null); setF(null); setShow(false);
  };
  const reset = () => { makePreview(null); setFile(null); setIntake(null); setF(null); setShow(false); setError(""); setInputKey((k) => k + 1); };
  const upload = () => file && !doorClosed && job("upload", async () => {
    const r = await wave.upload(file, { consentExternal: consent });
    setIntake(r); setF(fromDraft(r.draft)); setShow(false); setView(r.field_evidence?.length ? "source" : "fields"); window.scrollTo(0, 0);
  });
  const errors = f ? formErrors(f) : {};
  const save = () => { setShow(true); if (!intake || !f) return; if (Object.keys(errors).length) { setView("fields"); return; } return job("save", async () => setDone(await wave.confirmIntake(intake.intake_id, toPayload(f)))); };

  if (done) return <ProductShell current="/passes" back="/passes" title="등록 완료"><RegisterDone passId={done.pass_id} title={`${done.business.name} ${done.contract.product_name}`} /></ProductShell>;

  if (intake && f) {
    const st = ocrStatusInfo(intake);
    const quality = qualitySummary(intake.quality);
    const warnings = Array.from(new Set([...(intake.warnings ?? []), ...(intake.quality_warnings ?? [])]));
    const nothing = !Object.values(intake.field_evidence ?? {}).some((e) => !!e && !!(e as { matched_text?: string }).matched_text); // 원문에서 찾은 값이 하나도 없음
    return <ProductShell current="/passes" back="/register" title="읽은 내용 확인"
      cta={view === "source" ? <button type="button" className="btn pri" disabled={!!busy} onClick={() => { setView("fields"); window.scrollTo(0, 0); }}>읽은 값 확인하기</button>
        : <button type="button" className="btn pri" disabled={!!busy} onClick={save}>{busy === "save" ? "저장하고 있어요…" : "확인했어요, 저장하기"}</button>}>
      {view === "source" ? <>
        {!nothing && <div className="mt-8"><Sticker tone="lime">사진에서 찾았어요</Sticker></div>}
        <p className="read-tip">{nothing ? (st.tone === "coral" ? st.honest : "등록에 필요한 내용을 찾지 못했어요. 원문을 보며 직접 채워 주세요.") : st.isRealOcr || intake.pages?.some((p) => p.text) ? "항목을 누르면 원문의 어디에서 읽었는지 보여 드려요. 흐린 글자는 직접 확인해 주세요." : st.honest}</p>
      </> : <Lead title={nothing ? "문서를 읽지 못했어요." : "맞는지 확인해 주세요."}>{nothing ? (st.tone === "coral" ? st.honest : "등록에 필요한 내용을 찾지 못했어요. 아래 칸을 직접 채워 주세요.") : st.isRealOcr || intake.pages?.some((p) => p.text) ? "일부 내용을 자동으로 읽었어요. 원문과 같은지 확인해 주세요." : st.honest}</Lead>}
      {intake.missing_fields.length > 0 && view === "fields" && <div className="guard amber mt-8"><div>
        <b>{intake.missing_fields.length}칸을 읽지 못했어요.</b> {intake.missing_fields.map(fieldLabel).join(", ")} 칸을 직접 채워 주세요.</div></div>}
      {view === "fields" && warnings.filter((w) => !isMethodNote(w)).map((w) => <p className="help mt-8" key={w}>{w.replace(/\s*—\s*/g, ". ")}</p>)}
      {error && <div className="td-err mt-12" role="alert">{error}</div>}
      <OcrCompare intake={intake} file={file} preview={preview} f={f} setF={setF} errors={errors} show={show} missing={missingKeys(intake.missing_fields)} disabled={!!busy} view={view} setView={setView} />
      <div className="folds"><Fold title="어떻게 읽었나요?" sub={`${intake.filename}${intake.page_count ? ` · ${intake.page_count}쪽` : ""}`}>
        <p className="sub">{st.honest}</p>
        {quality.length > 0 && <p className="sub mt-8">사진 보정: {quality.join(" · ")}</p>}
        <p className="sub mt-8">{intake.privacy?.masked ? `개인정보 ${intake.privacy.masked}곳을 가리고 읽었어요. ` : ""}원본 파일은 남기지 않아요.</p>
      </Fold></div>
      <button type="button" className="btn text" disabled={!!busy} onClick={reset}>다른 사진·파일로 다시 읽기</button>
    </ProductShell>;
  }

  return <ProductShell current="/passes" back="/register" title="사진·문서로 등록"
    cta={<button type="button" className="btn pri" disabled={!file || !!busy || doorClosed} onClick={upload}>{busy === "upload" ? "읽고 있어요…" : doorClosed ? "외부 전송 동의가 필요해요" : "이 파일 읽기"}</button>}>
    <Lead title="계약서를 보여 주세요.">읽은 문장을 원문에서 하나씩 짚어 드릴게요. 확인하기 전에는 저장하지 않아요.</Lead>
    {error && <div className="td-err mt-12" role="alert">{error}</div>}
    {error && file && <Link className="btn sec sm mt-8" href="/register/pass">직접 입력하기</Link>}
    <div className={`drop ${file ? "has" : ""}`} aria-busy={busy === "upload"}>
      {preview
        // eslint-disable-next-line @next/next/no-img-element
        ? <img className="ocr-preview" src={preview} alt="고른 사진 미리보기" /> : <span className="fc"><Face k={busy === "upload" ? SCENE.work : SCENE.search} /></span>}
      <b role="status">{busy === "upload" ? "글자를 읽고 있어요" : file ? file.name : "사진이나 PDF를 골라 주세요"}</b>
      <p>{file ? `${(file.size / 1024).toFixed(0)}KB${preview ? " · 흐리거나 잘린 곳이 없는지 봐 주세요" : ""}` : "JPG · PNG · WEBP · PDF, 10MB까지"}</p>
      <div className="btn-row">
        {/* 모바일 카메라 직접 촬영: capture="environment" → 후면 카메라가 바로 열려요 */}
        <label className="btn sec" aria-disabled={!!busy}><input key={`cam-${inputKey}`} id="doc-camera" type="file" accept="image/*" capture="environment" disabled={!!busy}
          aria-label="카메라로 계약서 촬영" onChange={(e) => pick(e.target.files?.[0] ?? null)} /><TdIcon name="camera" />사진 찍기</label>
        {/* 갤러리·파일 선택: 촬영 강제 없음 */}
        <label className="btn sec" aria-disabled={!!busy}><input key={`gal-${inputKey}`} id="doc" type="file" accept={ACCEPT} disabled={!!busy}
          aria-label="갤러리나 파일에서 선택" onChange={(e) => pick(e.target.files?.[0] ?? null)} /><TdIcon name="clip" />{file ? "다시 고르기" : "파일 선택"}</label>
      </div>
    </div>
    {cap?.external ? <div className="guard amber mt-16"><div>
      <b>사진이 외부 AI로 전송돼요.</b> 글자를 읽으려고 원본 사진을 {cap.model ?? "OpenAI"}로 보내요. 파일 이름과 내 정보는 함께 보내지 않아요.
      <label className="ocr-consent"><input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} disabled={!!busy} />
        <span>원본 사진을 외부 AI로 보내는 데 동의해요</span></label></div></div>
      : <p className="help mt-16">{cap?.parser === "rule" ? "지금 서버는 글자가 들어 있는 PDF만 읽을 수 있어요. 사진을 고르면 읽지 못한 칸을 직접 채우게 도와 드려요. " : cap ? "이 서버 안에서만 읽고 외부로 보내지 않아요. " : ""}주민번호·계좌·전화번호는 가려서 저장하고, 원본 파일은 남기지 않아요.</p>}
    {!file && <Link className="btn text mt-8" href="/register/pass">직접 입력하기</Link>}
  </ProductShell>;
}
