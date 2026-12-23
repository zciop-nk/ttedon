"use client";
// 받은 소식 목록 (기록 탭의 '받은 소식' 필터와 /notices 가 같이 써요). 전달한 공지와 판단 결과는 /api/cases.
import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import { passTag, placeOf } from "@/lib/today";
import type { Case, Pass } from "@/lib/types";
import { State } from "./flow";
import { Dec } from "./ui";

const TYPE: Record<string, string> = { closure: "운영 종료", transfer: "양도", suspension: "휴업", rumor: "소문", other: "기타 소식" };

export function NoticeList({ cases, inTab }: { cases: Case[]; inTab?: boolean }) {
  const [passes, setPasses] = useState<Pass[]>([]);
  useEffect(() => { const abort = new AbortController(); api.passes(abort.signal).then(setPasses).catch(() => {}); return () => abort.abort(); }, []);
  if (!cases.length) return <State face="E16" title="아직 넣은 소식이 없어요" action={inTab && <Link className="btn sec" href="/notices/new">받은 소식 넣기</Link>}>가게에서 받은 문자나 공지를 넣으면 내 이용권과 맞춰 봐요.</State>;
  const rows = cases.slice().sort((a, b) => b.created_at.localeCompare(a.created_at));
  return <div className="mt-8">{rows.map((c) => { const p = passes.find((x) => x.pass_id === c.pass_id), t = c.classification?.notice_type;
    const hrefId = c.latest_case_id ?? c.case_id;
    return <Link key={c.case_id} className="ev" style={{ display: "block" }} href={`/cases/${encodeURIComponent(hrefId)}`}>
      <div className="row between"><Dec d={c.decision} /><span className="cap">{formatDate(c.created_at.slice(0, 10))}</span></div>
      <h3 className="h-md mt-8">{p ? placeOf(p) : "이용권"}{p && passTag(p, passes) && <span className="dim"> ({passTag(p, passes)})</span>}{t && <span className="dim"> · {TYPE[t] ?? "기타 소식"}</span>}</h3>
      <p className="sub">{c.classification?.evidence_quote ? `“${c.classification.evidence_quote}”` : c.summary}</p>
      <p className="cap mt-8">{c.supersedes_case_id || c.latest_case_id ? "정정·새 소식으로 갱신된 소식 · " : ""}{c.decision === "HOLD" ? "출처를 아직 확인하지 못했어요" : "직접 전달한 소식"}</p>
    </Link>; })}</div>;
}
