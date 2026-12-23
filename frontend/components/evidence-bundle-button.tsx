"use client";
/**
 * F04-08 · F09-07 증빙 묶음 — 이용권 또는 사건의 증빙을 ZIP 한 파일로 묶어 바로 내려받는다.
 * POST /api/evidence-bundles로 묶음 기록을 만들고, GET .../download로 내려받아요.
 * 원본 사진·PDF는 저장하지 않으므로 마스킹 원문·요약이 들어간다는 점을 그대로 안내한다.
 */
import { useState } from "react";
import { errorMessage, passTools } from "@/lib/api";
import { downloadFile } from "@/lib/plan-price";
import { safeDownloadName } from "@/lib/pass-tools";

export function EvidenceBundleButton({
  passId,
  caseId,
  evidenceIds,
  label,
  className = "btn sec sm",
}: {
  passId?: string;
  caseId?: string;
  evidenceIds?: string[];
  label?: string;
  className?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");

  async function go() {
    if (busy) return;
    setBusy(true);
    setMsg("");
    setFail("");
    try {
      const b = await passTools.createBundle({
        ...(passId ? { pass_id: passId } : {}),
        ...(caseId ? { case_id: caseId } : {}),
        ...(evidenceIds ? { evidence_ids: evidenceIds } : {}),
      });
      await downloadFile(passTools.bundleDownloadPath(b.bundle_id), safeDownloadName(b.filename));
      setMsg(
        b.item_count > 0
          ? `증빙 ${b.item_count}개를 ZIP으로 묶어 내려받았어요. 원본 파일은 저장되지 않고 마스킹 원문·요약만 담겨요.`
          : "증빙이 아직 없어 요약만 담긴 ZIP을 내려받았어요.",
      );
    } catch (e) {
      setFail(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="pt-bundle">
      <button type="button" className={className} disabled={busy} onClick={go}>
        {busy ? "묶는 중…" : (label ?? (caseId ? "이 사건 증빙 ZIP으로 받기" : "이 이용권 증빙 ZIP으로 받기"))}
      </button>
      {msg && <p className="guard mt-8" role="status">{msg}</p>}
      {fail && <div className="td-err mt-8" role="alert">{fail}</div>}
    </div>
  );
}
