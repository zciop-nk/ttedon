// v4.1 브랜드 장치 — 도장체 워드마크 "떼돈"과 떼콩 심볼.
// 모양은 v4.1 브랜드 키트(TTEDON_V41_BRAND_COMPARE.html)의 SVG 좌표를 그대로 옮겼어요.
// 워드마크 색은 currentColor를 따라가고, 한 톨(점)만 라임색(--lime)이에요.
// lib/brand.ts의 BRAND 상수(글자 이름)는 그대로 둬요.

export function BrandWordmark({ className = "", label = "떼돈" }: { className?: string; label?: string }) {
  return (
    <svg
      className={`wm-word ${className}`.trim()}
      viewBox="0 0 132 48"
      role="img"
      aria-label={label}
      fill="none"
      stroke="currentColor"
      strokeWidth="6"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M21 11 H7.5 V31 H21" />
      <path d="M42 11 H28.5 V31 H42" />
      <path d="M45 23 H51.5" />
      <path d="M51.5 7.5 V41" />
      <path d="M61 7.5 V41" />
      <path d="M96 11 H75.5 V21.5 H96" />
      <path d="M85.5 21.5 V29" />
      <path d="M69 29 H103" />
      <path d="M75 33 V40.5 H104" />
      <circle cx="114" cy="12" r="4.5" stroke="none" className="wm-dot" />
    </svg>
  );
}

/** 떼콩 심볼 — 라임 둥근 사각 얼굴. 40×40 격자. */
export function BrandSymbol({ size = 40, className = "" }: { size?: number; className?: string }) {
  return (
    <svg className={`wm-sym ${className}`.trim()} viewBox="0 0 40 40" width={size} height={size} aria-hidden="true">
      <rect x="1.5" y="1.5" width="37" height="37" rx="11" fill="#C8EE6A" />
      <rect x="1.5" y="1.5" width="37" height="37" rx="11" fill="none" stroke="#174C40" strokeWidth="2.4" />
      <rect x="10" y="14" width="20" height="17" rx="5" fill="#8CC63F" stroke="#174C40" strokeWidth="2" />
      <circle cx="16" cy="21" r="1.8" fill="#172522" />
      <circle cx="24" cy="21" r="1.8" fill="#172522" />
      <path d="M16.5 25.5 Q20 28 23.5 25.5" fill="none" stroke="#172522" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M12 29 H28" stroke="#174C40" strokeWidth="1.8" />
    </svg>
  );
}
