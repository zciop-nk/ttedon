"use client";
/**
 * 점검 결과를 이어서 쓰는 동작 — 내 계정에 저장(claim) · 이 일 맡기기(goal-draft) · PDF 저장(report.pdf).
 *
 * - 저장은 로그인이 필요하다. 401이면 이 탭에 점검 번호만 적어 두고 로그인 화면으로 보낸다.
 * - '이 일 맡기기'가 만드는 것은 초안이다. 실제로 맡기는 일(/api/goals)은 등록한 약속이 있어야 시작되므로
 *   맡겼다고 말하지 않고 약속 등록으로 잇는다.
 * - PDF는 서버가 잠금 해제를 확인한 점검에서만 누를 수 있다.
 */
import Link from "next/link";
import { useState } from "react";
import { clearPendingClaim, rememberPendingClaim } from "@/lib/check-claim";
import { describeV2Error, v2Api, visibleDraftSteps, type CheckGoalDraft, type CheckView, type V2ErrorInfo } from "@/lib/v2-api";
import { ReportPdfButton } from "./report-pdf-button";

function ErrorNotice({ error }: { error: V2ErrorInfo }) {
  return (
    <div className="v2-notice v2-mt12" role="alert" data-error-code={error.code}>
      <b>{error.title}</b>
      <span>{error.detail}</span>
    </div>
  );
}

/** 서버가 준 시각(KST)의 시:분. 읽을 수 없으면 빈 문자열. */
function clockOf(iso: string | null): string {
  const at = iso ? new Date(iso) : null;
  return at && !Number.isNaN(at.getTime())
    ? at.toLocaleTimeString("ko-KR", { hour: "numeric", minute: "2-digit", timeZone: "Asia/Seoul" })
    : "";
}

export function SaveToAccount({
  view,
  initialError,
  onSaved,
}: {
  view: CheckView;
  /** 로그인하고 돌아와 자동으로 저장하려다 실패한 이유 */
  initialError: V2ErrorInfo | null;
  onSaved: (view: CheckView) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<V2ErrorInfo | null>(initialError);
  const [resumable, setResumable] = useState(true);
  const saved = view.storage === "account";
  const until = clockOf(view.expires_at);
  const needLogin = error?.code === "login_required";

  async function save() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await v2Api.claimCheck(view.check_id);
      clearPendingClaim();
      onSaved(result.check);
    } catch (err) {
      const info = describeV2Error(err);
      if (info.code === "login_required") setResumable(rememberPendingClaim(view.check_id));
      setError(info);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="v2-sec" aria-labelledby="save-title" data-check-storage={saved ? "account" : "guest"}>
      <div className="v2-sec__head">
        <h2 className="v2-h3" id="save-title">내 계정에 저장</h2>
      </div>
      {saved ? (
        <div className="v2-notice v2-notice--info" role="status">
          <b>내 계정에 저장된 점검이에요</b>
          <span>로그인한 상태에서 지금 이 주소를 열면 다시 볼 수 있어요. 주소를 즐겨찾기에 넣어 두세요.</span>
        </div>
      ) : (
        <>
          <p className="v2-p">
            로그인하지 않은 점검은 {until ? `${until}까지만` : "잠시만"} 보관해요. 저장해 두면 나중에도 다시 보고 공유 링크도 철회할 수 있어요.
          </p>
          {needLogin ? (
            <>
              <div className="v2-notice v2-notice--info v2-mt12" role="status" data-error-code="login_required">
                <b>로그인하면 저장할 수 있어요</b>
                <span>
                  {resumable
                    ? "이 탭에서 로그인을 마치면 이 점검으로 돌아와 바로 저장해요."
                    : "이 브라우저에서는 자동으로 돌아올 수 없어요. 로그인한 뒤 이 주소를 다시 열어 저장해 주세요."}
                </span>
              </div>
              <Link className="v2-btn v2-btn--block v2-mt12" href="/login">로그인하고 저장하기</Link>
            </>
          ) : (
            <>
              {error && <ErrorNotice error={error} />}
              <button type="button" className="v2-btn v2-btn--outline v2-btn--block v2-mt12" onClick={save} disabled={busy}>
                {busy ? "저장하는 중…" : error ? "다시 저장하기" : "내 계정에 저장"}
              </button>
            </>
          )}
        </>
      )}
    </section>
  );
}

export function DelegateDraft({ view }: { view: CheckView }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<V2ErrorInfo | null>(null);
  const [draft, setDraft] = useState<CheckGoalDraft | null>(null);
  const [copied, setCopied] = useState<"idle" | "copied" | "failed">("idle");

  async function create() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      setDraft(await v2Api.createCheckGoalDraft(view.check_id));
    } catch (err) {
      setError(describeV2Error(err));
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (!draft) return;
    try {
      await navigator.clipboard.writeText([draft.request_title, draft.request_body].filter(Boolean).join("\n\n"));
      setCopied("copied");
    } catch {
      setCopied("failed");
    }
  }

  return (
    <section className="v2-sec" aria-labelledby="delegate-title">
      <div className="v2-sec__head">
        <h2 className="v2-h3" id="delegate-title">이 일 맡기기</h2>
        {draft && <span className="v2-badge">초안</span>}
      </div>
      {!draft ? (
        <>
          <p className="v2-p">점검에서 나온 확인할 일과 가게에 보낼 요청서를 초안으로 정리해요. 누구에게도 보내지 않아요.</p>
          {error && <ErrorNotice error={error} />}
          <button type="button" className="v2-btn v2-btn--outline v2-btn--block v2-mt12" onClick={create} disabled={busy}>
            {busy ? "초안을 만드는 중…" : error ? "다시 시도" : "이 일 맡기기"}
          </button>
        </>
      ) : (
        <div data-goal-draft={draft.draft_id}>
          <div className="v2-notice v2-notice--info" role="status">
            <b>초안을 만들었어요. 아직 맡긴 건 아니에요</b>
            <span>계약한 이용권을 등록하면 그 약속에서 떼돈에게 맡길 수 있어요. 요청서는 승인하기 전에는 보내지 않아요.</span>
          </div>
          <p className="v2-p v2-mt12"><b>{draft.title}</b></p>
          {draft.summary && <p className="v2-cap">{draft.summary}</p>}
          <ol className="v2-steps v2-mt12" aria-label="확인할 일">
            {visibleDraftSteps(draft, view.items).map((s, i) => (
              <li key={s.step_id || i} className="v2-step">
                <span className="v2-step__dot" aria-hidden="true">{i + 1}</span>
                <span className="v2-step__tx">
                  {s.title}
                  {s.detail && <span className="v2-cap" style={{ display: "block" }}>{s.detail}</span>}
                </span>
              </li>
            ))}
          </ol>
          <h3 className="v2-label v2-mt16">요청서 초안</h3>
          <blockquote className="v2-p v2-mt8" style={{ margin: "8px 0 0", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
            {draft.request_title && <b>{draft.request_title}{"\n"}</b>}
            {draft.request_body}
          </blockquote>
          <div className="v2-row v2-mt12" style={{ flexWrap: "wrap" }}>
            <Link className="v2-btn v2-btn--sm" href="/register">이용권 등록하고 맡기기</Link>
            <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={copy}>
              {copied === "copied" ? "복사했어요" : "요청서 초안 복사"}
            </button>
          </div>
          {copied === "failed" && <p className="v2-cap v2-mt8" role="status">복사하지 못했어요. 위 글을 직접 선택해 복사해 주세요.</p>}
        </div>
      )}
    </section>
  );
}

export function ReportPdf({ view, onPaymentRequired }: { view: CheckView; onPaymentRequired: () => void }) {
  const [lost, setLost] = useState(false);
  return (
    <section className="v2-sec" aria-labelledby="pdf-title">
      <div className="v2-sec__head">
        <h2 className="v2-h3" id="pdf-title">PDF 저장</h2>
      </div>
      {view.paid ? (
        <>
          <p className="v2-p">열린 항목 전체를 PDF 파일로 내려받아요.</p>
          <ReportPdfButton checkId={view.check_id} onPaymentRequired={() => { setLost(true); onPaymentRequired(); }} />
        </>
      ) : (
        <>
          {lost && (
            <div className="v2-notice v2-notice--amber v2-mt12" role="alert" data-pdf-error="payment_required">
              <b>지금은 유료로 열어 둔 상태가 아니에요</b>
              <span>결제가 취소·환불되면 PDF와 잠긴 항목이 다시 닫혀요. 무료로 보여 드린 내용은 그대로 볼 수 있어요.</span>
            </div>
          )}
          <p className={lost ? "v2-p v2-mt12" : "v2-p"} id="pdf-locked">PDF는 결제로 잠금을 해제한 점검에서만 받을 수 있어요.</p>
          <button type="button" className="v2-btn v2-btn--outline v2-btn--block v2-mt12" disabled aria-describedby="pdf-locked">
            PDF로 저장 (잠김)
          </button>
        </>
      )}
    </section>
  );
}
