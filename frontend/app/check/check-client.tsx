"use client";
/**
 * /check — 비회원 안심 점검 (2.0 B01~B08)
 * 입력 → (실제 요청 상태를 반영한) 단계형 분석 → 무료 미리보기(주의 건수 + 1건 공개 + 나머지 잠김)
 * → 공유 링크 발급.
 * API가 연결되지 않았거나 501이면 성공처럼 보이지 않고 미연결 안내를 보여 준다. 적은 내용은 지우지 않는다.
 */
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { DisclaimerLine, LedgerCard, SignalBadge, V2Shell } from "@/components/v2";
import { CheckItemBlock } from "@/components/v2/CheckItemBlock";
import { CheckoutPanel } from "./checkout-panel";
import { describeV2Error, v2Api, type CheckView, type ShareLink, type V2ErrorInfo } from "@/lib/v2-api";
import { formatDateKo } from "@/lib/v2-format";

const MAX_CHARS = 50_000;
type Phase = "idle" | "analyzing" | "done";

type Step = { key: string; label: string; state: "wait" | "run" | "done" | "error" };

const STEP_STATE_TEXT: Record<Step["state"], string> = {
  wait: "대기",
  run: "진행 중",
  done: "완료",
  error: "실패",
};

function analysisSteps(phase: Phase, failed: boolean): Step[] {
  if (phase === "done") {
    return [
      { key: "input", label: "입력 확인", state: "done" },
      { key: "request", label: "점검 요청 보내기", state: "done" },
      { key: "result", label: "결과 정리", state: "done" },
    ];
  }
  if (failed) {
    return [
      { key: "input", label: "입력 확인", state: "done" },
      { key: "request", label: "점검 요청 보내기", state: "error" },
      { key: "result", label: "결과 정리", state: "wait" },
    ];
  }
  return [
    { key: "input", label: "입력 확인", state: "done" },
    { key: "request", label: "점검 요청 보내기", state: "run" },
    { key: "result", label: "결과 정리", state: "wait" },
  ];
}

export function CheckClient() {
  const [text, setText] = useState("");
  const [maskPii, setMaskPii] = useState(true);
  const [phase, setPhase] = useState<Phase>("idle");
  const [view, setView] = useState<CheckView | null>(null);
  const [error, setError] = useState<V2ErrorInfo | null>(null);
  const [notice, setNotice] = useState("");
  const [share, setShare] = useState<ShareLink | null>(null);
  const [shareUrl, setShareUrl] = useState("");
  const [shareBusy, setShareBusy] = useState(false);
  const [shareError, setShareError] = useState<V2ErrorInfo | null>(null);
  const [copied, setCopied] = useState<"idle" | "copied" | "failed">("idle");
  const [restoring, setRestoring] = useState(false);
  const inFlight = useRef<AbortController | null>(null);
  const resultRef = useRef<HTMLDivElement | null>(null);

  // 결제 성공/실패 화면에서 돌아올 때: /check?check_id=... 로 기존 점검 결과를 다시 불러온다.
  // (게스트 점검은 소유 브라우저 쿠키가 있는 동안만 보관되고, 지나면 410 안내를 보여 준다)
  useEffect(() => {
    if (typeof window === "undefined") return;
    const queued = new URLSearchParams(window.location.search).get("check_id");
    if (!queued) return;
    const controller = new AbortController();
    inFlight.current = controller;
    void (async () => {
      // 상태 갱신은 마이크로태스크 안에서 한다(렌더 중 동기 setState 경고 방지).
      await Promise.resolve();
      if (controller.signal.aborted) return;
      setRestoring(true);
      setNotice("점검 결과를 불러오는 중…");
      try {
        const result = await v2Api.getCheck(queued, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setView(result);
        setPhase("done");
        setNotice("점검 결과를 불러왔어요.");
      } catch (err) {
        if (controller.signal.aborted) return;
        setPhase("idle");
        setError(describeV2Error(err));
        setNotice("");
      } finally {
        if (inFlight.current === controller) inFlight.current = null;
        if (!controller.signal.aborted) setRestoring(false);
      }
    })();
    return () => controller.abort();
  }, []);

  const trimmed = text.trim();
  const tooLong = text.length > MAX_CHARS;

  function validate(): string {
    if (!trimmed) return "점검할 계약서나 판매글 문장을 입력해 주세요.";
    if (text.length > MAX_CHARS) return `텍스트는 ${MAX_CHARS.toLocaleString("ko-KR")}자 이하로 넣어 주세요.`;
    return "";
  }

  async function analyze(e?: FormEvent) {
    e?.preventDefault();
    if (inFlight.current) return;
    const invalid = validate();
    if (invalid) {
      setError({ status: 0, code: "invalid_input", title: "입력한 내용을 다시 확인해 주세요", detail: invalid, disconnected: false });
      setNotice("");
      return;
    }
    setError(null);
    setNotice("");
    setPhase("analyzing");
    setView(null);
    setShare(null);
    setShareUrl("");
    setShareError(null);
    setCopied("idle");
    const controller = new AbortController();
    inFlight.current = controller;
    try {
      const result = await v2Api.analyzeCheck({ text, mask_pii: maskPii }, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setView(result);
      setPhase("done");
      setNotice("점검 결과를 받았어요.");
      requestAnimationFrame(() => resultRef.current?.focus({ preventScroll: false }));
    } catch (err) {
      if (controller.signal.aborted) return;
      setPhase("idle");
      setError(describeV2Error(err));
      setNotice("");
    } finally {
      if (inFlight.current === controller) inFlight.current = null;
    }
  }

  async function issueShare() {
    if (!view || shareBusy) return;
    setShareBusy(true);
    setShareError(null);
    setCopied("idle");
    try {
      const link = await v2Api.shareCheck(view.check_id);
      const absolute =
        typeof window !== "undefined" && /^https?:\/\//i.test(window.location.origin)
          ? `${window.location.origin}${link.path}`
          : link.url || link.path;
      setShare(link);
      setShareUrl(absolute);
    } catch (err) {
      setShare(null);
      setShareError(describeV2Error(err));
    } finally {
      setShareBusy(false);
    }
  }

  async function copyShareUrl() {
    if (!shareUrl) return;
    try {
      await navigator.clipboard.writeText(shareUrl);
      setCopied("copied");
    } catch {
      setCopied("failed");
    }
  }

  function reset() {
    inFlight.current?.abort();
    inFlight.current = null;
    setText("");
    setView(null);
    setError(null);
    setNotice("");
    setPhase("idle");
    setShare(null);
    setShareUrl("");
    setShareError(null);
    setCopied("idle");
    // ?check_id= 로 불러온 결과를 지우고 새 점검을 시작할 때는 주소의 쿼리도 지운다.
    if (typeof window !== "undefined" && window.location.search) {
      window.history.replaceState(null, "", window.location.pathname);
    }
  }

  const steps = analysisSteps(phase, error !== null && phase === "idle");

  return (
    <V2Shell tab current="/check" back="/" width="narrow" title="떼돈 체크" action={<span className="chip forest">무료</span>}>
      <header className="v2-pagehead">
        <span className="v2-eyebrow">로그인 없이 · 무료 점검</span>
        <h1 className="v2-h1">계약서, 서명 전에 위험 조항부터 볼까요?</h1>
        <p className="v2-lead">
          계약서·양도 글의 문장을 붙여넣으면 위약금·양도 제한·자동갱신·휴회·만료 위험을 확인해요. 무료로는 주의 건수와 1건을
          먼저 보여 드려요.
        </p>
        <div className="v2-row" style={{ marginTop: 12, flexWrap: "wrap" }}>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/check/listing">양도 매물 점검</Link>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/check/risk">손실 예측 보기</Link>
        </div>
      </header>

      {restoring && !view && (
        <div className="v2-state" role="status" aria-live="polite">
          <h2>점검 결과를 불러오고 있어요</h2>
          <p>결제 확인 화면에서 돌아오면 잠금이 풀린 결과를 바로 보여 드려요.</p>
        </div>
      )}

      {!view && !restoring && (
        <form className="v2-form" onSubmit={analyze} noValidate>
          <div className="v2-field">
            <label className="v2-label" htmlFor="check-text">
              계약서·판매글 문장
            </label>
            <textarea
              id="check-text"
              className="v2-textarea"
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={"예) 중도 해지 시 잔여 수강료의 30%를 위약금으로 공제한다.\n양도 시 사업자의 사전 동의가 필요하다."}
              aria-describedby="check-text-help"
              aria-invalid={tooLong || undefined}
              disabled={phase === "analyzing"}
              maxLength={MAX_CHARS + 1}
            />
            <p className="v2-help" id="check-text-help">
              이름·연락처·계좌·결제번호는 보내기 전과 저장 전에 가려요. 원문 전체는 저장하지 않아요.{" "}
              <span className="v2-num">
                {text.length.toLocaleString("ko-KR")} / {MAX_CHARS.toLocaleString("ko-KR")}자
              </span>
            </p>
            {tooLong && (
              <p className="v2-help v2-errtext" role="alert">
                텍스트는 {MAX_CHARS.toLocaleString("ko-KR")}자 이하로 넣어 주세요.
              </p>
            )}
          </div>

          <label className="v2-check">
            <input type="checkbox" checked={maskPii} onChange={(e) => setMaskPii(e.target.checked)} />
            <span>이름·연락처·결제번호를 가려서 점검하기 (권장)</span>
          </label>

          {phase === "analyzing" && (
            <div className="v2-notice v2-notice--info" role="status" aria-live="polite">
              <b>계약서 문장을 점검하고 있어요</b>
              <span>요청이 끝나면 이 화면에 결과가 바로 나와요. 적은 내용은 그대로 두었어요.</span>
            </div>
          )}

          {(phase === "analyzing" || error) && (
            <ol className="v2-steps" aria-label="분석 단계">
              {steps.map((s, i) => (
                <li key={s.key} className="v2-step" data-state={s.state} aria-current={s.state === "run" ? "step" : undefined}>
                  <span className="v2-step__dot" aria-hidden="true">
                    {s.state === "done" ? "✓" : s.state === "error" ? "!" : i + 1}
                  </span>
                  <span className="v2-step__tx">{s.label}</span>
                  <span className="v2-step__state">{STEP_STATE_TEXT[s.state]}</span>
                </li>
              ))}
            </ol>
          )}

          {error && phase === "idle" && (
            <div className="v2-notice" role="alert">
              <b>{error.title}</b>
              <span>{error.detail}</span>
            </div>
          )}

          <button type="submit" className="v2-btn v2-btn--block" disabled={phase === "analyzing" || tooLong}>
            {phase === "analyzing" ? "점검 중…" : error ? "다시 시도" : "무료로 점검하기"}
          </button>
          <p className="v2-micro">
            이 점검은 계약서 문구와 입력값을 정해진 기준으로 대조하는 사전 점검이에요. 법률 자문이나 거래 보증이 아니에요.
          </p>
        </form>
      )}

      <p className="v2-sr" role="status" aria-live="polite">
        {notice}
      </p>

      {view && (
        <div ref={resultRef} tabIndex={-1}>
          <div className="v2-summaryrow">
            <div className="v2-summaryrow__main">
              <div className="v2-row">
                <SignalBadge level={view.summary.overall} />
                <span className="v2-cap">기준일 {formatDateKo(view.as_of) || "미확인"}</span>
              </div>
              <h2 className="v2-h2 v2-mt8">{view.summary.headline}</h2>
              <div className="v2-summaryrow__counts v2-mt8">
                <span>확인 {view.summary.confirmed_count}건</span>
                <span aria-hidden="true">·</span>
                <span>추정 {view.summary.estimated_count}건</span>
                <span aria-hidden="true">·</span>
                <span>양호 {view.summary.green_count}건</span>
              </div>
            </div>
            <div className="v2-stat">
              <span className="v2-stat__num" data-tone={view.summary.caution_count > 0 ? "due" : undefined}>
                {view.summary.caution_count}
              </span>
              <span className="v2-stat__unit">건</span>
              <span className="v2-stat__label">
                주의 건수 (위험 {view.summary.red_count} · 확인 필요 {view.summary.amber_count})
              </span>
            </div>
          </div>

          <div className="v2-mt16">
            <LedgerCard
              eyebrow="안심 점검 결과 · 무료"
              title="계약서 사전 점검"
              docNo={view.check_id}
              meta={
                <>
                  <span>기준일 {formatDateKo(view.as_of) || "미확인"}</span>
                  <span>
                    입력 {view.source === "upload" ? "사진·파일" : view.source === "clauses" ? "조항 목록" : "텍스트"}
                  </span>
                  <span>공개 1건 · 잠김 {view.locked_count}건</span>
                </>
              }
              footer={
                <>
                  <DisclaimerLine text={view.disclaimer} />
                  <p className="v2-mt8">계약서 원문은 저장하지 않고, 근거도 이름·연락처·결제번호를 가린 발췌만 보여요.</p>
                </>
              }
            >
              {view.items.map((item) => (
                <CheckItemBlock key={item.id} item={item} />
              ))}
            </LedgerCard>
          </div>

          {!view.paid && (
            <CheckoutPanel
              checkId={view.check_id}
              paymentConnected={view.unlock.payment_connected}
              billingProvider={view.unlock.billing_provider}
              priceKrw={view.unlock.price_krw}
              lockedCount={view.locked_count}
            />
          )}
          {view.paid && (
            <div className="v2-notice v2-notice--info v2-mt16" role="status">
              <b>결제가 확인되어 잠긴 항목이 모두 열렸어요</b>
              <span>아래에서 공유 점검서를 만들거나 내 돈 화면으로 이어갈 수 있어요.</span>
            </div>
          )}

          <section className="v2-sec" aria-labelledby="share-title">
            <div className="v2-sec__head">
              <h2 className="v2-h3" id="share-title">공유 점검서</h2>
            </div>
            {!share ? (
              <>
                <p className="v2-p">
                  개인정보를 가린 확인서 링크를 만들 수 있어요. 성명·전화·계좌·결제번호는 자동으로 지웠어요. 링크는 만든 날부터 30일 동안만 열려요.
                </p>
                {shareError && (
                  <div className="v2-notice v2-mt12" role="alert">
                    <b>{shareError.title}</b>
                    <span>{shareError.detail}</span>
                  </div>
                )}
                <button
                  type="button"
                  className="v2-btn v2-btn--outline v2-btn--block v2-mt12"
                  onClick={issueShare}
                  disabled={shareBusy}
                >
                  {shareBusy ? "링크를 만드는 중…" : shareError ? "다시 시도" : "공유 링크 만들기"}
                </button>
              </>
            ) : (
              <div className="v2-share">
                <div className="v2-share__row">
                  <input
                    className="v2-input"
                    readOnly
                    value={shareUrl}
                    aria-label="공유 점검서 주소"
                    onFocus={(e) => e.currentTarget.select()}
                  />
                  <button type="button" className="v2-btn v2-btn--sec v2-btn--sm" onClick={copyShareUrl}>
                    {copied === "copied" ? "복사했어요" : "주소 복사"}
                  </button>
                </div>
                {copied === "copied" && <p className="v2-cap" role="status">공유 점검서 주소를 복사했어요.</p>}
                {copied === "failed" && <p className="v2-cap" role="status">주소를 직접 선택해 복사해 주세요.</p>}
                <p className="v2-cap">
                  {formatDateKo(share.expires_at)}까지 열려요 · 지금까지 {share.views}회 조회 · 성명·전화·계좌·결제번호를 가린
                  공개본이에요.
                </p>
                <Link className="v2-btn v2-btn--outline v2-btn--sm" href={share.path}>
                  공유 점검서 미리 보기
                </Link>
              </div>
            )}
          </section>

          <div className="v2-row v2-mt24">
            <button type="button" className="v2-btn v2-btn--sec v2-btn--sm" onClick={reset}>
              다른 계약서 점검하기
            </button>
            <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/twin">
              내 돈 보기
            </Link>
          </div>
        </div>
      )}
    </V2Shell>
  );
}
