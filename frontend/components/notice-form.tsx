"use client";
import { passTag, placeOf } from "@/lib/today";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Banner, Button, Dropdown, TextArea } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { NOTICE_SOURCE_OPTIONS, noticeSourcePayload, type NoticeSourceChoice } from "@/lib/notice";
import type { Pass } from "@/lib/types";
export function NoticeForm({ correctsNoticeId, passId }: { correctsNoticeId?: string; passId?: string }) {
  const router = useRouter();
  const [passes, setPasses] = useState<Pass[]>([]);
  const [selected, setSelected] = useState(passId || "");
  const [body, setBody] = useState("");
  const [source, setSource] = useState<NoticeSourceChoice | "">("");
  const [error, setError] = useState("");
  const [sendError, setSendError] = useState("");
  const [pending, setPending] = useState(false);
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const lock = useRef(false);
  // 보낸 뒤 사건 화면으로 갔다가 '자료 추가하기'로 돌아오면 Next가 이전 상태를 그대로 살려
  // 버튼이 '전달하고 있어요…'로 멈춰 있었다. 화면을 떠날 때 보내기 상태를 풀어 둔다.
  useEffect(() => () => { lock.current = false; setPending(false); }, []);
  useEffect(() => { const abort = new AbortController();
    api.passes(abort.signal).then((items) => { setPasses(items); setSelected((old) => old || items[0]?.pass_id || ""); })
      .catch((e) => { if (!abort.signal.aborted) setError(errorMessage(e)); })
      .finally(() => { if (!abort.signal.aborted) setLoading(false); }); return () => abort.abort();
  }, [retry]);
  async function submit() {
    if (lock.current || !body.trim() || !selected || !source) return;
    lock.current = true; setPending(true); setSendError("");
    try { const trust = noticeSourcePayload(source).source_trust; const result = await api.notice(selected, body.trim(), correctsNoticeId, trust); router.push(`/cases/${encodeURIComponent(result.case_id)}`); }
    catch (e) { setSendError(errorMessage(e)); lock.current = false; setPending(false); }
  }
  return <section className="product-section" aria-label={correctsNoticeId ? "정정 공지 전달" : "공지 전달"}>
    {error && <Banner title={error}><Button variant="text" onClick={() => { setError(""); setLoading(true); setRetry((n) => n + 1); }}>이용권 다시 불러오기</Button></Banner>}
    {loading ? <p role="status">이용권을 불러오고 있어요.</p> : passes.length ? <>
      <Dropdown label="확인할 이용권" value={selected} onChange={setSelected} options={passes.filter((p) => !passId || p.pass_id === passId).map((p) => ({ value: p.pass_id, label: placeOf(p), description: [passTag(p, passes), p.contract.product_name].filter(Boolean).join(" · ") }))} />
      <div className="product-section"><TextArea label={correctsNoticeId ? "정정 공지 원문" : "받은 공지 원문"} placeholder="센터에서 받은 공지를 그대로 붙여 넣어 주세요." value={body} onChange={(e) => setBody(e.target.value)} disabled={pending} maxLength={10000} /></div>
      <Dropdown label="어디서 받은 공지인가요?" value={source} disabled={pending} onChange={(v) => setSource(v as NoticeSourceChoice | "")}
        options={[{ value: "", label: "출처를 선택해 주세요" }, ...NOTICE_SOURCE_OPTIONS.map((o) => ({ value: o.value, label: o.label, description: o.description }))]} />
      <p className="notice-hint" style={{ margin: "8px 4px 0", textAlign: "left" }}>모르면 ‘잘 모르겠어요’를 골라 주세요. 사실인지 확인한 뒤에 할 일로 넘겨요.</p>
      {/* 두 버튼이 붙어 보이지 않게 세로로 나누고, 연습용 버튼도 버튼 모양(테두리)으로 보여요. */}
      {sendError && <p className="td-err" role="alert">{sendError} 적은 내용은 그대로 있어요.</p>}
      <div className="notice-actions">
        {!correctsNoticeId && <Button variant="outline" size="sm" disabled={pending || !!body} onClick={() => setBody("A필라테스 연남점은 12월 15일부로 운영을 종료합니다.")}>가상 공지로 해 보기</Button>}
        <Button block onClick={submit} disabled={pending || !selected || !source || !body.trim()}>{pending ? "공지를 전달하고 있어요…" : correctsNoticeId ? "정정 공지 확인하기" : "내 이용권과 맞춰 보기"}</Button>
        {!pending && !body.trim() && <p className="notice-hint">공지를 넣으면 내 이용권과 맞춰 볼 수 있어요.</p>}
      </div>
    </> : <p>등록된 이용권이 없어요. 약속이 등록되면 소식을 확인할 수 있어요.</p>}
  </section>;
}
