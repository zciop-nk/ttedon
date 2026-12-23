// N04 판단 변경 조건: 보류·침묵 사유마다 "무엇이 확인되면 판단이 바뀌는지" 한 가지를 보여 준다.
// 법적 권리를 단정하지 않고, 확인할 사실만 말한다. 사유 코드는 backend ReasonCode 그대로.
export const CHANGE_CONDITION: Record<string, string> = {
  missing_notice_source: "센터 공식 앱·홈페이지·문자 원문처럼 출처가 확인되는 공지가 오면 다시 판단해요.",
  missing_contract_info: "계약서의 금액·총 횟수·사용 횟수가 확인되면 다시 판단해요.",
  classification_uncertain: "폐업·휴업·승계 중 무엇인지 분명한 공지가 오면 다시 판단해요.",
  branch_unclear: "어느 지점 공지인지 확인되면 다시 판단해요.",
  status_conflict: "사업자 상태와 공지 내용이 서로 맞는지 확인되면 다시 판단해요.",
  citation_not_verified: "계약 내용과 관련 법이 확인되면 요청서를 준비해요.",
  impact_unknown: "이 공지가 내 이용권에 실제로 영향을 주는지 확인되면 다시 판단해요.",
  evidence_conflict: "서로 다른 근거 중 어느 쪽이 맞는지 확인되면 다시 판단해요.",
  event_order_uncertain: "어느 소식이 더 나중인지 시각이 확인되면 다시 판단해요.",
  agreement_unconfirmed: "약속 조건을 직접 확인해 주시면 다시 판단해요.",
  execution_failed: "확인 중 오류가 났어요. 다시 확인하면 처음부터 다시 판단해요.",
  status_closed_no_notice: "센터 공지나 환불 안내가 확인되면 요청서를 준비해요.",
  no_remaining_sessions: "남은 횟수가 있다고 확인되면 다시 판단해요.",
  short_suspension_no_impact: "휴업이 길어지거나 이용 기한이 줄면 다시 판단해요.",
  other_branch: "내 지점 공지가 오면 다시 판단해요.",
  duplicate_notice: "같은 공지라 새 할 일을 만들지 않았어요. 내용이 다른 공지가 오면 다시 판단해요.",
  semantic_duplicate: "같은 사실이라 새 할 일을 만들지 않았어요. 새 사실이 오면 다시 판단해요.",
  newer_notice_exists: "더 최신 공지 기준으로 판단해요.",
  no_impact: "내 이용권에 영향이 생기면 다시 판단해요.",
};

export function changeConditions(reasons: string[] | undefined): string[] {
  return [...new Set((reasons ?? []).map((r) => CHANGE_CONDITION[r]).filter((x): x is string => !!x))];
}
