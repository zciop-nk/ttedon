"use client";
// /passes/[id]/balance — 복합 이용권 계산 (F01-04). 계산은 서버(GET /api/passes/{id}/balance)가 해요.
import { ProductShell } from "@/components/product-shell";
import { PassBalanceBody } from "@/components/pass-balance";

export function BalanceClient({ id }: { id: string }) {
  return (
    <ProductShell current="/passes" back={`/passes/${encodeURIComponent(id)}`} title="복합 이용권 계산">
      <p className="p mt-8">
        횟수와 기간을 섞은 이용권은 둘 중 먼저 끝나는 조건까지만 쓸 수 있어요. 지금 남은 조건을 함께 계산했어요.
      </p>
      <PassBalanceBody passId={id} />
    </ProductShell>
  );
}
