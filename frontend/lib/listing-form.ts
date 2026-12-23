/** 매물 등록 폼 → ListingIn 본문. 비운 칸은 보내지 않고, 모르는 값을 0으로 채우지 않는다. */
import type { ListingInput } from "./v2-api.ts";

export type ListingForm = {
  industry: string; region: string; district: string; business: string; branch: string;
  remaining: string; total: string; price: string; original: string; expires: string; fee: string;
  description: string; publish: boolean;
  /** 시설의 대략 위치. 판매자가 버튼을 눌렀을 때만 채운다 */
  spot: { lat: number; lng: number } | null;
};

/** 정확한 위치를 보내지 않도록 기기에서 먼저 약 1km 격자로 줄인다. */
export function coarseSpot(lat: number, lng: number): { lat: number; lng: number } {
  return { lat: Number(lat.toFixed(2)), lng: Number(lng.toFixed(2)) };
}

export const EMPTY_LISTING: ListingForm = {
  industry: "", region: "", district: "", business: "", branch: "", remaining: "", total: "", price: "", original: "", expires: "", fee: "", description: "", publish: false, spot: null,
};

const MAX_WON = 1_000_000_000;

export function listingInput(f: ListingForm, today: string): { body: ListingInput } | { invalid: string } {
  if (!f.industry) return { invalid: "업종을 골라 주세요." };
  if (!f.region.trim()) return { invalid: "지역을 적어 주세요 (예: 서울 금천구)." };
  const num = (v: string) => (v.trim() === "" ? undefined : Number(v));
  const remaining = num(f.remaining), total = num(f.total), price = num(f.price), original = num(f.original), fee = num(f.fee);
  if ([remaining, total, price, original, fee].some((n) => n !== undefined && (!Number.isInteger(n) || n < 0))) return { invalid: "횟수와 금액은 숫자만 적어 주세요." };
  if ([price, original, fee].some((n) => n !== undefined && n > MAX_WON)) return { invalid: "금액이 너무 커요. 원 단위로 다시 확인해 주세요." };
  if (total === 0) return { invalid: "총 횟수는 1회 이상이어야 해요." };
  if (total !== undefined && remaining !== undefined && remaining > total) return { invalid: "남은 횟수가 총 횟수보다 많아요." };
  if (f.expires && f.expires < today) return { invalid: "이미 만료된 이용권은 올릴 수 없어요." };
  if (f.publish && price === undefined) return { invalid: "공개하려면 희망가를 적어 주세요. 희망가가 있어야 가격을 협의할 수 있어요." };
  const text = (v: string) => v.trim() || undefined;
  return {
    body: {
      industry: f.industry,
      region: f.region.trim(),
      district: text(f.district),
      business_name: text(f.business),
      branch: text(f.branch),
      remaining_sessions: remaining,
      total_sessions: total,
      price,
      original_price: original,
      expires_on: f.expires || undefined,
      transfer_fee: fee,
      transfer_fee_known: fee !== undefined,
      description: text(f.description),
      publish_consent: f.publish,
      ...(f.spot ? coarseSpot(f.spot.lat, f.spot.lng) : {}),
    },
  };
}
