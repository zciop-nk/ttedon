// B14 제휴 표시 · B15 제휴 전환 — 제휴 고지 문구, '제휴' 배지, 클릭·예약 기록 흐름.
import type { PartnerOffer, PartnerStats } from "./v2-api.ts";
import { formatKrw } from "./v2-format.ts";

export const PARTNER_DISCLOSURE =
  "'제휴' 표시가 붙은 항목은 떼돈이 업체로부터 수수료를 받을 수 있는 제휴 링크예요. 가격·조건은 업체 안내가 기준이고, 정렬 순서는 제휴 여부와 상관없이 가격 오름차순이에요.";

export const PARTNER_SORT_NOTE = "가격 오름차순 · 제휴 여부는 순위를 바꾸지 않아요";

export type PartnerOfferView = {
  offerId: string;
  title: string;
  vendorLine: string;
  regionLine: string;
  priceLabel: string;
  badge: "제휴" | null;
  disclosure: string | null;
  link: string | null;
  canBook: boolean;
};

/** 목록 항목을 화면 말로. 제휴 항목에는 항상 '제휴' 배지와 고지를 붙인다. */
export function partnerOfferView(offer: PartnerOffer): PartnerOfferView {
  const affiliate = offer.is_affiliate === true;
  const vendor = [offer.vendor_name, offer.district || offer.region].filter(Boolean).join(" · ");
  const region = [offer.region, offer.district, offer.neighborhood].filter(Boolean).join(" ");
  return {
    offerId: offer.offer_id,
    title: offer.title?.trim() || "제휴 혜택",
    vendorLine: vendor || "업체 정보 없음",
    regionLine: region || "지역 정보 없음",
    priceLabel: typeof offer.price === "number" ? formatKrw(offer.price) : "가격 문의",
    badge: affiliate ? "제휴" : null,
    disclosure: affiliate ? PARTNER_DISCLOSURE : null,
    link: offer.link && /^https?:\/\//.test(offer.link) ? offer.link : null,
    canBook: true,
  };
}

/** 예약 기록 멱등키 — 같은 버튼 한 번 누름을 두 번 보내도 1건으로 합쳐진다. */
export function bookingKey(offerId: string, visitorId: string): string {
  const rand = Math.floor(Math.random() * 1_000_000_000).toString(36);
  return `bk-${offerId}-${visitorId}-${Date.now().toString(36)}-${rand}`.slice(0, 120);
}

export type PartnerApi = {
  recordPartnerClick: (offerId: string, input: { visitor_id?: string; source?: string }) => Promise<unknown>;
  recordPartnerBooking: (offerId: string, input: { visitor_id?: string; idempotency_key?: string; note?: string }) => Promise<unknown>;
};

export type PartnerActionResult = { ok: boolean; recorded: boolean; message: string };

/** 업체 링크 클릭: 클릭 기록을 먼저 남기고 링크를 연다. 기록이 실패해도 링크는 연다. */
export async function openPartnerOffer(
  api: PartnerApi,
  offer: PartnerOffer,
  visitorId: string,
  open: (url: string) => void,
): Promise<PartnerActionResult> {
  const view = partnerOfferView(offer);
  if (!view.link) return { ok: false, recorded: false, message: "업체 링크가 없어요" };
  let recorded = false;
  try {
    await api.recordPartnerClick(offer.offer_id, { visitor_id: visitorId, source: "market_partners" });
    recorded = true;
  } catch {
    // 기록 실패가 링크 이동을 막지 않는다
  }
  open(view.link);
  return {
    ok: true,
    recorded,
    message: recorded ? "제휴 클릭을 기록하고 업체 페이지를 열었어요" : "업체 페이지를 열었어요(클릭 기록은 실패)",
  };
}

/** 예약 기록: 눌렀을 때 예약을 1건 남긴다(멱등키). */
export async function recordPartnerBooking(
  api: PartnerApi,
  offer: PartnerOffer,
  visitorId: string,
  idempotencyKey: string,
  note?: string,
): Promise<PartnerActionResult> {
  try {
    const out = (await api.recordPartnerBooking(offer.offer_id, {
      visitor_id: visitorId,
      idempotency_key: idempotencyKey,
      ...(note?.trim() ? { note: note.trim() } : {}),
    })) as { duplicate?: boolean } | null;
    return {
      ok: true,
      recorded: true,
      message: out?.duplicate ? "이미 예약으로 기록돼 있어요" : "예약을 기록했어요. 업체 예약 확인은 업체 안내를 따라 주세요",
    };
  } catch {
    return { ok: false, recorded: false, message: "예약 기록을 남기지 못했어요. 잠시 뒤 다시 시도해 주세요" };
  }
}

export function statsLabel(stats: PartnerStats | null | undefined): string {
  if (!stats) return "기록 불러오는 중";
  const rate = stats.conversion_rate === null || stats.conversion_rate === undefined ? "—" : `${(stats.conversion_rate * 100).toFixed(1)}%`;
  return `클릭 ${stats.clicks} · 예약 ${stats.bookings} · 전환율 ${rate}`;
}
