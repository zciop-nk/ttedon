// V3 대화 도우미. 서버(/api/agent/chat)는 읽기만 하고, 바꾸는 요청은 pending_confirmation 카드로만 돌려줘요.
// 카드를 확정하는 API는 아직 없어서, 화면은 실행하지 않고 직접 할 수 있는 화면으로만 안내해요.
const ACTION_SCREEN: { [action: string]: { href: string; label: string } } = {
  record_usage: { href: "/passes", label: "내 약속에서 직접 기록" },
  update_profile: { href: "/settings", label: "설정에서 직접 바꾸기" },
  update_preference: { href: "/settings", label: "설정에서 직접 바꾸기" },
  approve_request: { href: "/notifications", label: "요청서 직접 확인하기" },
  reject_request: { href: "/notifications", label: "요청서 직접 확인하기" },
  record_repayment: { href: "/loans", label: "빌려준 돈에서 상환 기록" },
  create_pass: { href: "/register", label: "약속 등록 화면으로" },
};

export function confirmationScreen(action: string): { href: string; label: string } | null {
  return ACTION_SCREEN[action] ?? null;
}

export const BLOCK_LABEL: { [reason: string]: string } = {
  external_send_blocked: "메일·문자 같은 외부 발송은 하지 않아요",
  payment_blocked: "결제·송금은 하지 않아요",
};

/** base64 오디오를 재생할 수 있는 data: 주소로. 없거나 형식이 이상하면 null. */
export function audioSrc(type: string | null | undefined, b64: string | null | undefined): string | null {
  if (!b64 || !type || !/^audio\/[a-z0-9.+-]+$/i.test(type) || !/^[A-Za-z0-9+/=]+$/.test(b64)) return null;
  return `data:${type};base64,${b64}`;
}
