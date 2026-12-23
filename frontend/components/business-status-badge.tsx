"use client";
// 이용권 상세·양도 화면의 사업자 상태 배지 (F07-06). GET /api/passes/{id}/business-status
// 상태 조회만 하는 읽기 전용 API다. 연습용 명부(fake)면 국세청 조회처럼 말하지 않는다.
import { useEffect, useState } from "react";
import { Chip } from "@/components/td/ui";
import { request } from "@/lib/api";
import { bizSourceNote, bizTone, type PassBizStatus } from "@/lib/biz-status";

export function BusinessStatusBadge({ passId, className = "" }: { passId: string; className?: string }) {
  const [s, setS] = useState<PassBizStatus | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const ac = new AbortController();
    request<PassBizStatus>(`/api/passes/${encodeURIComponent(passId)}/business-status`, { signal: ac.signal })
      .then((x) => { if (!ac.signal.aborted) { setS(x); setFailed(false); } })
      .catch(() => { if (!ac.signal.aborted) setFailed(true); });
    return () => ac.abort();
  }, [passId]);
  if (failed) return <p className="cap">사업자 상태를 불러오지 못했어요.</p>;
  if (!s) return null;
  return <div className={className} aria-label="사업자 상태">
    <Chip tone={bizTone(s)} sm>사업자 상태 · {s.label}</Chip>
    <p className="sub mt-4">{s.message}</p>
    {s.checked && <p className="cap mt-4">{bizSourceNote(s)}</p>}
  </div>;
}
