"use client";
/**
 * /check 사진·파일 입력. 파일만 고르고 전송은 부모가 한다.
 * - 서버가 외부 AI로 읽는 설정이면 동의를 먼저 받는다. 확인하지 못했을 때는 서버가 428로 막는다.
 */
import { useEffect, useRef, useState } from "react";
import { TdIcon } from "@/components/td/icon";
import { CHECK_FILE_ACCEPT } from "@/lib/check-input";
import type { CheckReader } from "@/lib/v2-api";

export function CheckFileInput({
  file,
  onPick,
  reader,
  consent,
  onConsent,
  busy,
}: {
  file: File | null;
  onPick: (file: File | null) => void;
  /** 아직 모르면 null */
  reader: CheckReader | null;
  consent: boolean;
  onConsent: (agreed: boolean) => void;
  busy: boolean;
}) {
  const [preview, setPreview] = useState("");
  const previewRef = useRef("");

  function show(next: File | null) {
    if (previewRef.current) URL.revokeObjectURL(previewRef.current);
    previewRef.current = next?.type.startsWith("image/") ? URL.createObjectURL(next) : "";
    setPreview(previewRef.current);
  }

  useEffect(() => () => { if (previewRef.current) URL.revokeObjectURL(previewRef.current); }, []);

  function pick(input: HTMLInputElement) {
    const next = input.files?.[0];
    input.value = ""; // 같은 파일을 다시 골라도 반응하게
    if (!next) return; // 고르기를 취소하면 먼저 고른 파일을 그대로 둔다
    show(next);
    onPick(next);
  }

  return (
    <div>
      <div className={`drop ${file ? "has" : ""}`} aria-busy={busy}>
        {preview && (
          // eslint-disable-next-line @next/next/no-img-element
          <img className="ocr-preview" src={preview} alt="고른 사진 미리보기" />
        )}
        <b role="status">{file ? file.name : "계약서 사진이나 PDF를 골라 주세요"}</b>
        <p>
          {file
            ? `${Math.max(1, Math.round(file.size / 1024)).toLocaleString("ko-KR")}KB${preview ? " · 흐리거나 잘린 곳이 없는지 봐 주세요" : ""}`
            : "JPG · PNG · WEBP · PDF, 10MB까지"}
        </p>
        <div className="btn-row">
          <label className="btn sec" aria-disabled={busy}>
            <input type="file" accept="image/*" capture="environment" disabled={busy} aria-label="카메라로 계약서 촬영" onChange={(e) => pick(e.currentTarget)} />
            <TdIcon name="camera" />사진 찍기
          </label>
          <label className="btn sec" aria-disabled={busy}>
            <input type="file" accept={CHECK_FILE_ACCEPT} disabled={busy} aria-label="갤러리나 파일에서 선택" onChange={(e) => pick(e.currentTarget)} />
            <TdIcon name="clip" />{file ? "다시 고르기" : "파일 선택"}
          </label>
        </div>
      </div>
      {reader?.external ? (
        <div className="v2-notice v2-notice--amber v2-mt12">
          <b>원본이 외부 AI로 전송돼요</b>
          <span>글자를 읽으려고 원본을 {reader.model ?? "외부 AI"}로 보내요. 이름·연락처를 가리기 전의 원본이에요. 파일 이름과 내 계정 정보는 보내지 않아요.</span>
          <label className="v2-check v2-mt8">
            <input type="checkbox" checked={consent} disabled={busy} onChange={(e) => onConsent(e.target.checked)} />
            <span>원본을 외부 AI로 보내는 데 동의해요</span>
          </label>
        </div>
      ) : (
        <p className="v2-help v2-mt12">
          {reader?.parser === "rule" ? "지금은 글자가 들어 있는 PDF만 읽을 수 있어요. 사진이나 스캔본은 내용을 글로 붙여넣어 주세요. " : ""}
          원본 파일은 저장하지 않아요.
        </p>
      )}
    </div>
  );
}
