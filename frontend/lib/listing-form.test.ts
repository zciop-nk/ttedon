import assert from "node:assert/strict";
import { test } from "node:test";
import { EMPTY_LISTING, listingInput } from "./listing-form.ts";

const base = { ...EMPTY_LISTING, industry: "헬스", region: " 서울 금천구 " };
const invalid = (f: Partial<typeof base>) => {
  const r = listingInput({ ...base, ...f }, "2026-12-23");
  return "invalid" in r ? r.invalid : null;
};

test("비운 칸은 보내지 않고 동의하지 않으면 초안으로 보낸다", () => {
  const r = listingInput(base, "2026-12-23");
  assert.ok("body" in r);
  assert.deepEqual(JSON.parse(JSON.stringify(r.body)), { industry: "헬스", region: "서울 금천구", transfer_fee_known: false, publish_consent: false });
});

test("시설 위치는 약 1km 격자로 줄여 보내고, 누르지 않으면 보내지 않는다", () => {
  const r = listingInput({ ...base, spot: { lat: 37.456912, lng: 126.895631 } }, "2026-12-23");
  assert.ok("body" in r);
  assert.deepEqual([r.body.lat, r.body.lng], [37.46, 126.9]);
  const none = listingInput(base, "2026-12-23");
  assert.ok("body" in none && !("lat" in none.body));
});

test("양도비 0원은 '모름'이 아니라 확인된 0원으로 보낸다", () => {
  const r = listingInput({ ...base, fee: "0", price: "300000", publish: true }, "2026-12-23");
  assert.ok("body" in r);
  assert.equal(r.body.transfer_fee, 0);
  assert.equal(r.body.transfer_fee_known, true);
  assert.equal(r.body.publish_consent, true);
});

test("맞지 않는 값은 보내기 전에 막는다", () => {
  assert.match(invalid({ industry: "" }) ?? "", /업종/);
  assert.match(invalid({ region: " " }) ?? "", /지역/);
  assert.match(invalid({ remaining: "11", total: "10" }) ?? "", /남은 횟수/);
  assert.match(invalid({ total: "0" }) ?? "", /총 횟수/);
  assert.match(invalid({ expires: "2026-12-22" }) ?? "", /만료/);
  assert.match(invalid({ publish: true }) ?? "", /희망가/);
  assert.equal(invalid({ expires: "2026-12-23" }), null);
});
