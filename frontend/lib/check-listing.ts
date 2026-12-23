/** /check 화면의 외부 매물 입력(B02) 도우미 — 뽑은 칸 표시와 빠진 칸 채우기 값 정리. */
import type { CheckListing, CheckListingInput } from "./v2-api.ts";

export type ListingKey = "vendor" | "amount" | "remaining";
export type ListingSource = "found_label" | "found_text" | "found_fields" | "user" | "missing";

export type ListingRow = {
  key: ListingKey;
  label: string;
  value: string;
  source: ListingSource;
  sourceLabel: string;
  missing: boolean;
};

export const LISTING_LABELS: Record<ListingKey, string> = {
  vendor: "업체",
  amount: "금액",
  remaining: "남은 기간·횟수",
};

const SOURCE_LABEL: Record<ListingSource, string> = {
  found_label: "글에서 찾음",
  found_text: "글에서 찾음",
  found_fields: "문서에서 찾음",
  user: "직접 입력",
  missing: "빠진 칸",
};

export function formatWon(amount: number | null | undefined): string {
  if (amount == null || !Number.isFinite(amount)) return "";
  return `${Math.round(amount).toLocaleString("ko-KR")}원`;
}

function rowSource(listing: CheckListing, key: ListingKey): ListingSource {
  const src = listing.sources?.[key];
  if (src === "user") return "user";
  if (src === "label") return "found_label";
  if (src === "fields") return "found_fields";
  if (src === "text") return "found_text";
  return "missing";
}

/** 매물에서 뽑은 세 칸(업체·금액·남은 기간·횟수). 뽑지 못한 칸은 값이 빈 문자열이고 missing=true. */
export function listingRows(listing: CheckListing): ListingRow[] {
  const values: Record<ListingKey, string> = {
    vendor: listing.vendor ?? "",
    amount: formatWon(listing.amount),
    remaining: listing.remaining ?? "",
  };
  return (["vendor", "amount", "remaining"] as ListingKey[]).map((key) => {
    const value = values[key];
    const missing = !value;
    const source: ListingSource = missing ? "missing" : rowSource(listing, key);
    return { key, label: LISTING_LABELS[key], value, source, sourceLabel: SOURCE_LABEL[source], missing };
  });
}

/** 양도비가 따로 적혀 있으면 금액 옆에 덧붙일 말. */
export function transferFeeNote(listing: Pick<CheckListing, "transfer_fee">): string {
  return listing.transfer_fee != null ? `양도비 ${formatWon(listing.transfer_fee)} 별도` : "";
}

/** 이 매물 입력 결과를 화면에 보여 줄지. 매물 신호가 조금이라도 있거나, 칸이 덜 찼으면 보여 준다. */
export function showListingIntake(listing: CheckListing | null | undefined): boolean {
  if (!listing) return false;
  return Boolean(
    listing.is_listing ||
      listing.link_detected ||
      listing.vendor ||
      listing.amount != null ||
      listing.remaining ||
      listing.transfer_fee != null ||
      listing.asks.length > 0,
  );
}

/** 빠진 칸에 대한 물음과 이미 적은 사용자 입력을 합친다(정답·결론을 지어내지 않는다). */
export function listingAsks(listing: CheckListing): CheckListing["asks"] {
  return listing.asks.filter((a) => a.field && a.question);
}

export type ListingDraft = { vendor: string; amount: string; remaining: string };

export function emptyListingDraft(): ListingDraft {
  return { vendor: "", amount: "", remaining: "" };
}

/** 비어 있지 않은 칸만 서버로 보낼 값으로 만든다. 금액은 문자열 그대로 보내 서버가 '15만원'도 읽는다. */
export function buildListingInput(draft: ListingDraft): CheckListingInput | undefined {
  const out: CheckListingInput = {};
  if (draft.vendor.trim()) out.vendor = draft.vendor.trim();
  if (draft.amount.trim()) out.amount = draft.amount.trim();
  if (draft.remaining.trim()) out.remaining = draft.remaining.trim();
  return Object.keys(out).length ? out : undefined;
}

/** 다시 점검하기 전에 클라이언트에서 걸러 낼 문제. 없으면 빈 문자열. */
export function listingDraftProblem(draft: ListingDraft, listing: CheckListing): string {
  if (!buildListingInput(draft)) return "빠진 칸에 답을 적어 주세요.";
  const answered = listing.missing.some((key) => {
    const k = key as ListingKey;
    return k === "vendor" || k === "amount" || k === "remaining" ? Boolean(draft[k].trim()) : false;
  });
  return answered ? "" : "빠진 칸 중 하나는 적어 주세요.";
}
