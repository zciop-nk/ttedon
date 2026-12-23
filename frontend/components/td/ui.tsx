// v1.5 화면 조각들. 프로토타입 HTML의 hdr · chip · dec · secT · kv · li · guard 도우미를 React로 옮겼어요.
import Link from "next/link";
import type { ReactNode } from "react";
import { TdIcon } from "./icon";

export const FACE: Record<string, [string, string]> = {
  E01: ["출동", "첫 만남 · 시작"], E02: ["윙크", "도발 · 유머"], E03: ["신남", "첫 결실 · 저장 후"], E04: ["미소", "이해했어요"],
  E05: ["수줍음", "칭찬"], E06: ["궁금", "자료 선택"], E07: ["집중", "읽는 중 · 대조"], E08: ["놀람", "반전 발견"],
  E09: ["고민", "비교 중"], E10: ["느긋", "여유 · 빈 상태"], E11: ["낮잠", "조용한 홈 · SILENT"], E12: ["탐색", "검색 · 돋보기"],
  E13: ["걱정", "보안 · 안내"], E14: ["갸웃", "다시 확인"], E15: ["인사", "마무리 · 이름"], E16: ["대기", "응답 대기"],
  E17: ["결심", "검토 시작 · 진지"], E18: ["반전", "브랜드 돌파"], E19: ["안도", "복구 성공"], E20: ["감사", "관심사"],
  E21: ["반짝", "첫 발견"], E22: ["환호", "약속 완료"], E23: ["경례", "설정 완료"], E24: ["배웅", "종료"],
};

/** 상황 → 표정. 화면은 표정 번호 대신 상황 이름을 써요. 새 원화가 오면 이 표와 아래 artwork 표만 바꾸면 돼요. */
export const SCENE = {
  greet: "E15", hello: "E01", listen: "E06", think: "E07", speak: "E04", work: "E07", news: "E08", check: "E14",
  done: "E22", ready: "E23", empty: "E10", calm: "E11", wait: "E16", error: "E13", recover: "E19", bye: "E24", search: "E12",
} as const;
/** 에이전트 상태 → 표정 (lib/chat-cards AgentMood). 새 원화는 여기 번호나 artwork 파일만 바꾸면 모든 화면에 반영돼요. */
export const MOOD: Record<string, string> = { wait: SCENE.wait, listen: SCENE.listen, think: SCENE.think, speak: SCENE.speak, check: SCENE.check, hold: SCENE.error, result: "E02", done: SCENE.done, empty: SCENE.empty, error: SCENE.check };
// 새 원화는 이 표에서만 교체한다. 미등록 파일은 기존 표정을 유지한다.
const artwork: Partial<Record<string, string>> = {};
export function Face({ k, className = "", alt = "" }: { k: string; className?: string; alt?: string }) {
  // 캐릭터는 장식이라 대부분 alt 없이 숨깁니다.
  // eslint-disable-next-line @next/next/no-img-element
  return <img className={`ch ${className}`} src={artwork[k] ?? `/characters/${FACE[k] ? k : "E04"}.webp`} alt={alt} aria-hidden={alt ? undefined : true} draggable={false} />;
}

export function Peek({ k, pos = "tr" }: { k: string; pos?: "tr" | "tl" | "r-mid" }) {
  return <span className={`peek ${pos}`} aria-hidden="true"><Face k={k} /></span>;
}

export type ChipTone = "" | "forest" | "coral" | "amber" | "ink" | "line" | "red";
export function Chip({ tone = "", sm, children }: { tone?: ChipTone; sm?: boolean; children: ReactNode }) {
  return <span className={`chip ${tone} ${sm ? "sm" : ""}`}>{children}</span>;
}
// 판단 딱지. 화면에는 개발용 코드(ACTION 등) 대신 처리 기록 거르기와 같은 말로 보여요.
export const DEC_SHORT = { ACTION: "확인할 일", HOLD: "아직 확인 중", SILENT: "별일 없음" } as const;
export function Dec({ d }: { d: "ACTION" | "HOLD" | "SILENT" }) {
  return <span className={`dec ${d}`} data-decision={d}>{DEC_SHORT[d] ?? d}</span>;
}

export function Hdr({ face, eyebrow, title, sub, sm }: { face: string; eyebrow?: string; title: ReactNode; sub?: ReactNode; sm?: boolean }) {
  return <div className={`hdr ${sm ? "sm" : ""}`}>
    <div className="tx">{eyebrow && <p className="eyebrow">{eyebrow}</p>}<h2 className="h-xl">{title}</h2>{sub && <p className="sub">{sub}</p>}</div>
    <span className="hdr-m bob" aria-hidden="true"><Face k={face} /></span>
  </div>;
}

export function SecT({ title, more, href }: { title: string; more?: string; href?: string }) {
  return <div className="sec-t"><h2>{title}</h2>{more && href && <Link className="more" href={href}>{more}<TdIcon name="right" /></Link>}</div>;
}

export function Kv({ k, v, icon, small }: { k: string; v: ReactNode; icon?: string; small?: ReactNode }) {
  return <div className="kv"><span className="k">{icon && <TdIcon name={icon} />}{k}</span><span className="v num">{v}{small && <small>{small}</small>}</span></div>;
}

export function Li({ icon, title, sub, href, onClick, end, tone = "" }: { icon: string; title: ReactNode; sub?: ReactNode; href?: string; onClick?: () => void; end?: ReactNode; tone?: "" | "coral" | "amber" | "gray" }) {
  const inner = <><span className={`ico ${tone}`}><TdIcon name={icon} /></span><span className="tx"><b>{title}</b>{sub && <span>{sub}</span>}</span><span className="end">{end}<TdIcon name="right" /></span></>;
  return href ? <Link className="li" href={href}>{inner}</Link> : <button type="button" className="li" onClick={onClick}>{inner}</button>;
}

export function Guard({ children, icon = "shield", tone = "" }: { children: ReactNode; icon?: string; tone?: "" | "amber" | "coral" }) {
  return <div className={`guard ${tone}`}><TdIcon name={icon} /><div>{children}</div></div>;
}

export function Bar({ ratio }: { ratio: number }) {
  return <div className="bar"><i style={{ width: `${Math.max(0, Math.min(1, ratio)) * 100}%` }} /></div>;
}

export const man = (won?: number | null) => won == null ? "미확인" : won >= 10000 && won % 10000 === 0 ? `${(won / 10000).toLocaleString("ko-KR")}만 원` : `${won.toLocaleString("ko-KR")}원`;
