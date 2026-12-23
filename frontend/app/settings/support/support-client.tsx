"use client";
/**
 * /settings/support — 고객 문의 (UI06-09, v4.1).
 * POST/GET /api/support/tickets. 접수 번호·상태·답변은 서버 값만 보여 준다. 자주 묻는 질문은 제품 계약 그대로 적는다.
 */
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { ProductShell } from "@/components/product-shell";
import { Lead } from "@/components/td/flow";
import { Guard, SCENE } from "@/components/td/ui";
import { Sticker } from "@/components/td/v41";
import { useMarketAction, useMarketData } from "@/components/market/market-parts";
import { v2Api, type SupportTicket, type SupportTicketInput } from "@/lib/v2-api";
import { formatDateKo } from "@/lib/v2-format";

const FAQS = [
  { q: "점검 결과는 법률 자문인가요?", a: "아니요. 계약서 문구를 정해진 기준으로 대조하는 사전 점검이에요. 실제 양도 가능 여부·수수료·명의 변경은 센터의 최신 약관과 확인에 따라요." },
  { q: "요청서가 실제로 보내지나요?", a: "아니요. 지금은 승인한 요청서를 모의 보낸 편지함에 저장만 해요. 승인하기 전에는 아무것도 보내지 않아요." },
  { q: "내 이름·연락처는 어떻게 다뤄요?", a: "이름·연락처·계좌·결제번호는 보내기 전과 저장 전에 가려요. 점검 원문 전체는 저장하지 않아요. 자세한 내용은 개인정보처리방침에서 볼 수 있어요." },
  { q: "결제·환불 문의는 어떻게 하나요?", a: "설정의 ‘결제 내역’에서 기록된 결제 상태를 확인할 수 있어요. 결제가 연결되기 전에는 어떤 금액도 청구되지 않아요." },
  { q: "계정과 기록을 지우려면?", a: "설정 > 계정에서 ‘내 데이터 모두 지우기’ 또는 ‘계정 삭제’를 할 수 있어요. 지우기 전에 한 번 더 여쭤봐요." },
] as const;

const KINDS: { label: string; category: SupportTicketInput["category"] }[] = [
  { label: "이용 중 문제", category: "inquiry" },
  { label: "결제·환불", category: "payment" },
  { label: "오류 제보", category: "bug" },
  { label: "계정", category: "account" },
  { label: "기타", category: "other" },
];

const STATUS: Record<string, string> = { received: "접수됨", in_progress: "확인 중", answered: "답변 완료", resolved: "해결됨", closed: "종료" };

export function SupportClient() {
  const [kind, setKind] = useState(KINDS[0].label);
  const [text, setText] = useState("");
  const [done, setDone] = useState<SupportTicket | null>(null);
  const { busy, error, run } = useMarketAction();
  const history = useMarketData((signal) => v2Api.listTickets({ signal }));

  function submit(e: FormEvent) {
    e.preventDefault();
    const body = text.trim();
    if (!body) return;
    const picked = KINDS.find((k) => k.label === kind) ?? KINDS[0];
    void run(async () => {
      setDone(await v2Api.createTicket({ category: picked.category, subject: picked.label, body }));
      setText("");
      history.reload();
    });
  }

  return (
    <ProductShell current="/settings" back="/settings" title="고객 문의">
      <Lead face={SCENE.greet} chip="고객 문의" tone="line" title="궁금한 점을 먼저 찾아봐요">
        자주 묻는 질문에 답이 없으면 아래에 문의를 남겨 주세요. 답변이 오면 알림함으로 알려 드려요.
      </Lead>

      <div style={{ marginTop: 14 }}><Sticker tone="sun">급하면 먼저 FAQ</Sticker></div>

      <section aria-labelledby="faq">
        <h2 className="grp" id="faq">자주 묻는 질문</h2>
        {FAQS.map((f) => (
          <details className="v41-fold" key={f.q}>
            <summary>{f.q}<span className="chev">보기</span></summary>
            <div className="in">{f.a}</div>
          </details>
        ))}
      </section>

      <section aria-labelledby="ask" className="mt-24">
        <h2 className="grp" id="ask">문의 남기기</h2>
        <div className="guard" role="note">로그인하지 않고 남긴 문의는 지금 쓰는 브라우저에서만 답변을 볼 수 있어요.</div>
        <form className="mt-12" onSubmit={submit} noValidate>
          <div className="field">
            <label htmlFor="ask-kind">문의 종류</label>
            <select id="ask-kind" className="inp" value={kind} onChange={(e) => setKind(e.target.value)}>
              {KINDS.map((k) => <option key={k.label} value={k.label}>{k.label}</option>)}
            </select>
          </div>
          <div className="field mt-12">
            <label htmlFor="ask-text">문의 내용</label>
            <textarea id="ask-text" className="inp" style={{ minHeight: 120, padding: 12 }} value={text} maxLength={1000} placeholder="예) 맡긴 일의 상태가 잘 바뀌지 않아요." onChange={(e) => setText(e.target.value)} />
            <p className="help">이름·연락처·계좌 같은 개인정보는 적지 마세요.</p>
          </div>
          {error && <div className="td-err mt-12" role="alert">{error.title} {error.detail}</div>}
          {done && <div className="guard mt-12" role="status">문의를 접수했어요. 접수 번호 {done.ticket_id}{done.sla_due_at ? ` · ${formatDateKo(done.sla_due_at)}까지 답변하는 게 목표예요.` : ""}</div>}
          <button type="submit" className="btn pri mt-16" disabled={busy || !text.trim()}>{busy ? "접수하는 중…" : text.trim() ? "문의 남기기" : "문의 내용을 적어 주세요"}</button>
        </form>
      </section>

      <section aria-labelledby="mine" className="mt-24">
        <h2 className="grp" id="mine">내 문의</h2>
        {history.error && <div className="td-err" role="alert">{history.error.title} <button type="button" className="btn sec sm" onClick={history.reload}>다시 불러오기</button></div>}
        {history.data?.length === 0 && <p className="cap">남긴 문의가 없어요.</p>}
        {history.data?.map((t) => (
          <details className="v41-fold" key={t.ticket_id}>
            <summary>{t.subject} · {STATUS[t.status] ?? t.status}<span className="chev">보기</span></summary>
            <div className="in">
              <p>{t.body}</p>
              <p className="cap">접수 번호 {t.ticket_id}{t.created_at ? ` · ${formatDateKo(t.created_at)}` : ""}</p>
              {t.replies.map((r, i) => <p key={i} className="mt-8"><b>답변</b> {r.reply}</p>)}
              {t.replies.length === 0 && <p className="cap">아직 답변이 없어요.</p>}
            </div>
          </details>
        ))}
      </section>

      <div className="mt-16">
        <Link className="rowlink" href="/privacy">
          <span className="t"><b>개인정보처리방침</b><span>어떤 정보를 어떻게 다루고 지우는지</span></span>
        </Link>
        <Link className="rowlink" href="/terms">
          <span className="t"><b>서비스 이용약관</b><span>서비스 범위와 하지 않는 일</span></span>
        </Link>
        <Link className="rowlink" href="/settings/payments">
          <span className="t"><b>결제 내역 보기</b><span>기록된 결제와 환불 상태</span></span>
        </Link>
      </div>
      <div className="mt-16"><Guard icon="shield">실제 피해가 급하면 소비자원(1372)이나 경찰(112)에 먼저 알려 주세요.</Guard></div>
    </ProductShell>
  );
}
