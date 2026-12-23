import assert from "node:assert/strict";
import { test } from "node:test";
import {
  buildListingInput,
  emptyListingDraft,
  formatWon,
  listingAsks,
  listingDraftProblem,
  listingRows,
  showListingIntake,
  transferFeeNote,
} from "./check-listing.ts";
import { createV2Api, type CheckListing } from "./v2-api.ts";

const listing: CheckListing = {
  vendor: "B필라테스 강남점",
  amount: 150000,
  amount_label: null,
  transfer_fee: 30000,
  remaining: "잔여 10회 · 2027-01-31까지",
  sources: { vendor: "text", amount: "text", remaining: "text" },
  missing: [],
  asks: [],
  override_errors: {},
  link_detected: false,
  external_link_opened: false,
  link_note: null,
  is_listing: true,
  note: "글에서 찾은 값은 확인이 필요해요.",
};

const missingListing: CheckListing = {
  ...listing,
  vendor: null,
  amount: null,
  sources: { vendor: null, amount: null, remaining: "text" },
  missing: ["vendor", "amount"],
  asks: [
    { field: "vendor", label: "업체", question: "어느 업체(센터) 매물인가요?", why: "업체를 알면 좋아요" },
    { field: "amount", label: "금액", question: "매물 금액(양도가)은 얼마인가요?", why: "금액을 알면 좋아요" },
  ],
};

test("뽑은 세 칸을 값·출처와 함께 보여 준다", () => {
  const rows = listingRows(listing);
  assert.deepEqual(
    rows.map((r) => [r.key, r.label, r.value, r.sourceLabel, r.missing]),
    [
      ["vendor", "업체", "B필라테스 강남점", "글에서 찾음", false],
      ["amount", "금액", "150,000원", "글에서 찾음", false],
      ["remaining", "남은 기간·횟수", "잔여 10회 · 2027-01-31까지", "글에서 찾음", false],
    ],
  );
  assert.equal(transferFeeNote(listing), "양도비 30,000원 별도");
  assert.equal(formatWon(null), "");
  assert.equal(formatWon(0), "0원");
});

test("못 뽑은 칸은 빠진 칸으로 표시하고 묻는 말을 돌려준다", () => {
  const rows = listingRows(missingListing);
  assert.equal(rows[0].value, "");
  assert.equal(rows[0].missing, true);
  assert.equal(rows[0].sourceLabel, "빠진 칸");
  assert.equal(rows[2].missing, false);
  assert.deepEqual(listingAsks(missingListing).map((a) => a.field), ["vendor", "amount"]);
  assert.equal(showListingIntake(missingListing), true);
  assert.equal(showListingIntake(null), false);
});

test("사용자가 채운 값은 비어 있지 않은 칸만 보낸다", () => {
  const draft = { ...emptyListingDraft(), vendor: " 민지 필라테스 ", amount: "15만원" };
  assert.deepEqual(buildListingInput(draft), { vendor: "민지 필라테스", amount: "15만원" });
  assert.equal(buildListingInput(emptyListingDraft()), undefined);
  assert.equal(listingDraftProblem(emptyListingDraft(), missingListing), "빠진 칸에 답을 적어 주세요.");
  assert.equal(listingDraftProblem({ ...emptyListingDraft(), remaining: "잔여 5회" }, missingListing), "빠진 칸 중 하나는 적어 주세요.");
  assert.equal(listingDraftProblem({ ...emptyListingDraft(), vendor: "민지 필라테스" }, missingListing), "");
});

test("점검 응답의 listing을 읽고, 없으면 빈 결과로 안전하게 받는다", async () => {
  const raw = {
    check_id: "chk-1",
    source: "text",
    summary: { overall: "green", headline: "", caution_count: 0, red_count: 0, amber_count: 0, green_count: 0, confirmed_count: 0, estimated_count: 0 },
    items: [],
    listing: {
      vendor: "B필라테스 강남점",
      amount: 150000,
      transfer_fee: 30000,
      remaining: "잔여 10회",
      sources: { vendor: "text", amount: "label", remaining: "user" },
      missing: [],
      asks: [],
      override_errors: {},
      link_detected: false,
      external_link_opened: false,
      is_listing: true,
    },
  };
  const fetch = async () => new Response(JSON.stringify(raw), { status: 201 });
  const client = createV2Api({ baseUrl: "http://backend.test", fetch });
  const view = await client.analyzeCheck({ text: "x" });
  assert.equal(view.listing.vendor, "B필라테스 강남점");
  assert.equal(view.listing.amount, 150000);
  assert.deepEqual(view.listing.sources, { vendor: "text", amount: "label", remaining: "user" });
  assert.equal(view.listing.note, "");

  const legacy = { ...raw, listing: undefined };
  const legacyClient = createV2Api({ baseUrl: "http://backend.test", fetch: async () => new Response(JSON.stringify(legacy), { status: 201 }) });
  const old = await legacyClient.analyzeCheck({ text: "x" });
  assert.deepEqual(old.listing.missing, []);
  assert.equal(old.listing.vendor, null);
  assert.equal(showListingIntake(old.listing), false);
});

test("빠진 칸을 채워 다시 점검하면 listing 값을 본문·파일에 함께 싣는다", async () => {
  const calls: { url: string; init: RequestInit }[] = [];
  const fetch = async (url: string, init: RequestInit = {}) => {
    calls.push({ url, init });
    return new Response(JSON.stringify({ check_id: "chk-2", source: "text", summary: { overall: "green" }, items: [] }), { status: 201 });
  };
  const client = createV2Api({ baseUrl: "http://backend.test", fetch });
  await client.analyzeCheck({ text: "양도", listing: { vendor: "민지 필라테스", amount: "15만원" } });
  const body = JSON.parse(String(calls[0].init.body));
  assert.deepEqual(body.listing, { vendor: "민지 필라테스", amount: "15만원" });

  const file = new File(["x"], "listing.pdf", { type: "application/pdf" });
  await client.analyzeCheckFile(file, { listing: { vendor: "민지 필라테스", amount: 150000, remaining: "잔여 10회" } });
  const form = calls[1].init.body as FormData;
  assert.equal(form.get("listing_vendor"), "민지 필라테스");
  assert.equal(form.get("listing_amount"), "150000");
  assert.equal(form.get("listing_remaining"), "잔여 10회");
});
