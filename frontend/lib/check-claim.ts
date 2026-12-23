/**
 * 로그인하고 돌아와서 점검 저장을 이어 하기 위한 표시.
 * 로그인 뒤 돌아오는 주소는 서버 설정(AUTH_SUCCESS_REDIRECT) 하나로 정해져 있어, 어떤 점검을 저장하려 했는지는
 * 이 탭의 sessionStorage에만 잠깐 적어 둔다. 점검 번호와 시각만 적고 점검 내용은 적지 않는다.
 */
export const PENDING_CLAIM_KEY = "ttedon.check.pending-claim";
/** 비회원 점검의 기본 보관 시간(30분)과 같다. 지나면 서버에도 점검이 없다. */
export const PENDING_CLAIM_TTL_MS = 30 * 60 * 1000;

type Storage = Pick<globalThis.Storage, "getItem" | "setItem" | "removeItem">;

function tabStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.sessionStorage;
  } catch {
    return null; // 저장소를 막아 둔 브라우저
  }
}

/** 적어 두었으면 true. false면 로그인 뒤 자동으로 이어지지 않는다고 알려야 한다. */
export function rememberPendingClaim(checkId: string, now = Date.now(), storage = tabStorage()): boolean {
  try {
    if (!storage) return false;
    storage.setItem(PENDING_CLAIM_KEY, JSON.stringify({ check_id: checkId, at: now }));
    return true;
  } catch {
    return false;
  }
}

export function readPendingClaim(now = Date.now(), storage = tabStorage()): string | null {
  try {
    const raw = storage?.getItem(PENDING_CLAIM_KEY);
    if (!raw) return null;
    const v = JSON.parse(raw) as { check_id?: unknown; at?: unknown } | null;
    if (typeof v?.check_id === "string" && v.check_id && typeof v.at === "number" && now >= v.at && now - v.at < PENDING_CLAIM_TTL_MS) {
      return v.check_id;
    }
  } catch {
    // 읽을 수 없는 값은 아래에서 지운다
  }
  clearPendingClaim(storage);
  return null;
}

export function clearPendingClaim(storage = tabStorage()): void {
  try {
    storage?.removeItem(PENDING_CLAIM_KEY);
  } catch {
    // 지우지 못해도 시간이 지나면 쓰지 않는다
  }
}

export const checkHref = (checkId: string) => `/check?check_id=${encodeURIComponent(checkId)}`;
