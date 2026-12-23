"use client";
/**
 * /settings/payments/[paymentId]/refund — B05·P-11 환불 신청 화면.
 * GET  /api/billing/payments/{id}/refund-eligibility 로 서버 판정(열람 여부·5분 창·차단 사유)을 먼저 읽고,
 * POST /api/billing/payments/{id}/refund-request 로 환불을 신청한다.
 * 서버가 막은 결제(열람 뒤·5분 경과)는 버튼을 열지 않고 이유를 그대로 보여 준다.
 */
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed, Loading } from "@/components/td/state";
import { Chip } from "@/components/td/ui";
import { formatDate } from "@/lib/copy";
import { REFUND_POLICY_LINES, refundErrorCopy, refundRequestView } from "@/lib/refund-request";
import { describeV2Error, V2ApiError, v2Api, type RefundEligibility, type RefundRequestResult, type V2ErrorInfo } from "@/lib/v2-api";
import { formatKrw } from "@/lib/v2-format";

type Tone = "forest" | "amber" | "coral" | "line";
const TONE: Record<string, Tone> = { allowed: "forest", blocked: "coral", done: "line", info: "amber" };

export function RefundRequestClient({ paymentId }: { paymentId: string }) {
  const [eligibility, setEligibility] = useState<RefundEligibility | null>(null);
  const [loadError, setLoadError] = useState<V2ErrorInfo | null>(null);
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  const [reqError, setReqError] = useState<string | null>(null);
  const [result, setResult] = useState<RefundRequestResult | null>(null);
  const idemKey = useRef<string | null>(null);

  const reload = useCallback(() => setTick((n) => n + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    v2Api
      .getRefundEligibility(paymentId, { signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return;
        setEligibility(data);
        setLoadError(null);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setLoadError(describeV2Error(err));
      });
    return () => controller.abort();
  }, [paymentId, tick]);

  async function submit() {
    if (busy || !view.canSubmit) return;
    setBusy(true);
    setReqError(null);
    idemKey.current ??= `refund-${paymentId}-${Date.now().toString(36)}`;
    try {
      const out = await v2Api.requestRefund(paymentId, {
        reason: "user_requested_refund",
        idempotency_key: idemKey.current,
      });
      setResult(out);
      reload();
    } catch (err) {
      if (err instanceof V2ApiError) setReqError(refundErrorCopy(err.code, err.message));
      else setReqError(describeV2Error(err).detail);
      reload();
    } finally {
      setBusy(false);
    }
  }

  const view = refundRequestView(eligibility);
  const shell = (body: React.ReactNode) => (
    <ProductShell current="/settings" back="/settings/payments" title="환불 신청">
      {body}
    </ProductShell>
  );

  if (!eligibility && !loadError) return shell(<Loading>환불 가능 여부를 확인하고 있어요.</Loading>);
  if (loadError && !eligibility) {
    return shell(<Failed message={`${loadError.title} ${loadError.detail}`.trim()} onRetry={reload} />);
  }
  if (!eligibility) return shell(<Failed message="환불 가능 여부를 확인하지 못했어요." onRetry={reload} />);

  const e = eligibility;

  return shell(
    <>
      <header style={{ marginTop: 8 }}>
        <div className="row" style={{ gap: 6, alignItems: "center" }}>
          <Chip tone={TONE[view.tone] ?? "line"}>{view.badge}</Chip>
          {view.countdown && <span className="cap">{view.countdown}</span>}
        </div>
        <h2 className="v2-h2 mt-8">{view.title}</h2>
        <p className="p mt-8">{view.detail}</p>
      </header>

      {result && (
        <div className="v2-notice v2-notice--success mt-12" role="status" data-refund-result={result.status}>
          <b>환불을 신청했어요 · {formatKrw(result.refunded_krw)}</b>
          <span>
            {result.refund_request?.real_refund
              ? "결제사 취소가 확인됐어요. 카드사 반영까지 3~5영업일 걸릴 수 있어요."
              : "테스트 결제(모의) 환불로 기록했어요. 실제 카드 승인·청구는 일어나지 않아요."}
          </span>
        </div>
      )}

      {reqError && (
        <div className="v2-notice v2-notice--amber mt-12" role="alert" data-refund-error="true">
          <b>환불을 처리하지 못했어요</b>
          <span>{reqError}</span>
        </div>
      )}

      <section className="set mt-16" aria-label="결제 정보">
        <div className="sr2">
          <span className="tx">
            <b>{e.payment_id}</b>
            <span>{e.paid_at ? `결제 승인 ${formatDate(e.paid_at)}` : "결제 승인 전"}</span>
          </span>
          <span style={{ textAlign: "right", flex: "none" }}>
            <b className="num" style={{ display: "block", fontSize: 16, fontWeight: 800 }}>{formatKrw(e.amount_krw)}</b>
            <Chip tone={e.status === "paid" ? "forest" : "amber"} sm>{e.status_label || e.status}</Chip>
          </span>
        </div>
        <div className="sr2">
          <span className="tx"><b>환불 가능 금액</b><span>이미 환불 {formatKrw(e.refunded_krw)}</span></span>
          <b className="num" style={{ fontSize: 16, fontWeight: 800 }}>{view.amountLabel ?? "0원"}</b>
        </div>
        <div className="sr2">
          <span className="tx">
            <b>유료 결과 열람</b>
            <span>
              {e.content.viewed
                ? `열람함 · ${view.viewedAtLabel ?? e.content.viewed_at ?? "시각 미확인"} (${e.content.views ?? 0}회)`
                : "아직 열람하지 않았어요"}
            </span>
          </span>
        </div>
        <div className="sr2">
          <span className="tx"><b>환불 가능 시간</b><span>결제 승인 후 {e.window_minutes}분 안 · 열람 전</span></span>
          <span className="cap">{view.countdown ?? (e.window_closes_at ? `~${formatDate(e.window_closes_at)}` : "—")}</span>
        </div>
      </section>

      <section className="mt-16" aria-labelledby="refund-policy-title">
        <h3 className="grp" id="refund-policy-title">환불 규칙</h3>
        <ul className="p" style={{ paddingLeft: 18, lineHeight: 1.6 }}>
          {REFUND_POLICY_LINES.map((line) => <li key={line}>{line}</li>)}
        </ul>
        <p className="cap mt-8">약관·법무 검토 전 가설이며, 서버가 이 규칙을 코드로 확인해요(정책 버전 {e.policy_version ?? "미확인"}).</p>
      </section>

      <div className="mt-16">
        <button
          type="button"
          className="btn pri"
          style={{ width: "100%" }}
          disabled={!view.canSubmit || busy}
          onClick={() => void submit()}
          data-refund-submit={view.canSubmit && !busy ? "ready" : "disabled"}
        >
          {busy ? "환불 신청 중…" : view.submitLabel}
        </button>
        <p className="cap mt-8">
          열람한 뒤에는 환불할 수 없어요. 결제 오류·중복 결제는{" "}
          <Link className="link" href="/settings/support">문의·신고</Link>로 확인해 주세요.
        </p>
      </div>

      <div className="mt-16">
        <Link className="rowlink" href="/settings/payments">
          <span className="t"><b>결제 내역으로</b><span>결제·환불 기록 보기</span></span>
        </Link>
      </div>
    </>,
  );
}
