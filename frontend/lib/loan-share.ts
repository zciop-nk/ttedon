/**
 * 차용 상대방 확인 링크 (UI-06, F05-04·F05-06).
 * 상대방 화면은 계정도 세션도 없이 토큰만으로 열려요. 그래서 상대방 호출에는 쿠키를 싣지 않고 세션도 만들지 않아요.
 * 만든 사람 쪽 호출(만들기·목록·닫기·날짜 바꾸기)은 기존 세션을 그대로 써요.
 */
import { API_BASE, ApiError, request, type LoanCase, type LoanView } from "./api.ts";

export type ShareAction = "confirm" | "request_change";
export type ShareResponse = {
  action: ShareAction; message: string | null; proposed_due_on: string | null; responded_at: string;
  state_sync?: { status?: string; case_id?: string | null; terms_version?: number; repayment_version?: number };
};
export type OwnerShare = {
  token: string; loan_id: string; status: "active" | "responded" | "cancelled" | "expired";
  created_at: string; expires_at: string; views: number; response: ShareResponse | null;
};
export type PublicShare = {
  token: string; status: string; expires_at: string; already_responded: boolean;
  loan: { role: "lender" | "borrower"; principal: number | null; balance: number | null; interest_kind?: string; interest_total?: number | null; interest_remaining?: number | null; due_on: string | null; repayment_version: number };
  message: { title?: string; body?: string }; response: ShareResponse | null; disclaimer: string;
};
export type RespondBody = { action: ShareAction; message?: string; proposed_due_on?: string; idempotency_key: string };

const enc = encodeURIComponent;
export const sharePath = (token: string) => `/r/loan/${enc(token)}`;

/** 상대방용. 쿠키를 보내지 않고, 401이어도 만든 사람 세션 안내를 띄우지 않아요. */
async function publicCall<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { ...init, credentials: "omit", cache: "no-store", referrerPolicy: "no-referrer",
    headers: init.body ? { "Content-Type": "application/json" } : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

export const loanShare = {
  list: (loanId: string, signal?: AbortSignal) => request<{ items: OwnerShare[] }>(`/api/share/loan/links?loan_id=${enc(loanId)}`, { signal }).then((r) => r.items),
  create: (loanId: string, hours: number) => request<{ token: string }>("/api/share/loan", { method: "POST", body: JSON.stringify({ loan_id: loanId, expires_in_hours: hours }) }),
  close: (token: string) => request<unknown>(`/api/share/loan/${enc(token)}/cancel`, { method: "POST" }),
  /** 상대가 제안한 날짜를 내가 받아들일 때만 불러요. 화면이 본 약속 버전을 함께 보내 그새 바뀐 약속을 덮어쓰지 않아요. */
  acceptDate: (loanId: string, dueOn: string, termsVersion: number) =>
    request<LoanView>(`/api/loans/${enc(loanId)}/terms`, { method: "PATCH", body: JSON.stringify({ expected_terms_version: termsVersion, due_on: dueOn }) }),
  view: (token: string, signal?: AbortSignal) => publicCall<PublicShare>(`/api/share/loan/${enc(token)}`, { signal }),
  respond: (token: string, body: RespondBody) =>
    publicCall<{ duplicate: boolean; share: PublicShare }>(`/api/share/loan/${enc(token)}/respond`, { method: "POST", body: JSON.stringify(body) }),
};

export type LinkState = "open" | "answered" | "closed" | "expired";
/** 서버 목록은 시간이 지나도 active로 남아서, 만료는 화면에서 만료 시각으로 가려요. */
export function linkState(s: Pick<OwnerShare, "status" | "expires_at">, now = Date.now()): LinkState {
  if (s.status === "responded") return "answered";
  if (s.status === "cancelled") return "closed";
  return s.status === "expired" || Date.parse(s.expires_at) <= now ? "expired" : "open";
}

/**
 * 지금 상환 기록을 누가 확인했는지. 상대가 링크로 한 확인도 같은 '확인' 사건으로 남으므로,
 * 링크 응답의 사건 번호를 빼고 남은 것만 내 확인으로 세요.
 */
export function whoConfirmed(cases: LoanCase[] | undefined, shares: OwnerShare[], repaymentVersion: number) {
  const synced = shares.filter((s) => s.response?.state_sync?.status === "synced_confirmation");
  const viaLink = new Set(shares.map((s) => s.response?.state_sync?.case_id).filter(Boolean));
  const newest = cases?.find((c) => !viaLink.has(c.case.case_id));
  return {
    mine: newest?.meta.kind === "confirmation" && !newest.meta.invalidated,
    theirs: synced.some((s) => s.response!.action === "confirm" && s.response!.state_sync!.repayment_version === repaymentVersion),
  };
}

/** 제안받은 날짜를 지금 약속에 바로 옮겨도 되는지. 제안 뒤에 약속이 바뀌었으면 옮기지 않아요. */
export function proposalState(r: ShareResponse | null, loan: { due_on: string | null; terms_version: number }): "none" | "ready" | "applied" | "outdated" {
  if (!r?.proposed_due_on) return "none";
  if (r.proposed_due_on === loan.due_on) return "applied";
  return r.state_sync?.terms_version === loan.terms_version ? "ready" : "outdated";
}

/** 상대방 화면의 오류 문구. retry=false면 다시 눌러도 같은 결과라 버튼을 보이지 않아요. */
export function shareError(e: unknown): { title: string; detail: string; retry: boolean } {
  const code = e instanceof ApiError ? e.data.error : undefined;
  const ask = "링크를 보낸 분에게 새 링크를 부탁해 주세요.";
  if (code === "share_expired") return { title: "링크 기간이 끝났어요", detail: ask, retry: false };
  if (code === "share_cancelled") return { title: "보낸 분이 닫은 링크예요", detail: ask, retry: false };
  if (code === "share_not_found") return { title: "링크를 찾을 수 없어요", detail: "주소가 잘리지 않았는지 확인해 주세요.", retry: false };
  if (code === "stale") return { title: "그새 약속 내용이 바뀌었어요", detail: `답은 저장되지 않았어요. ${ask}`, retry: false };
  if (code === "loan_not_active") return { title: "이미 끝난 약속이에요", detail: "이 링크로는 더 답할 수 없어요.", retry: false };
  if (code === "share_owner_unavailable") return { title: "답을 전할 수 없어요", detail: `보낸 분의 이용 기간이 끝났어요. ${ask}`, retry: false };
  if (code === "already_responded") return { title: "이미 답한 링크예요", detail: `답을 바꾸려면 ${ask}`, retry: false };
  if (e instanceof ApiError && e.status === 422) return { title: "적은 내용을 확인해 주세요", detail: "바꾸고 싶은 날짜나 하고 싶은 말을 적어 주세요.", retry: true };
  return { title: "연결하지 못했어요", detail: "잠시 후 다시 시도해 주세요.", retry: true };
}
