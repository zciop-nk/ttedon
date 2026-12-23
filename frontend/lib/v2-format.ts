/**
 * 떼돈 2.0 화면(Track B) 표시 도우미 — 금액·날짜·횟수 표기.
 * - 금액: 천 단위 콤마 + "원", tabular-nums는 CSS(.v2-num)로.
 * - 날짜: 백엔드가 보내는 KST ISO 문자열의 날짜 부분을 그대로 쓴다(시간대 변환으로 날짜가 밀리지 않게).
 */

export function formatKrw(value: number): string {
  const rounded = Math.round(value);
  const sign = rounded < 0 ? "-" : "";
  const digits = String(Math.abs(rounded)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${sign}${digits}원`;
}

export function formatDateKo(iso: string | null | undefined): string {
  if (!iso) return "";
  // UTC(Z) 타임스탬프만 서울 시간으로 바꿔 날짜를 뽑는다. +09:00 등 오프셋이 적힌 값은 날짜 부분이 이미 KST다.
  if (iso.includes("T") && /Z$/.test(iso)) {
    const d = new Date(iso);
    if (!Number.isNaN(d.getTime())) {
      const parts = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Seoul",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).format(d);
      return formatDateKo(parts);
    }
  }
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return "";
  return `${Number(m[1])}년 ${Number(m[2])}월 ${Number(m[3])}일`;
}

/** 닫히는 시각. 하루 안에 닫히면 시각까지 적는다: "12월 23일 오후 3:20" */
export function formatUntilKo(iso: string | null | undefined, now: number = Date.now()): string {
  const at = iso ? new Date(iso) : null;
  if (!at || Number.isNaN(at.getTime()) || at.getTime() - now > 24 * 60 * 60 * 1000) return formatDateKo(iso);
  return at.toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: "Asia/Seoul" });
}

/** 도장·꼬리표용 짧은 날짜: 2026-12-22 → "2026.12.22" */
export function formatDateShort(iso: string | null | undefined): string {
  const full = formatDateKo(iso);
  const m = /^(\d{4})년 (\d{1,2})월 (\d{1,2})일$/.exec(full);
  if (!m) return "";
  return `${m[1]}.${m[2].padStart(2, "0")}.${m[3].padStart(2, "0")}`;
}

/** 4.0 → "4", 2.5 → "2.5", null → "모름" */
export function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "모름";
  return String(Math.round(value * 100) / 100);
}

export function formatWeeklyUses(value: number | null | undefined): string {
  const text = formatCount(value);
  return text === "모름" ? text : `${text}회`;
}

export function dDayLabel(daysLeft: number | null | undefined): string {
  if (daysLeft === null || daysLeft === undefined || !Number.isFinite(daysLeft)) return "만료일 미확인";
  if (daysLeft < 0) return `${Math.abs(daysLeft)}일 지남`;
  if (daysLeft === 0) return "오늘 만료";
  return `D-${daysLeft}`;
}
