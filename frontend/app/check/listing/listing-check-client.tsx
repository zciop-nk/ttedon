"use client";
/**
 * /check/listing — 양도 매물 점검 (UI01-02, v4.1).
 * 판매글 문장을 기존 비회원 점검(POST /api/check/analyze)에 그대로 보내고,
 * 실제 응답(주의 건수 + 1건 공개 + 나머지 잠김)만 보여 준다. 숫자를 지어내지 않는다.
 */
import Link from "next/link";
import { useRef, useState, type FormEvent } from "react";
import { CheckItemBlock, SignalBadge, V2Shell } from "@/components/v2";
import { CheckListingIntake } from "@/components/check-listing-intake";
import { Sticker } from "@/components/td/v41";
import { showListingIntake } from "@/lib/check-listing";
import { describeV2Error, v2Api, type CheckListingInput, type CheckView, type V2ErrorInfo } from "@/lib/v2-api";
import { formatDateKo } from "@/lib/v2-format";

const MAX_CHARS = 50_000;
const KINDS = ["헬스", "필라테스", "수영", "요가·기타"] as const;

export function ListingCheckClient() {
  const [kind, setKind] = useState<string>("헬스");
  const [text, setText] = useState("");
  const [maskPii, setMaskPii] = useState(true);
  const [busy, setBusy] = useState(false);
  const [rechecking, setRechecking] = useState(false);
  const [recheckError, setRecheckError] = useState("");
  const [view, setView] = useState<CheckView | null>(null);
  const [error, setError] = useState<V2ErrorInfo | null>(null);
  const inFlight = useRef<AbortController | null>(null);
  const resultRef = useRef<HTMLDivElement | null>(null);

  const trimmed = text.trim();
  const tooLong = text.length > MAX_CHARS;

  /** 빠진 매물 칸을 채워 같은 글로 다시 점검한다. */
  async function recheckListing(input: CheckListingInput) {
    if (inFlight.current) return;
    setRecheckError("");
    const controller = new AbortController();
    inFlight.current = controller;
    setRechecking(true);
    try {
      const out = await v2Api.analyzeCheck({ text: `[${kind} 양도 매물]\n${text}`, mask_pii: maskPii, listing: input }, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setView(out);
      requestAnimationFrame(() => resultRef.current?.focus());
    } catch (err) {
      if (controller.signal.aborted) return;
      const info = describeV2Error(err);
      setRecheckError(info.detail || info.title);
    } finally {
      if (inFlight.current === controller) inFlight.current = null;
      if (!controller.signal.aborted) setRechecking(false);
    }
  }

  async function analyze(e?: FormEvent) {
    e?.preventDefault();
    if (inFlight.current) return;
    if (!trimmed) {
      setError({ status: 0, code: "invalid_input", title: "판매글을 붙여넣어 주세요", detail: "양도 글의 문장을 그대로 붙여넣으면 위험한 조건을 찾아 드려요.", disconnected: false });
      return;
    }
    if (tooLong) {
      setError({ status: 0, code: "invalid_input", title: "글이 너무 길어요", detail: `판매글은 ${MAX_CHARS.toLocaleString("ko-KR")}자 이하로 넣어 주세요.`, disconnected: false });
      return;
    }
    setError(null);
    setBusy(true);
    setView(null);
    const controller = new AbortController();
    inFlight.current = controller;
    try {
      const out = await v2Api.analyzeCheck({ text: `[${kind} 양도 매물]\n${text}`, mask_pii: maskPii }, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setView(out);
      requestAnimationFrame(() => resultRef.current?.focus());
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(describeV2Error(err));
    } finally {
      if (inFlight.current === controller) inFlight.current = null;
      setBusy(false);
    }
  }

  return (
    <V2Shell tab current="/check" back="/check" width="narrow" title="매물 점검" action={<span className="chip forest">무료</span>}>
      <header className="v2-pagehead">
        <span className="v2-eyebrow">떼돈 체크 · 양도받기 전</span>
        <h1 className="v2-h1">양도받을 매물, 글부터 점검해요</h1>
        <p className="v2-lead">판매글과 센터 양도 조건 문장을 붙여넣으면 위약금·양도 제한·만료 위험을 사전에 확인해요.</p>
      </header>

      <div className="v2-row" style={{ marginBottom: 12 }}>
        <Sticker tone="lime">양도받기 전 5분</Sticker>
      </div>

      {!view && (
        <form className="v2-form" onSubmit={analyze} noValidate>
          <div className="v2-field">
            <label className="v2-label" htmlFor="listing-kind">어떤 매물인가요?</label>
            <select id="listing-kind" className="v2-select" value={kind} onChange={(e) => setKind(e.target.value)} disabled={busy}>
              {KINDS.map((k) => <option key={k} value={k}>{k}</option>)}
            </select>
          </div>
          <div className="v2-field">
            <label className="v2-label" htmlFor="listing-text">판매글·센터 양도 조건 문장</label>
            <textarea
              id="listing-text"
              className="v2-textarea"
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={"예) 잔여 10회 · 유효기간 2027.01.31까지 · 양도비 30,000원 구매자 부담\n양도 시 센터 사전 승인이 필요하며, 중도 해지 시 잔여 수강료의 30%를 위약금으로 공제한다."}
              aria-describedby="listing-text-help"
              aria-invalid={tooLong || undefined}
              disabled={busy}
              maxLength={MAX_CHARS + 1}
            />
            <p className="v2-help" id="listing-text-help">
              이름·연락처·계좌·결제번호는 보내기 전에 가려요. 원문 전체는 저장하지 않아요.{" "}
              <span className="v2-num">{text.length.toLocaleString("ko-KR")} / {MAX_CHARS.toLocaleString("ko-KR")}자</span>
            </p>
          </div>
          <label className="v2-check">
            <input type="checkbox" checked={maskPii} onChange={(e) => setMaskPii(e.target.checked)} />
            <span>이름·연락처·결제번호를 가려서 점검하기 (권장)</span>
          </label>
          {busy && (
            <div className="v2-notice v2-notice--info" role="status" aria-live="polite">
              <b>매물 문장을 점검하고 있어요</b>
              <span>요청이 끝나면 이 화면에 결과가 바로 나와요. 적은 내용은 그대로 두었어요.</span>
            </div>
          )}
          {error && (
            <div className="v2-notice" role="alert">
              <b>{error.title}</b>
              <span>{error.detail}</span>
            </div>
          )}
          <button type="submit" className="v2-btn v2-btn--block" disabled={busy || tooLong}>
            {busy ? "점검 중…" : error ? "다시 시도" : "매물 무료로 점검하기"}
          </button>
          <p className="v2-micro">이 점검은 판매글 문구를 정해진 기준으로 대조하는 사전 점검이에요. 법률 자문이나 거래 보증이 아니에요.</p>
        </form>
      )}

      {view && (
        <div ref={resultRef} tabIndex={-1}>
          <div className="v2-summaryrow">
            <div className="v2-summaryrow__main">
              <div className="v2-row">
                <SignalBadge level={view.summary.overall} />
                <span className="v2-cap">기준일 {formatDateKo(view.as_of) || "미확인"}</span>
                <span className="v2-badge v2-badge--neutral">{kind}</span>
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
              <span className="v2-stat__num" data-tone={view.summary.caution_count > 0 ? "due" : undefined}>{view.summary.caution_count}</span>
              <span className="v2-stat__unit">건</span>
              <span className="v2-stat__label">주의 건수 (위험 {view.summary.red_count} · 확인 필요 {view.summary.amber_count})</span>
            </div>
          </div>

          {showListingIntake(view.listing) && (
            <>
              {recheckError && (
                <div className="v2-notice v2-mt12" role="alert">
                  <b>다시 점검하지 못했어요</b>
                  <span>{recheckError}</span>
                </div>
              )}
              <CheckListingIntake key={`listing-${view.check_id}`} listing={view.listing} busy={rechecking} onRecheck={recheckListing} />
            </>
          )}

          <div className="v2-mt16">
            {view.items.filter((it) => !it.locked).map((item) => <CheckItemBlock key={item.id} item={item} />)}
          </div>

          {view.locked_count > 0 && (
            <div className="v2-notice v2-notice--amber v2-mt12" role="note">
              <b>주의할 조항 {view.locked_count}건은 전체 보기에서 확인해요</b>
              <span>무료로는 1건만 먼저 보여 드려요. 잠긴 항목은 지어내지 않고 그대로 잠가 두었어요.</span>
            </div>
          )}

          <div className="v2-form__actions v41-stack">
            <Link className="v2-btn v2-btn--block" href={`/check/risk?id=${encodeURIComponent(view.check_id)}`}>
              손실 예측과 꼭 확인할 조건 보기
            </Link>
            <Link className="v2-btn v2-btn--outline v2-btn--block" href="/market">
              장터로 돌아가기
            </Link>
          </div>
          <p className="v2-micro v2-mt12">{view.disclaimer}</p>
        </div>
      )}
    </V2Shell>
  );
}
