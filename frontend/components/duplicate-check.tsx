"use client";
// 중복 구매 경고 (F12-05). POST /api/passes/duplicate-check — 새 이용권이 이미 가진 이용권과
// 업종·기간·잔여 횟수 기준으로 겹치는지 먼저 확인한다. 저장·결제를 막지 않는다.
import { useState } from "react";
import { Fold } from "@/components/td/flow";
import { Chip } from "@/components/td/ui";
import { request } from "@/lib/api";
import { DUPLICATE_INDUSTRIES, duplicateLevelLabel, duplicateTone, type DuplicateCheckResult } from "@/lib/duplicate-purchase";
import { errorMessage } from "@/lib/api";

const todayKst = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" });

export function DuplicateCheck({ businessName, startOn, expiresOn }: { businessName: string; startOn: string; expiresOn: string }) {
  const [industry, setIndustry] = useState<string>("필라테스");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<DuplicateCheckResult | null>(null);

  async function check() {
    if (busy) return;
    setBusy(true); setError("");
    try {
      const today = todayKst();
      setResult(await request<DuplicateCheckResult>("/api/passes/duplicate-check", {
        method: "POST",
        body: JSON.stringify({
          industry,
          ...(businessName.trim() ? { business_name: businessName.trim() } : {}),
          start_on: startOn || today,
          ...(expiresOn ? { expires_on: expiresOn } : {}),
          as_of: today,
        }),
      }));
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }

  return <Fold title="이미 가진 이용권과 겹치는지 확인" sub="사기 전에 같은 업종·기간·남은 횟수를 봐요">
    <p className="sub">업종을 고르고 확인을 누르면, 지금 가진 이용권에 남은 횟수가 있는데 기간이 겹치는지 먼저 알려 드려요. 저장하거나 결제를 막지 않아요.</p>
    <div className="field mt-12"><label htmlFor="dup-industry">새 이용권의 업종</label>
      <select id="dup-industry" className="inp" value={industry} disabled={busy} onChange={(e) => setIndustry(e.target.value)}>
        {DUPLICATE_INDUSTRIES.map((x) => <option key={x}>{x}</option>)}
      </select></div>
    <button type="button" className="btn sec mt-12" disabled={busy} onClick={check}>{busy ? "확인하는 중…" : "겹치는 이용권 확인"}</button>
    {error && <div className="td-err mt-12" role="alert">{error}</div>}
    {result && <div className="mt-12">
      <Chip tone={duplicateTone(result.level)}>{duplicateLevelLabel(result.level)}</Chip>
      {result.warnings.length > 0 && <ul className="mt-8">
        {result.warnings.map((w) => <li key={`${w.pass_id}-${w.code}`} className="ev">
          <b>{w.severity === "warn" ? "겹침" : "확인"} · {w.business_name} {w.product_name}</b>
          <p className="sub mt-4">{w.message}</p>
        </li>)}
      </ul>}
      {result.warnings.length === 0 && <p className="sub mt-8">{result.messages[0]}</p>}
      <p className="cap mt-8">{result.note}</p>
    </div>}
  </Fold>;
}
