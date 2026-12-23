// 브랜드 워드마크 — 떼돈 캐릭터와 "떼돈" 글자가 함께 있는 그림 한 장 (public/brand/ttedon-wordmark.webp).
// 색이 정해진 그림이라 글자색을 따라가지 않아요. 높이는 styles/v41.css의 .wm-word에서 정해요.
// 탭 아이콘은 app/icon.png · app/favicon.ico · app/apple-icon.png예요.
// lib/brand.ts의 BRAND 상수(글자 이름)는 그대로 둬요.

export function BrandWordmark({ className = "", label = "떼돈" }: { className?: string; label?: string }) {
  // eslint-disable-next-line @next/next/no-img-element
  return <img className={`wm-word ${className}`.trim()} src="/brand/ttedon-wordmark.webp" width={502} height={240} alt={label} draggable={false} />;
}
