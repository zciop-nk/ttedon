import type { ReactNode } from "react";

/**
 * SignalBadge — 신호등 배지 (green / amber / red / neutral).
 * 색만으로 상태를 전달하지 않는다: 모양이 다른 아이콘 + 같은 뜻의 문구를 항상 함께 보여 준다.
 * - green  : ✓  양호
 * - amber  : !  확인 필요
 * - red    : ▲  위험
 * - neutral: —  정보 없음 (label을 주면 "데이터 수집 중"처럼 바꿔 쓴다)
 */
export type SignalLevel = "green" | "amber" | "red" | "neutral";

const ICON: Record<SignalLevel, ReactNode> = {
  green: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m5 12.5 4.5 4.5L19 7.5" />
    </svg>
  ),
  amber: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="8" />
      <path d="M12 8v4.6M12 16.2v.1" />
    </svg>
  ),
  red: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 4.5 20.5 19h-17z" />
      <path d="M12 10v4M12 16.6v.1" />
    </svg>
  ),
  neutral: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true">
      <path d="M7 12h10" />
    </svg>
  ),
};

export const SIGNAL_LABEL: Record<SignalLevel, string> = {
  green: "양호",
  amber: "확인 필요",
  red: "위험",
  neutral: "정보 없음",
};

export function SignalBadge({ level, label }: { level: SignalLevel; label?: string }) {
  const text = label ?? SIGNAL_LABEL[level];
  return (
    <span className={`v2-badge v2-badge--${level}`} data-level={level}>
      <span className="v2-badge__ic" aria-hidden="true">{ICON[level]}</span>
      <span className="v2-badge__tx">{text}</span>
    </span>
  );
}
