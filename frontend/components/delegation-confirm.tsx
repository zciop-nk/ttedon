"use client";
// F11-06 음성 위임: 확인 카드(pending_confirmation)에서 바로 맡긴 일로 저장한다.
// POST /api/agent/confirmations/{id}/confirm 뿐 — 실제 전화·발송 같은 외부 실행은 하지 않는다.
import Link from "next/link";
import { useState } from "react";
import { delegationCardView, delegationSavedMessage, type DelegationCard } from "@/lib/delegation";
import { describeV2Error, V2ApiError, v2Api } from "@/lib/v2-api";

export function DelegationConfirm({ card }: { card: DelegationCard }) {
  const view = delegationCardView(card);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (saved) {
    return (
      <div className="mt-8" role="status">
        <p className="sub">{saved}</p>
        <Link className="btn sm sec mt-8" href="/goals">맡긴 일에서 보기</Link>
      </div>
    );
  }
  if (!view.canSave || !card.confirmation_id) return null;

  async function save() {
    if (busy || !card.confirmation_id) return;
    setBusy(true);
    setError(null);
    try {
      const out = await v2Api.confirmDelegation(card.confirmation_id);
      setSaved(delegationSavedMessage(out));
    } catch (e) {
      if (e instanceof V2ApiError && e.code === "confirmation_expired") {
        setError("확인 카드 유효 시간이 지났어요. 다시 말씀해 주세요.");
      } else {
        const info = describeV2Error(e);
        setError(`${info.title} ${info.detail}`.trim());
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-8">
      <button type="button" className="btn sm pri" disabled={busy} onClick={() => void save()} data-delegation-confirm="ready">
        {busy ? "저장하는 중…" : view.label}
      </button>
      <p className="cap mt-8">{view.note}</p>
      {error && <p className="cap mt-8" role="alert" style={{ color: "var(--red)" }}>{error}</p>}
    </div>
  );
}
