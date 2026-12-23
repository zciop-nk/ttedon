// 내 약속 한 줄 (이용권 · 빌려준 돈). 이용권은 /api/passes, 빌려준 돈은 /api/loans 값 그대로 그려요.
import Link from "next/link";
import type { LoanView } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import { loanProgress } from "@/lib/money-progress";
import { passTag, placeOf } from "@/lib/today";
import type { Pass } from "@/lib/types";
import { MoneyProgress, UsageProgress } from "./progress";
import { Chip } from "./ui";

export function daysUntil(iso?: string | null) {
  if (!iso) return null;
  const today = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Seoul" }));
  today.setHours(0, 0, 0, 0);
  return Math.round((new Date(`${iso}T00:00:00`).getTime() - today.getTime()) / 86400000);
}
export const dLabel = (d: number | null) => d == null ? "기한 미확인" : d > 0 ? `D-${d}` : d === 0 ? "오늘" : `${-d}일 지남`;
/** 원 단위 금액. */
export const won = (n?: number | null) => n == null ? "확인 필요" : `${n.toLocaleString("ko-KR")}원`;

export function PassCard({ p, alert, all = [] }: { p: Pass; alert?: "closure" | "hold"; all?: Pass[] }) {
  const tag = passTag(p, all);
  const total = p.contract.total_sessions, used = p.usage.used_sessions ?? null;
  const left = total != null && used != null ? total - used : null;
  const inst = p.payment.installment;
  const instLeft = inst ? inst.months - inst.paid_count : 0;
  const d = daysUntil(p.contract.expires_on);
  return <Link className="card press prow" href={`/passes/${encodeURIComponent(p.pass_id)}`}>
    <div className="top"><span className="nm">{placeOf(p)}{tag && <small className="tag">{tag}</small>}</span>
      {alert === "closure" ? <Chip tone="coral">운영 종료</Chip> : alert === "hold" ? <Chip tone="amber">아직 확인 중</Chip> : left === 0 ? <Chip tone="line">다 씀</Chip> : <Chip tone="forest">이용 중</Chip>}</div>
    <b className="fig num">{left != null ? <>{left}회 <small>남음</small></> : <small>남은 횟수 확인 필요</small>}</b>
    <UsageProgress used={used} total={total} right={d != null ? `만료 ${dLabel(d)}` : inst && instLeft ? `남은 할부 ${instLeft}회` : p.contract.product_name} />
  </Link>;
}

export function LoanCard({ v }: { v: LoanView }) {
  const L = v.loan, d = daysUntil(L.due_on), done = L.status === "completed";
  return <Link className="card press prow" href={`/loans/${encodeURIComponent(L.loan_id)}`}>
    <div className="top"><span className="nm">{L.counterparty_ref}에게 {L.role === "lender" ? "빌려준" : "빌린"} 돈{v.relation_label && <> <Chip tone="line">{v.relation_label}</Chip></>}</span>
      {done ? <Chip tone="forest">완료</Chip> : L.status === "pending_review" ? <Chip tone="amber">내용 확인 필요</Chip>
        : <Chip tone={d != null && d <= 7 ? "coral" : "line"}>{d != null && d >= 0 && L.due_on ? `${formatDate(L.due_on)} · ${dLabel(d)}` : dLabel(d)}</Chip>}</div>
    <b className="fig num">{done ? <>{won(L.principal)} <small>모두 {L.role === "lender" ? "받음" : "갚음"}</small></> : <>{won(v.balance)} <small>남음</small></>}</b>
    <MoneyProgress p={loanProgress(v)} label={`${L.counterparty_ref} 상환`} got={L.role === "lender" ? "받음" : "갚음"} base="원금" compact />
  </Link>;
}
