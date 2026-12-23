"use client";
// 공통 부품 2~9: 오늘 할 일 · 근거 · 진행 순서 · 계획 비교 · 승인 시트 · 빈/오류 상태.
// 화면마다 새로 그리지 않고 여기 있는 것만 써요. 규칙: docs/design/design-system.md
import Link from "next/link";
import type { ReactNode } from "react";
import { Sheet } from "@/components/ui";
import { TdIcon } from "./icon";
import { Chip, Face, type ChipTone } from "./ui";
import { Sticker, type StickerTone } from "./v41";

/** 화면 머리말: 상태 한 단어 → 결론 한 문장 → 보탤 말. */
export function Lead({ face, who, chip, tone = "", title, children }: { face?: string; who?: ReactNode; chip?: ReactNode; tone?: ChipTone; title: ReactNode; children?: ReactNode }) {
  return <div className="lead">
    <div>{who && <div className="who">{who}</div>}{chip && <Chip tone={tone}>{chip}</Chip>}<h2>{title}</h2>{children && <p>{children}</p>}</div>
    {face && <span className="fc"><Face k={face} /></span>}
  </div>;
}

/** TodayAction · NextAction: v4.1 히어로 한 가지 카드 — 스티커(화면당 1개) · 큰 제목 · 캐릭터 · 주행동 하나. */
export function TodayAction({ tone, chip, title, amount, reason, face, sticker, stickerTone = "lime", children }: { tone: ChipTone; chip: string; title: string; amount?: string; reason: ReactNode; face?: string; sticker?: string; stickerTone?: StickerTone; children: ReactNode }) {
  return <section className={`today${sticker ? " has-sticker" : ""}${amount ? " has-amount" : ""}`} aria-label="먼저 할 일">
    <div className="hd"><div><Chip tone={tone}>{chip}</Chip><h3>{title}</h3>{amount && <strong className="amt num">{amount}</strong>}<p>{reason}</p></div>{face && <span className="fc"><Face k={face} /></span>}</div>
    {children}
    {sticker && <Sticker tone={stickerTone} className="hero-sticker">{sticker}</Sticker>}
  </section>;
}

export function RowLink({ href, onClick, title, sub, end, chip, tone = "" }: { href?: string; onClick?: () => void; title: ReactNode; sub?: ReactNode; end?: ReactNode; chip?: string; tone?: ChipTone }) {
  const inner = <>{chip && <Chip tone={tone}>{chip}</Chip>}<span className="t"><b>{title}</b>{sub && <span>{sub}</span>}</span>{end && <span className="e">{end}</span>}<TdIcon name="right" /></>;
  return href ? <Link className="rowlink" href={href}>{inner}</Link> : <button type="button" className="rowlink" onClick={onClick}>{inner}</button>;
}

/** 접어 두는 묶음. 기능을 숨기지 않고, 제목과 요약을 보고 펼치게 해요. */
export function Fold({ title, sub, open, children, id }: { title: ReactNode; sub?: ReactNode; open?: boolean; children: ReactNode; id?: string }) {
  return <details className="fold" open={open} id={id}><summary><span className="t">{title}{sub && <small>{sub}</small>}</span></summary><div className="in">{children}</div></details>;
}

/** 회색 띠. 카드 대신 배경 한 겹으로 묶어요. */
export function Band({ title, more, href, children, label }: { title?: string; more?: string; href?: string; children: ReactNode; label?: string }) {
  return <section className="band" aria-label={label ?? title}>
    {title && <div className="band-h"><span>{title}</span>{more && href && <Link className="link" href={href}>{more}</Link>}</div>}
    {children}
  </section>;
}

export type StepState = "done" | "mine" | "running" | "wait" | "next" | "fail" | "skip";
const MARK: Record<StepState, [string, string]> = { done: ["✓", "끝남"], mine: ["", "내가 할 일"], running: ["", "진행 중"], wait: ["", "기다리는 중"], next: ["", "다음"], fail: ["!", "실패"], skip: ["–", "건너뜀"] };
export type FlowStep = { key: string; state: StepState; title: ReactNode; detail?: ReactNode };
/** TaskTimeline: 끝낸 일 / 내가 할 일 / 기다리는 일 / 다음 일. 실패와 건너뜀을 성공처럼 보이게 하지 않아요. */
export function TaskTimeline({ groups }: { groups: { title: string; steps: FlowStep[] }[] }) {
  return <div className="tt">{groups.filter((g) => g.steps.length).map((g) => <section key={g.title}><h2>{g.title}</h2>
    <ol>{g.steps.map((s) => <li key={s.key} className={s.state}><i className="m" aria-hidden="true" style={{ fontStyle: "normal" }}>{MARK[s.state][0]}</i>
      <b>{s.title}<span className="sr"> ({MARK[s.state][1]})</span></b>{s.detail && <span className="d">{s.detail}</span>}</li>)}</ol></section>)}</div>;
}

export function PlanDiff({ was, now, why }: { was: ReactNode; now: ReactNode; why?: ReactNode }) {
  // 할 일은 그대로고 날짜만 바뀌었으면 같은 줄을 두 번 보여 주지 않고 바뀐 이유만 말해요.
  if (was === now) return <div className="diff"><div>{why && <><small>바뀐 것</small><b>{why}</b></>}</div><div><small>남은 일</small>{now}</div></div>;
  return <div className="diff"><div><small>전</small><span className="was">{was}</span></div><div><small>후</small><span className="now">{now}</span></div>{why && <div><small>바꾼 이유</small>{why}</div>}</div>;
}

/** EvidenceCard: 출처·위치 → 원문. */
export function EvidenceCard({ source, where, quote, status, children }: { source: ReactNode; where?: ReactNode; quote?: string; status?: ReactNode; children?: ReactNode }) {
  return <article className="ev"><div className="src"><b>{source}</b>{where && <span>{where}</span>}{status}</div>{quote && <blockquote>{quote}</blockquote>}{children}</article>;
}

/** 이게 있으면 다시 판단해요 */
export function Needs({ items }: { items: string[] }) {
  return <ul className="needs">{items.map((x) => <li key={x}>{x}</li>)}</ul>;
}

/** Empty · Error: 다음에 할 수 있는 일을 꼭 하나 붙여요. */
export function State({ face = "E11", title, children, action, alert }: { face?: string; title: string; children?: ReactNode; action?: ReactNode; alert?: boolean }) {
  return <section className="state" role={alert ? "alert" : undefined}><Face k={face} /><h2>{title}</h2>{children && <p>{children}</p>}{action && <div style={{ width: "100%", marginTop: 20 }}>{action}</div>}</section>;
}

/** ApprovalSheet: 본문·금액·근거·버전과 '실제로 보내지 않아요'를 한 장에서 확인해요. */
export function ApprovalSheet({ open, onClose, title, rows, note, busy, error, children, footer }: {
  open: boolean; onClose: () => void; title: string; rows: [string, ReactNode][]; note: ReactNode; busy?: boolean; error?: ReactNode; children?: ReactNode; footer: ReactNode }) {
  return <Sheet open={open} title={title} onClose={() => { if (!busy) onClose(); }} footer={footer}>
    <div className="td">{rows.map(([k, v]) => <div className="kv" key={k}><span className="k">{k}</span><span className="v num">{v}</span></div>)}
      {children}<div className="guard mt-12"><div>{note}</div></div>{error}</div>
  </Sheet>;
}
