"use client";
/**
 * /admin/support — 담당자가 문의·신고에 답하는 화면 (B17).
 * GET /api/admin/support · POST /api/support/tickets/{id}/status · POST /api/reports/{id}/status.
 * 관리자 키는 이 화면의 메모리에만 둔다. 저장하거나 주소에 넣지 않으므로 새로고침하면 다시 넣는다.
 */
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { V2Shell } from "@/components/v2";
import { ErrorNotice, useMarketAction } from "@/components/market/market-parts";
import { v2Api, type AdminInbox, type AdminInboxItem } from "@/lib/v2-api";
import { ADMIN_ACTIONS, ADMIN_STATUS, CATEGORY_LABEL, TARGET_LABEL, formatDateTimeKo, isOverdue } from "@/lib/admin-support";

export function AdminSupportClient() {
  const [draftKey, setDraftKey] = useState("");
  const [key, setKey] = useState("");
  const [inbox, setInbox] = useState<AdminInbox | null>(null);
  const [tab, setTab] = useState<"open" | "done">("open");
  const [saved, setSaved] = useState<string | null>(null);
  const { busy, error, run } = useMarketAction();

  const load = (token: string) => run(async () => {
    setInbox(await v2Api.adminInbox(token));
    setKey(token);
    setDraftKey("");
  });

  function open(e: FormEvent) {
    e.preventDefault();
    if (draftKey.trim()) void load(draftKey.trim());
  }

  function leave() {
    setKey("");
    setInbox(null);
    setSaved(null);
  }

  if (!inbox) {
    return (
      <V2Shell where="문의·신고 처리" width="narrow">
        <header className="v2-pagehead">
          <span className="v2-eyebrow">담당자 전용</span>
          <h1 className="v2-h1">문의·신고에 답해요</h1>
          <p className="v2-lead">서버에 넣어 둔 관리자 키를 입력하면 접수된 문의와 신고를 볼 수 있어요.</p>
        </header>
        <form className="v2-form" onSubmit={open} noValidate>
          <div className="v2-field">
            <label className="v2-label" htmlFor="admin-key">관리자 키</label>
            <input id="admin-key" className="v2-input" type="password" autoComplete="current-password" value={draftKey} onChange={(e) => setDraftKey(e.target.value)} />
            <p className="v2-help">키는 저장하지 않아요. 새로고침하면 다시 입력해야 해요.</p>
          </div>
          <ErrorNotice error={error} />
          <div className="v2-form__actions">
            <button type="submit" className="v2-btn v2-btn--block" disabled={busy || !draftKey.trim()}>{busy ? "확인하는 중…" : "열기"}</button>
          </div>
        </form>
      </V2Shell>
    );
  }

  const items = tab === "open" ? inbox.open : inbox.done;
  return (
    <V2Shell where="문의·신고 처리" width="mid">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">담당자 전용</span>
        <h1 className="v2-h1">{inbox.open.length > 0 ? `답할 일이 ${inbox.open.length}건 있어요` : "지금은 답할 일이 없어요"}</h1>
        <p className="v2-lead">답변 기한이 급한 순서로 보여 드려요. 답변을 저장하면 작성자의 알림함에 바로 알려요.</p>
        <div className="v2-row v2-mt12">
          <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" disabled={busy} onClick={() => void load(key)}>새로 불러오기</button>
          <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={leave}>나가기</button>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/admin/analytics">운영 분석 보기</Link>
        </div>
      </header>

      <div className="v2-tabs" role="group" aria-label="처리 상태">
        <button type="button" className="v2-tab" aria-pressed={tab === "open"} onClick={() => setTab("open")}>답할 일 {inbox.open.length}</button>
        <button type="button" className="v2-tab" aria-pressed={tab === "done"} onClick={() => setTab("done")}>끝난 일 {inbox.done_total}</button>
      </div>

      <ErrorNotice error={error} />
      {saved && <div className="v2-notice v2-notice--success" role="status"><b>저장했어요</b><span>{saved}</span></div>}
      {items.length === 0 && <p className="v2-p v2-mt12">{tab === "open" ? "새 문의나 신고가 들어오면 여기에 보여요." : "아직 끝난 일이 없어요."}</p>}
      {items.map((item) => (
        <InboxCard
          key={item.id}
          item={item}
          adminKey={key}
          onSaved={(message) => { setSaved(message); void load(key); }}
        />
      ))}
      {tab === "done" && inbox.done_total > inbox.done.length && <p className="v2-cap v2-mt12">최근 {inbox.done.length}건만 보여 드려요.</p>}
    </V2Shell>
  );
}

function InboxCard({ item, adminKey, onSaved }: { item: AdminInboxItem; adminKey: string; onSaved: (message: string) => void }) {
  const actions = ADMIN_ACTIONS[item.kind];
  const [status, setStatus] = useState<string>(actions[0].status);
  const [text, setText] = useState("");
  const { busy, error, run } = useMarketAction();
  const picked = actions.find((a) => a.status === status) ?? actions[0];
  const missing = picked.needsText && !text.trim();
  const isTicket = item.kind === "ticket";
  const late = isOverdue(item);

  function submit(e: FormEvent) {
    e.preventDefault();
    if (missing) return;
    void run(async () => {
      const { notified } = await v2Api.adminUpdate(adminKey, item, { status, text: text.trim() });
      setText("");
      onSaved(
        notified
          ? `${item.id} · 작성자 알림함에 알렸어요.`
          : isTicket && !text.trim()
            ? `${item.id} · 답변 없이 상태만 바꿔서 알림은 보내지 않았어요.`
            : `${item.id} · 작성자 세션이 끝나 알림은 보내지 못했어요.`,
      );
    });
  }

  return (
    <details className="v41-fold">
      <summary>
        <span>
          {isTicket ? "문의" : item.flow === "dispute" ? "거래 분쟁" : "신고"} · {item.title || "내용이 지워졌어요"}
          <br />
          <small className="v2-cap">
            {ADMIN_STATUS[item.status] ?? item.status}
            {item.open && item.sla_due_at ? ` · ${late ? "답변 기한 지남" : "답변 기한"} ${formatDateTimeKo(item.sla_due_at)}` : ""}
          </small>
        </span>
        <span className="chev">보기</span>
      </summary>
      <div className="in">
        {item.anonymized ? (
          <p>작성자가 계정이나 기록을 지워 내용이 삭제됐어요. 답변할 수 없어요.</p>
        ) : (
          <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{item.body || "자세한 내용은 적지 않았어요."}</p>
        )}
        <p className="v2-cap v2-mt8" style={{ overflowWrap: "anywhere" }}>
          접수 번호 {item.id} · {CATEGORY_LABEL[item.category] ?? item.category} · {item.owner_kind === "user" ? "로그인 이용자" : item.owner_kind === "guest" ? "비회원" : "삭제된 이용자"} · {formatDateTimeKo(item.created_at)}
          {item.target_id ? ` · ${TARGET_LABEL[item.target_type ?? ""] ?? "대상"} 번호 ${item.target_id}` : ""}
        </p>
        {item.replies.map((r, i) => (
          <p key={i} className="v2-mt8" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}><b>{isTicket ? "답변" : "처리 결과"}</b> {r.text} <small className="v2-cap">{formatDateTimeKo(r.at)}</small></p>
        ))}
        {!item.anonymized && (
          <form className="v2-form v2-mt12" onSubmit={submit} noValidate>
            <div className="v2-field">
              <label className="v2-label" htmlFor={`st-${item.id}`}>처리 상태</label>
              <select id={`st-${item.id}`} className="v2-select" value={status} onChange={(e) => setStatus(e.target.value)}>
                {actions.map((a) => <option key={a.status} value={a.status}>{a.label}</option>)}
              </select>
            </div>
            <div className="v2-field">
              <label className="v2-label" htmlFor={`tx-${item.id}`}>{isTicket ? "답변" : "처리 결과"}{picked.needsText ? "" : " (선택)"}</label>
              <textarea id={`tx-${item.id}`} className="v2-textarea v2-textarea--short" value={text} maxLength={isTicket ? 2000 : 1000} onChange={(e) => setText(e.target.value)} />
              <p className="v2-help">작성자에게 그대로 보여요. 이름·연락처는 적지 마세요.</p>
            </div>
            <ErrorNotice error={error} />
            <div className="v2-form__actions">
              <button type="submit" className="v2-btn v2-btn--block" disabled={busy || missing}>{busy ? "저장하는 중…" : missing ? "내용을 적어 주세요" : isTicket && !text.trim() ? "알림 없이 상태만 저장하기" : "저장하고 알리기"}</button>
            </div>
          </form>
        )}
      </div>
    </details>
  );
}
