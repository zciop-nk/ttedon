import assert from "node:assert/strict";
import { test } from "node:test";
import { PARTNER_DISCLOSURE, bookingKey, openPartnerOffer, partnerOfferView, recordPartnerBooking, statsLabel } from "./partner-offers.ts";
import type { PartnerOffer } from "./v2-api.ts";

const offer: PartnerOffer = {
  offer_id: "pof-1",
  vendor_name: "연남 필라테스",
  title: "20회 체험권",
  industry: "필라테스",
  region: "마포구",
  district: "마포구",
  neighborhood: "연남동",
  price: 500000,
  link: "https://partner.example.com/x",
  is_affiliate: true,
  affiliate_label: "제휴",
  label: "제휴",
};

test("제휴 항목에는 항상 '제휴' 배지와 수수료 고지가 붙는다", () => {
  const view = partnerOfferView(offer);
  assert.equal(view.badge, "제휴");
  assert.equal(view.disclosure, PARTNER_DISCLOSURE);
  assert.match(view.disclosure ?? "", /수수료/);
  assert.match(view.priceLabel, /500,000원/);
  assert.equal(view.vendorLine, "연남 필라테스 · 마포구");
  assert.equal(view.link, "https://partner.example.com/x");

  const organic = partnerOfferView({ ...offer, offer_id: "pof-2", is_affiliate: false, affiliate_label: null, label: null });
  assert.equal(organic.badge, null);
  assert.equal(organic.disclosure, null);

  // http(s)가 아닌 링크는 열 수 있는 링크로 쓰지 않는다
  const unsafe = partnerOfferView({ ...offer, link: "javascript:alert(1)" });
  assert.equal(unsafe.link, null);
});

test("클릭은 기록을 먼저 남기고 링크를 연다 — 기록이 실패해도 링크는 연다", async () => {
  const calls: unknown[] = [];
  const opened: string[] = [];
  const api = {
    recordPartnerClick: async (id: string, input: { visitor_id?: string; source?: string }) => {
      calls.push({ id, ...input });
      return {};
    },
    recordPartnerBooking: async () => ({}),
  };
  const ok = await openPartnerOffer(api, offer, "v-1", (url) => opened.push(url));
  assert.equal(ok.ok, true);
  assert.equal(ok.recorded, true);
  assert.deepEqual(calls, [{ id: "pof-1", visitor_id: "v-1", source: "market_partners" }]);
  assert.deepEqual(opened, ["https://partner.example.com/x"]);

  const failing = { ...api, recordPartnerClick: async () => { throw new Error("down"); } };
  const out = await openPartnerOffer(failing, offer, "v-1", (url) => opened.push(url));
  assert.equal(out.ok, true);
  assert.equal(out.recorded, false);
  assert.equal(opened.length, 2);

  const noLink = await openPartnerOffer(api, { ...offer, link: null }, "v-1", () => {});
  assert.equal(noLink.ok, false);
});

test("예약 기록은 멱등키로 중복을 합치고 실패를 정직하게 알린다", async () => {
  const sent: unknown[] = [];
  const api = {
    recordPartnerClick: async () => ({}),
    recordPartnerBooking: async (id: string, input: { visitor_id?: string; idempotency_key?: string; note?: string }) => {
      sent.push({ id, ...input });
      return { duplicate: false };
    },
  };
  const key = bookingKey("pof-1", "v-1");
  assert.match(key, /^bk-pof-1-v-1-/);
  const ok = await recordPartnerBooking(api, offer, "v-1", key, " 토요일 오전 ");
  assert.equal(ok.ok, true);
  assert.deepEqual(sent[0], { id: "pof-1", visitor_id: "v-1", idempotency_key: key, note: "토요일 오전" });
  assert.match(ok.message, /예약을 기록/);

  const dup = await recordPartnerBooking({ ...api, recordPartnerBooking: async () => ({ duplicate: true }) }, offer, "v-1", key);
  assert.match(dup.message, /이미 예약/);
  const fail = await recordPartnerBooking({ ...api, recordPartnerBooking: async () => { throw new Error("down"); } }, offer, "v-1", key);
  assert.equal(fail.ok, false);

  assert.match(statsLabel({ offer_id: "pof-1", clicks: 4, unique_click_visitors: 3, bookings: 1, conversion_rate: 0.25 }), /클릭 4 · 예약 1 · 전환율 25.0%/);
  assert.equal(statsLabel(null), "기록 불러오는 중");
});
