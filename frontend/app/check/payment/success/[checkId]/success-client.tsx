"use client";
/**
 * /check/payment/success/[checkId] — PG 결제창에서 성공으로 돌아온 화면.
 *
 * 1. URL 파라미터(orderId/paymentId · paymentKey · amount)를 읽는다. code가 있으면 실패로 본다.
 * 2. POST /api/billing/payments/{id}/confirm 으로 PG 승인을 서버에 확인시킨다(금액은 서버 주문이 기준).
 * 3. POST /api/check/{checkId}/unlock {payment_id} 로 잠금을 연다(실결제 게이트가 다시 검증).
 * 4. 결과를 보여 주고 열린 리포트로 이어 준다. 실패·미승인이면 다시 확인 버튼을 안내한다.
 * 어떤 경우에도 서버가 paid를 확인하기 전에는 결제 완료라고 표시하지 않는다.
 */
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { SignalBadge, V2Shell } from "@/components/v2";
import { ReportPdfButton } from "../../../report-pdf-button";
import { CHECKOUT_EXPERIMENT } from "@/lib/experiments";
import { describeCheckoutError, parsePaymentReturn, type CheckoutErrorInfo } from "@/lib/checkout-flow";
import { shareRefInput } from "@/lib/share-funnel";
import { browserVisitorId } from "@/lib/visitor";
import { describeV2Error, v2Api, V2ApiError, type CheckView } from "@/lib/v2-api";
import { formatDateKo } from "@/lib/v2-format";

type Phase =
  | { kind: "confirming" }
  | { kind: "unlocking"; paymentId: string }
  | { kind: "done"; paymentId: string; view: CheckView }
  | { kind: "error"; paymentId: string | null; error: CheckoutErrorInfo };

export function PaymentSuccessClient({ checkId }: { checkId: string }) {
  const search = useSearchParams();
  const searchString = search.toString();
  const [attempt, setAttempt] = useState(0);
  const [phase, setPhase] = useState<Phase>({ kind: "confirming" });

  useEffect(() => {
    const controller = new AbortController();
    const ret = parsePaymentReturn(searchString);

    void (async () => {
      // 상태 갱신은 마이크로태스크 안에서 한다(렌더 중 동기 setState 경고 방지).
      await Promise.resolve();
      if (controller.signal.aborted) return;

      if (ret.kind !== "success" || !ret.paymentId) {
        setPhase({
          kind: "error",
          paymentId: ret.paymentId,
          error: describeCheckoutError({
            code: ret.code ?? "payment_not_completed",
            detail: ret.message ?? "결제가 취소되었거나 실패했어요. 돌아가서 다시 시도해 주세요.",
          }),
        });
        return;
      }

      const paymentId = ret.paymentId;
      try {
        setPhase({ kind: "confirming" });
        const confirmed = await v2Api.confirmBillingPayment(
          paymentId,
          { payment_key: ret.paymentKey ?? undefined, amount_krw: ret.amountKrw ?? undefined },
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        if (confirmed.status !== "paid") {
          setPhase({
            kind: "error",
            paymentId,
            error: describeCheckoutError({
              code: "payment_pending",
              detail: `결제 상태가 '${confirmed.status}'예요. 잠시 뒤 다시 확인해 주세요.`,
            }),
          });
          return;
        }
        setPhase({ kind: "unlocking", paymentId });
        const view = await v2Api.unlockCheck(
          checkId,
          { payment_id: paymentId, ...shareRefInput(browserVisitorId()) },
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        if (!view.paid) {
          setPhase({
            kind: "error",
            paymentId,
            error: describeCheckoutError({
              code: "payment_pending",
              detail: "결제는 확인됐지만 잠금 해제가 아직 확인되지 않았어요. 다시 확인해 주세요.",
            }),
          });
          return;
        }
        setPhase({ kind: "done", paymentId, view });
        // B10 전환 실험: 결제 확인·잠금 해제까지 끝나면 전환으로 기록한다(실패해도 화면은 그대로).
        void v2Api.recordExperimentConversion(CHECKOUT_EXPERIMENT).catch(() => {});
      } catch (err) {
        if (controller.signal.aborted) return;
        const info =
          err instanceof V2ApiError
            ? describeCheckoutError({ code: err.code, detail: err.message })
            : describeCheckoutError({ code: describeV2Error(err).code, detail: describeV2Error(err).detail });
        setPhase({ kind: "error", paymentId, error: info });
      }
    })();
    return () => controller.abort();
  }, [searchString, checkId, attempt]);

  const backHref = `/check?check_id=${encodeURIComponent(checkId)}`;

  return (
    <V2Shell where="결제 확인">
      {phase.kind === "confirming" && (
        <>
          <header className="v2-pagehead">
            <span className="v2-eyebrow">결제 확인</span>
            <h1 className="v2-h1">결제 승인을 확인하고 있어요</h1>
          </header>
          <div className="v2-state" role="status" aria-live="polite">
            <h2>결제사에 승인을 확인하는 중</h2>
            <p>이 화면을 닫지 말고 잠시만 기다려 주세요.</p>
          </div>
        </>
      )}

      {phase.kind === "unlocking" && (
        <>
          <header className="v2-pagehead">
            <span className="v2-eyebrow">결제 확인</span>
            <h1 className="v2-h1">잠긴 항목을 여는 중이에요</h1>
          </header>
          <div className="v2-state" role="status" aria-live="polite">
            <h2>결제 승인을 확인했어요</h2>
            <p>잠금을 풀고 점검 결과를 준비하고 있어요.</p>
          </div>
        </>
      )}

      {phase.kind === "done" && (
        <>
          <header className="v2-pagehead">
            <span className="v2-eyebrow">결제 완료 · 잠금 해제</span>
            <h1 className="v2-h1">결제가 확인되어 잠긴 항목이 모두 열렸어요</h1>
            <p className="v2-lead">
              계약서 사전 점검 결과 전체를 이제 확인할 수 있어요. 필요하면 공유 점검서를 만들거나 PDF로 저장할 수 있어요.
              리포트나 PDF를 열거나, 공유한 링크가 열리면 그 뒤에는 환불할 수 없어요.
            </p>
          </header>

          <section className="v2-checkout v2-payment-result" data-payment-result="done" aria-labelledby="payment-done-title">
            <div className="v2-sec__head">
              <h2 className="v2-h3" id="payment-done-title">
                결제 확인 내용
              </h2>
              <span className="v2-badge v2-badge--green">결제 완료</span>
            </div>
            <div className="v2-kv">
              <span className="v2-kv__k">결제 번호</span>
              <span className="v2-kv__v v2-num">{phase.paymentId}</span>
            </div>
            <div className="v2-kv">
              <span className="v2-kv__k">열린 항목</span>
              <span className="v2-kv__v">
                {phase.view.items.length}건 모두 볼 수 있어요
              </span>
            </div>
            <div className="v2-kv">
              <span className="v2-kv__k">점검 기준일</span>
              <span className="v2-kv__v">{formatDateKo(phase.view.as_of) || "미확인"}</span>
            </div>

            <div className="v2-row v2-mt12">
              <SignalBadge level={phase.view.summary.overall} />
              <p className="v2-p">{phase.view.summary.headline}</p>
            </div>
            <p className="v2-micro v2-mt8">
              영수증과 결제 내역은 결제사(토스페이먼츠·포트원)에서도 확인할 수 있어요. 환불·청약철회 문의는 안내
              화면의 연락처로 보내 주세요.
            </p>
            <ReportPdfButton checkId={checkId} />
            <div className="v2-row v2-mt12">
              <Link
                className="v2-btn v2-btn--outline v2-btn--sm"
                href={`/settings/payments/${encodeURIComponent(phase.paymentId)}/refund`}
              >
                환불 신청
              </Link>
            </div>
          </section>

          <div className="v2-row v2-mt24">
            <Link className="v2-btn" href={backHref}>
              열린 리포트 보기
            </Link>
            <Link className="v2-btn v2-btn--outline" href="/">
              홈으로
            </Link>
          </div>
        </>
      )}

      {phase.kind === "error" && (
        <>
          <header className="v2-pagehead">
            <span className="v2-eyebrow">결제 확인</span>
            <h1 className="v2-h1">결제를 확인하지 못했어요</h1>
          </header>
          <div className="v2-notice v2-notice--amber" role="alert" data-payment-result="error" data-error-code={phase.error.code}>
            <b>{phase.error.title}</b>
            <span>{phase.error.detail}</span>
          </div>
          <p className="v2-p v2-mt12">
            카드 승인 내역이 보이지 않는다면 돈이 빠지지 않았어요. 잠시 뒤 다시 확인하거나 점검 화면으로 돌아가 다시
            시도해 주세요.
          </p>
          <div className="v2-row v2-mt16">
            {phase.error.retryable && (
              <button
                type="button"
                className="v2-btn"
                onClick={() => {
                  setPhase({ kind: "confirming" });
                  setAttempt((n) => n + 1);
                }}
              >
                다시 확인
              </button>
            )}
            <Link className="v2-btn v2-btn--outline" href={backHref}>
              점검 화면으로 돌아가기
            </Link>
          </div>
        </>
      )}
    </V2Shell>
  );
}
