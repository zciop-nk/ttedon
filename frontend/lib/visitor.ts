// 방문자 식별자(임의 문자열) — 공유 유입 기록(B09)·제휴 클릭(B15) 중복을 방문자 단위로 합치는 데만 쓴다.
// 개인정보(이름·전화·계정)는 담지 않고, 브라우저 저장소에 임의 값 하나만 둔다.

export type VisitorStorage = {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
};

export const VISITOR_KEY = "ttedon.visitor_id";

export function newVisitorId(random: () => number = Math.random): string {
  const head = Math.floor(random() * 1_000_000_000_000).toString(36);
  return `v-${head}-${Date.now().toString(36)}`;
}

function validVisitorId(value: string | null): string | null {
  if (!value) return null;
  return /^[A-Za-z0-9._-]{4,80}$/.test(value) ? value : null;
}

/** 저장된 방문자 식별자를 쓰거나 새로 하나 만들어 저장한다. 저장소가 없으면 "anonymous". */
export function getVisitorId(storage?: VisitorStorage | null, random?: () => number): string {
  if (!storage) return "anonymous";
  try {
    const existing = validVisitorId(storage.getItem(VISITOR_KEY));
    if (existing) return existing;
    const created = newVisitorId(random);
    storage.setItem(VISITOR_KEY, created);
    return created;
  } catch {
    return "anonymous";
  }
}

/** 브라우저 localStorage에서 방문자 식별자를 얻는다(실패·서버 렌더에서는 "anonymous"). */
export function browserVisitorId(random?: () => number): string {
  try {
    if (typeof window === "undefined" || !window.localStorage) return "anonymous";
    return getVisitorId(window.localStorage, random);
  } catch {
    return "anonymous";
  }
}
