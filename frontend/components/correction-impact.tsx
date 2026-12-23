"use client";
// N06 정정 영향 범위: GET /api/cases/{id}/correction-impact. 무엇이 무효가 됐고 무엇이 그대로인지.
import { useEffect, useState } from "react";
import { request } from "@/lib/api";

type Impact = { is_correction: boolean; decision?: { before: string; after: string };
  drafts?: { draft_id: string; status: string; already_in_mock_outbox: boolean }[];
  goals_replanned?: { goal_id: string; plan_version: number; status: string }[];
  untouched_cases_same_pass?: string[] };
const DEC: Record<string, string> = { ACTION: "요청서 준비", HOLD: "보류", SILENT: "할 일 없음" };

export function CorrectionImpact({ caseId }: { caseId: string }) {
  const [x, setX] = useState<Impact | null>(null);
  useEffect(() => {
    const ac = new AbortController();
    request<Impact>(`/api/cases/${encodeURIComponent(caseId)}/correction-impact`, { signal: ac.signal }).then(setX).catch(() => setX(null));
    return () => ac.abort();
  }, [caseId]);
  if (!x?.is_correction) return null;
  const drafts = x.drafts ?? [];
  const sent = drafts.filter((d) => d.already_in_mock_outbox).length;
  return <section aria-label="정정 영향">
    <h3 className="lbl-s">정정으로 바뀐 것</h3>
    <ul className="plain">
      {x.decision && <li>판단: {DEC[x.decision.before] ?? x.decision.before} → {DEC[x.decision.after] ?? x.decision.after}</li>}
      <li>이전 요청서 {drafts.length}건은 이제 승인할 수 없어요{sent ? ` (이미 모의 보낸 편지함에 저장된 ${sent}건은 기록으로 남아요)` : ""}</li>
      {(x.goals_replanned ?? []).map((g) => <li key={g.goal_id}>맡긴 일은 다음 계획을 바꿨어요</li>)}
      <li>같은 이용권의 다른 사건 {(x.untouched_cases_same_pass ?? []).length}건은 그대로예요</li>
    </ul>
  </section>;
}
