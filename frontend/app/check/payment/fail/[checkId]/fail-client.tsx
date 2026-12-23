"use client";
/**
 * /check/payment/fail/[checkId] — PG 결제창에서 실패·취소로 돌아온 화면.
 * URL의 code·message(있으면)를 그대로 읽어 이유를 보여 주고, 다시 시도·점검 화면 복귀를 안내한다.
 * 여기서는 어떤 결제 상태도 바꾸지 않는다(승인된 결제가 없으면 잠금은 그대로 잠겨 있다).
 */
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { V2Shell } from "@/components/v2";
import { describeCheckoutError, parsePaymentReturn } from "@/lib/checkout-flow";

export function PaymentFailClient({ checkId }: { checkId: string }) {
  const search = useSearchParams();
  // 이 화면은 실패 복귀 전용이라 kind와 상관없이 code·message·주문번호만 읽는다.
  const ret = parsePaymentReturn(search.toString());
  const info = describeCheckoutError({
    code: ret.code ?? "payment_not_completed",
    detail: ret.message ?? undefined,
  });
  const backHref = `/check?check_id=${encodeURIComponent(checkId)}`;

  return (
    <V2Shell where="결제 실패">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">결제 실패</span>
        <h1 className="v2-h1">결제가 완료되지 않았어요</h1>
        <p className="v2-lead">
          결제창을 닫았거나 결제가 취소·실패했어요. 돈은 빠지지 않았고, 잠긴 항목은 그대로 잠겨 있어요.
        </p>
      </header>

      <div className="v2-notice v2-notice--amber" role="alert" data-payment-result="fail" data-error-code={info.code}>
        <b>{info.title}</b>
        <span>{info.detail}</span>
      </div>

      {ret.message && (
        <p className="v2-cap v2-mt8">결제사 안내: {ret.message}</p>
      )}
      {ret.code && <p className="v2-micro">오류 코드: {ret.code}</p>}
      {ret.paymentId && <p className="v2-micro">주문 번호: {ret.paymentId}</p>}

      <p className="v2-p v2-mt12">
        카드 승인 내역이 보이지 않는다면 실제로 결제되지 않았어요. 아래에서 다시 시도하거나, 결제 내역이 걱정되면
        카드사에 확인해 주세요.
      </p>

      <div className="v2-row v2-mt16">
        <Link className="v2-btn" href={backHref}>
          다시 시도
        </Link>
        <Link className="v2-btn v2-btn--outline" href="/">
          홈으로
        </Link>
      </div>
    </V2Shell>
  );
}
