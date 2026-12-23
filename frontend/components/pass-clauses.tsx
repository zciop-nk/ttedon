"use client";
// 01-04 계약 조항 쪽 번호 보존 · 원문 대조. GET /api/passes/{id}/clauses · /clauses/verify.
// 쪽을 알 수 없으면 지어내지 않고 "쪽 미상"으로 보여 준다.
import { useEffect, useState } from "react";
import { EvidenceCard, Fold } from "@/components/td/flow";
import { p0b } from "@/lib/api";

type Row = { clause_id: string; title: string; text: string; page: number | null; page_known: boolean; quote_verified?: boolean | null; bbox?: number[] | null };

export function PassClauses({ passId }: { passId: string }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [pageCount, setPageCount] = useState<number | null | undefined>(null);
  const [source, setSource] = useState<string>("");
  useEffect(() => {
    const ac = new AbortController();
    p0b.clauseVerify(passId, ac.signal).then((r) => setRows(r.clauses)).catch(() => setRows([]));
    p0b.clauses(passId, ac.signal).then((r) => { setPageCount(r.page_count); setSource(r.page_source); }).catch(() => {});
    return () => ac.abort();
  }, [passId]);
  if (!rows.length) return null;
  return <Fold title={`계약 조항 ${rows.length}개`} sub="원문과 위치">
    <p className="cap">{pageCount ? `${pageCount}쪽 문서 · ` : ""}{source === "none" ? "쪽 정보 없음(원문만 보존)" : `쪽 구분 ${source}`} · 원문과 같은지도 확인했어요</p>
    {rows.map((c) => <EvidenceCard key={c.clause_id} source={c.title} quote={c.text}
      where={`${c.page_known && c.page != null ? `${c.page}쪽` : "쪽 미상"} · ${c.quote_verified === true ? "원문 일치" : c.quote_verified === false ? "원문과 다름" : "비교할 원문 없음"}`} />)}
  </Fold>;
}
