// 맡긴 일 화면 문구·표정 (순수 함수). 상태 값은 서버(app/tasks/lifecycle.py)와 같아요.
export const GOAL_STATUS: Record<string, { label: string; tone: "forest" | "amber" | "coral" | "line"; face: string; line: string }> = {
  running: { label: "확인하는 중", tone: "forest", face: "E07", line: "지금 확인하고 있어요." },
  waiting_approval: { label: "내가 볼 차례", tone: "forest", face: "E09", line: "요청서를 준비했어요. 승인하기 전에는 아무것도 보내지 않아요." },
  waiting_external: { label: "답 기다리는 중", tone: "line", face: "E16", line: "가게·카드사 응답과 환불 입금을 기다리고 있어요." },
  partial: { label: "일부 받음", tone: "amber", face: "E19", line: "일부가 들어왔어요. 남은 금액은 끝까지 챙길게요." },
  replan_needed: { label: "계획 바꾸는 중", tone: "amber", face: "E14", line: "상황이 바뀌어 계획을 다시 세우는 중이에요." },
  retrying: { label: "다시 시도 예정", tone: "amber", face: "E14", line: "확인 도구가 잠시 실패했어요. 다음 확인 때 한 번 더 시도해요." },
  on_hold: { label: "확인 필요", tone: "coral", face: "E13", line: "확인할 자료가 부족해 멈췄어요. 요청서는 만들지 않았어요." },
  paused: { label: "멈춤", tone: "line", face: "E10", line: "멈춰 두었어요. 다시 시작하기 전까지 아무것도 하지 않아요." },
  completed: { label: "끝났어요", tone: "forest", face: "E22", line: "전액 환불을 확인했어요. 이 일은 끝났어요." },
  cancelled: { label: "취소됨", tone: "line", face: "E24", line: "맡긴 일을 취소했어요. 이제 확인하지 않아요." },
};
export const goalStatus = (s: string) => GOAL_STATUS[s] ?? GOAL_STATUS.waiting_external;

export const STEP_MARK: Record<string, { mark: string; label: string }> = {
  done: { mark: "✓", label: "완료" }, skipped: { mark: "–", label: "건너뜀" }, pending: { mark: "", label: "대기" }, running: { mark: "…", label: "실행 중" },
  waiting_approval: { mark: "!", label: "승인 대기" }, waiting_external: { mark: "…", label: "응답 대기" }, blocked: { mark: "×", label: "멈춤" },
  failed: { mark: "!", label: "실패" }, cancelled: { mark: "–", label: "취소" },
};

// 단계 이름을 사람이 하는 말로. 서버 이름(title)은 '상세 실행 기록'에만 그대로 보여요.
const STEP_TITLE: Record<string, string> = { confirm_contract: "계약서·결제·이용 기록 확인", search_evidence: "근거 조항 찾기", check_preferences: "내가 확인한 선호 반영",
  agent_review: "한 번 더 교차 확인", prepare_request: "요청서 준비", await_approval: "요청서 보고 승인하기", track_refund: "환불 날짜와 입금 챙기기",
  prepare_follow_up: "답이 없을 때 다음 요청서 준비", verify_completion: "전액 받았는지 확인" };
export const stepTitle = (s: { kind: string; title: string }) => STEP_TITLE[s.kind] ?? s.title;

export const TOOL_LABEL: Record<string, string> = {
  get_contract: "계약서", get_payments: "결제", get_usage: "이용 기록", get_preference: "선호", get_memories: "기억",
  search_rules: "근거 검색", read_source: "원문 읽기", task: "나눠 맡긴 확인",
};

/** 단계 결과에서 사람이 읽을 한 줄 (금액은 서버 값 그대로, 없으면 말하지 않음). */
export function stepSummary(kind: string, r: Record<string, unknown>): string | null {
  const won = (v: unknown) => (typeof v === "number" ? `${v.toLocaleString("ko-KR")}원` : null);
  if (kind === "confirm_contract") return [r.total_sessions ? `${r.total_sessions}회 중 ${r.remaining_sessions ?? "?"}회 남음` : null, won(r.unused_value) && `미사용 ${won(r.unused_value)}`].filter(Boolean).join(" · ") || null;
  if (kind === "search_evidence") return Array.isArray(r.citations) && r.citations.length ? `근거 ${r.citations.length}건 찾음` : null;
  if (kind === "agent_review") return r.reason === "no_model_key" ? "이번에는 하지 않았어요" : typeof r.delegations === "number" ? `확인 담당 ${r.delegations}곳이 다시 봤어요` : null;
  if (kind === "await_approval") return Array.isArray(r.mock_sent) && r.mock_sent.length ? `${r.mock_sent.length}건 모의 보낸 편지함에 저장` : null;
  if (kind === "track_refund") {
    if (r.need === "check_reply") return "업체 답변을 확인해 주세요. 답이 없다면 요청 기록을 보관하고 상담을 검토하세요.";
    if (r.need === "refund_plan") return "환불 예정일을 알려 주시면 그날까지 지켜볼게요";
    return [r.expected_refund_on && `예정일 ${String(r.expected_refund_on).replaceAll("-", ".")}`, won(r.received) && `받은 ${won(r.received)}`, won(r.remaining) && `남은 ${won(r.remaining)}`].filter(Boolean).join(" · ") || null;
  }
  return null;
}
