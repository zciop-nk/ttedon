"use client";
/** 잠금 해제한 점검의 PDF 저장. 서버가 파일을 준 뒤에만 내려받기를 시작했다고 알린다(실제 저장은 브라우저가 정한다). */
import { useState } from "react";
import { describeV2Error, v2Api, type V2ErrorInfo } from "@/lib/v2-api";

export function ReportPdfButton({
  checkId,
  className = "v2-btn v2-btn--outline v2-btn--block v2-mt12",
  onPaymentRequired,
}: {
  checkId: string;
  className?: string;
  /** 환불 등으로 열람 권한이 없어졌을 때(402) 화면을 서버 상태에 맞추게 한다. */
  onPaymentRequired?: () => void;
}) {
  const [state, setState] = useState<"idle" | "busy" | "done">("idle");
  const [error, setError] = useState<V2ErrorInfo | null>(null);

  async function save() {
    if (state === "busy") return;
    setState("busy");
    setError(null);
    try {
      const blob = await v2Api.getCheckReportPdf(checkId);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `ttedon-check-${checkId}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setState("done");
    } catch (err) {
      const info = describeV2Error(err);
      setState("idle");
      setError(info);
      if (info.code === "payment_required") onPaymentRequired?.();
    }
  }

  return (
    <>
      {error && (
        <div className="v2-notice v2-mt12" role="alert" data-pdf-error={error.code}>
          <b>{error.title}</b>
          <span>{error.detail}</span>
        </div>
      )}
      <button type="button" className={className} onClick={save} disabled={state === "busy"}>
        {state === "busy" ? "PDF를 만드는 중…" : error ? "PDF 다시 받기" : "PDF로 저장"}
      </button>
      {state === "done" && <p className="v2-cap v2-mt8" role="status">PDF 내려받기를 시작했어요. 브라우저의 다운로드 목록에서 확인해 주세요.</p>}
    </>
  );
}
