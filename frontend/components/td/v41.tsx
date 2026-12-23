// v4.1 브랜드 장치 부품 — 스티커 · 번호 배지 · 인장 · 종이.
// 규칙: 스티커는 화면당 1개 이하, 문서 화면(확인서·영수증·계약서)은 0개.
// 모양은 styles/tokens.v41.css의 .v41-* 프리미티브를 그대로 써요.
import type { ReactNode } from "react";

export type StickerTone = "lime" | "sun" | "coral" | "paper";

/** 화면에 한 번만 붙이는 손맛 스티커. tone: lime(기본) · sun · coral · paper */
export function Sticker({ tone = "lime", className = "", children }: { tone?: StickerTone; className?: string; children: ReactNode }) {
  return <span className={`v41-sticker ${className}`.trim()} data-tone={tone}>{children}</span>;
}

/** 섹션 번호 배지 01~05 */
export function NumBadge({ children }: { children: ReactNode }) {
  return <span className="v41-badge" aria-hidden="true">{children}</span>;
}

/** 문서 도장 — 2겹 테두리, -5°. 날짜는 글자로 렌더한다(이미지로 굽지 않음). */
export function Seal({ children, small }: { children: ReactNode; small?: ReactNode }) {
  return <span className="v41-seal" role="img" aria-label={`확인 도장: ${typeof children === "string" ? children : ""}${typeof small === "string" ? ` ${small}` : ""}`}>
    <span aria-hidden="true">{children}</span>{small && <small aria-hidden="true">{small}</small>}
  </span>;
}

/** 문서형 에디토리얼 종이 래퍼 (확인서·영수증·계약서) */
export function Paper({ children, className = "", ...rest }: { children: ReactNode; className?: string } & React.HTMLAttributes<HTMLElement>) {
  return <section className={`v41-paper ${className}`.trim()} {...rest}>{children}</section>;
}

/** 섹션 머리: [01] 제목 ........ 오른쪽 말 */
export function SecHead({ num, title, right, id }: { num?: string; title: ReactNode; right?: ReactNode; id?: string }) {
  return <div className="v41-sec-head">
    <h2 id={id}>{num && <NumBadge>{num}</NumBadge>}{title}</h2>
    {right && <span className="v41-sec-right">{right}</span>}
  </div>;
}
