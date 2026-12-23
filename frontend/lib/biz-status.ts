/**
 * 사업자 상태 배지(F07-06) — GET /api/passes/{id}/business-status 응답 타입과 문구.
 * 응답 모양은 backend/app/api/bizstatus.py pass_business_status() 그대로다.
 */
export type PassBizStatus = {
  pass_id: string;
  business_name: string;
  biz_reg_no_masked: string | null;
  checked: boolean;
  lookup_ok: boolean;
  status: string | null;
  label: string;
  closed_on: string | null;
  source: string | null;
  live_lookup: boolean;
  verdict: { decision: string | null; reason: string | null; message: string } | null;
  message: string;
  error?: string | null;
  as_of: string;
};

export type BizTone = "forest" | "amber" | "coral" | "";

export function bizTone(s: Pick<PassBizStatus, "checked" | "lookup_ok" | "status">): BizTone {
  if (!s.checked) return "";
  if (!s.lookup_ok) return "amber";
  if (s.status === "active") return "forest";
  if (s.status === "closed") return "coral";
  return "amber"; // 휴업 · 국세청에 없는 번호
}

/** 배지 옆에 붙는 출처 안내.국세청 실제 조회인지 연습용 명부인지 구분한다. */
export function bizSourceNote(s: PassBizStatus): string {
  if (!s.checked) return "사업자등록번호를 적으면 영업 상태를 확인할 수 있어요";
  const when = s.as_of ? ` · ${s.as_of} 기준` : "";
  if (!s.lookup_ok) return `상태를 확인하지 못했어요${when}`;
  if (!s.live_lookup) return `연습용 자료로 확인했어요. 실제 영업 여부는 국세청에서 봐 주세요${when}`;
  const number = s.biz_reg_no_masked ? ` (${s.biz_reg_no_masked})` : "";
  return `국세청 사업자등록 상태조회${number}${when}`;
}
