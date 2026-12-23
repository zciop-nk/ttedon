"use client";
/** 거래 하나(신청·협의·인계)를 함께 불러온다. 주소의 id는 application_id. */
import { useMarketData } from "@/components/market/market-parts";
import { V2ApiError, v2Api } from "@/lib/v2-api";

export function useDeal(id: string) {
  return useMarketData(async (signal) => {
    const [applications, negotiations, handovers] = await Promise.all([
      v2Api.listApplications({ signal }),
      v2Api.listNegotiations({ signal }),
      v2Api.listHandovers({ signal }),
    ]);
    const application = applications.find((a) => a.application_id === id);
    if (!application) throw new V2ApiError(404, "deal_not_found", "내가 참여한 거래가 아니거나 주소가 바뀌었어요.");
    return {
      application,
      // 서버가 최신순으로 준다. 거절된 뒤 다시 제안하면 가장 최근 것이 지금 협의다
      negotiation: negotiations.find((n) => n.application_id === id) ?? null,
      handover: handovers.find((h) => h.application_id === id) ?? null,
    };
  }, 10000);
}
