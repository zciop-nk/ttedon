import type { Case, Draft, Record as Log } from "./types.ts";
import { isPending } from "./presentation.ts";

// 처리 기록에는 공지 사건(case-…)과 빌려준 돈 사건(loancase-…)이 섞여 있어요.
// 빌려준 돈 사건은 /api/cases 에 없어서, 공지 사건처럼 불러오면 404가 나요. 번호 앞부분으로 나눠요.
export const LOAN_CASE_PREFIX = "loancase-";
export function isLoanCaseId(id: string | null | undefined): boolean {
  return !!id && id.startsWith(LOAN_CASE_PREFIX);
}

export function recentIds(records: Log[], decidedOnly = false) {
  return Array.from(new Set(records.slice().reverse()
    .filter(r => !decidedOnly || r.kind === "decided")
    .map(r => r.case_id).filter((id): id is string => !!id)));
}

// 홈의 "지금 확인할 일" (공지 사건만). 사건 하나를 못 불러와도 나머지는 보여 줘요.
// failed 는 못 불러온 사건 수예요. 홈은 이 숫자로 "일부를 못 불러왔어요"만 따로 알려요.
export async function activeCasesWithFailures(records: Log[], read: (id: string) => Promise<Case | null>,
  drafts: (id: string) => Promise<Draft[]>): Promise<{ cases: Case[]; failed: number }> {
  let failed = 0;
  const safe = async <T>(job: () => Promise<T>, fallback: T): Promise<T> => {
    try { return await job(); } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") throw e;
      failed += 1; return fallback;
    }
  };
  const ids = recentIds(records, true).filter(id => !isLoanCaseId(id));
  const cases = await Promise.all(ids.map(id => safe(() => read(id), null)));
  const replaced = new Set(cases.map(c => c?.supersedes_case_id));
  const active = await Promise.all(cases.map(async c => {
    if (!c || replaced.has(c.case_id) || c.decision === "SILENT") return null;
    if (c.decision === "HOLD") return c;
    const list = await safe(() => drafts(c.case_id), null);
    return list?.some(isPending) ? c : null;
  }));
  return { cases: active.filter((c): c is Case => !!c), failed };
}

export async function activeCases(records: Log[], read: (id: string) => Promise<Case | null>,
  drafts: (id: string) => Promise<Draft[]>) {
  return (await activeCasesWithFailures(records, read, drafts)).cases;
}

export const SOURCE_BADGE: Record<string, string> = {
  manual: "직접 입력",
  replay: "재생한 소식",
  internal: "자동 점검",
};
/** 출처 배지 문구 (UI-09). 내부 enum 값은 화면에 내보내지 않아요. */
export const sourceBadge = (kind?: string | null) => (kind && SOURCE_BADGE[kind]) || null;

const labels: Record<Log["kind"], string> = {
  notice_received: "소식을 받았어요", approved: "요청서를 승인했어요", rejected: "요청서를 거절했어요",
  edited: "새 버전으로 저장했어요", invalidated: "이전 요청서는 더 이상 사용할 수 없어요",
  draft_ready: "요청서를 준비했어요", mock_sent: "모의 보낸 편지함에 저장했어요", decided: "확인을 마쳤어요",
};
// 서버가 남긴 판단 기록 중 개발용 표현(모델 키, 검색 상위 8, Personal 등)을 사용자 말로 바꿔요.
// 원문은 recordDetail 로 따로 남겨, 처리 기록의 "자세한 기록"에서 볼 수 있어요 (심사 증빙용).
const FRIENDLY: [RegExp, (m: RegExpMatchArray) => string][] = [
  [/^근거 조항 (\d+)건 확인/, m => `근거 조항 ${m[1]}건을 확인했어요`],
  [/^Deep Agents 검토: 모델 키가 없어/, () => "추가 교차 검토는 이번에 하지 않았어요"],
  [/^Deep Agents 검토:/, () => "여러 역할로 나눠 한 번 더 검토했어요 (판단은 그대로)"],
  [/^Personal (결정형 폴백|미실행)/, () => "내 기억과 설정을 정해진 규칙으로 확인했어요"],
  [/^Personal/, () => "내 기억과 설정을 참고해 다시 살펴봤어요"],
  [/^사업자 상태 조회/, () => "사업자 상태를 조회했어요"],
  [/^\[차용 설명\]/, () => "빌려준 돈 판단 이유를 정리했어요"],
  [/^공지 분류:/, () => "받은 소식의 종류를 확인했어요"],
  // "H9 환불 확인: 일부만 받았어요 → 300,000원 받음, …" → 코드(H9)만 떼고 서버 문장·금액은 그대로
  [/^H9 환불 예정일\((\d{4})-(\d{2})-(\d{2})\) 경과/, m => `환불 예정일(${+m[2]}월 ${+m[3]}일)이 지나 받았는지 여쭤봤어요`],
  [/^H9 환불 예정일 기록:\s*(\d{4})-(\d{2})-(\d{2})(.*)$/, m => `환불 예정일을 ${+m[2]}월 ${+m[3]}일로 적었어요${m[4]}`],
  [/^H9\s+(.*)$/, m => m[1].startsWith("환불 확인:") ? `환불 확인 · ${m[1].slice(6).trim().replace(/\s*→\s*/g, " · ")}` : m[1]],
  [/^H9 환불 확인:\s*(.*)$/, m => `환불 확인 · ${m[1].replace(/\s*→\s*/g, " · ")}`],
];
const CODE = /^\s*(\[차용(\s+(ACTION|HOLD|SILENT))?\]|(ACTION|HOLD|SILENT):)\s*/;
export function recordLabel(r: Log) {
  if (r.kind !== "decided") return labels[r.kind] || "처리 기록";
  // "ACTION: …", "[차용 ACTION] …" 같은 판단 코드는 화면에 보이지 않게 떼요.
  const text = r.message.replace(CODE, "");
  for (const [re, say] of FRIENDLY) { const m = text.match(re); if (m) return say(m); }
  return text || labels.decided;
}
// 사용자 문구와 원문이 다르면 원문을 돌려줘요 (같으면 null).
export function recordDetail(r: Log): string | null {
  if (r.kind !== "decided" || !r.message) return null;
  return recordLabel(r) === r.message.replace(CODE, "") ? null : r.message;
}
// 판단을 내린 그 한 줄인지 ("ACTION: …" 처럼 판단 코드로 시작). 딱지는 이 줄에만 붙여요.
export function isDecisionLine(r: Log) {
  return r.kind === "decided" && /^\s*(\[차용\s+(ACTION|HOLD|SILENT)\]|(ACTION|HOLD|SILENT):)/.test(r.message);
}
