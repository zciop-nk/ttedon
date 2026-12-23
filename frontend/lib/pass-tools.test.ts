import test from "node:test";
import assert from "node:assert/strict";
import {
  balanceKindLabel,
  balanceTone,
  bundleSummary,
  countText,
  highlightParts,
  limitingTone,
  pauseRangeLabel,
  pauseStatusTone,
  remainingPct,
  safeDownloadName,
  vendorMetricText,
  vendorTitle,
  type VendorCompareVendor,
} from "./pass-tools.ts";

test("복합 이용권 라벨과 상태 색", () => {
  assert.equal(balanceKindLabel("hybrid"), "복합 이용권");
  assert.equal(balanceKindLabel("count"), "횟수제");
  assert.equal(balanceKindLabel("기간제"), "이용권");
  assert.equal(balanceTone("active"), "forest");
  assert.equal(balanceTone("paused"), "amber");
  assert.equal(balanceTone("expired_with_remaining"), "coral");
  assert.equal(balanceTone("done"), "line");
  assert.equal(limitingTone("count"), "coral");
  assert.equal(limitingTone("period"), "amber");
  assert.equal(limitingTone("unknown"), "line");
});

test("남은 횟수 비율과 표기는 모르는 값을 지어내지 않는다", () => {
  assert.equal(remainingPct(5, 20), 25);
  assert.equal(remainingPct(null, 20), null);
  assert.equal(remainingPct(5, 0), null);
  assert.equal(remainingPct(30, 20), 100);
  assert.equal(countText(1200, "원"), "1,200원");
  assert.equal(countText(null, "회"), "확인 필요");
});

test("휴회·연장 표기", () => {
  assert.equal(
    pauseRangeLabel({ kind: "pause", starts_on: "2026-12-24", ends_on: "2027-01-06", days: 14 }),
    "2026-12-24 ~ 2027-01-06 · 14일",
  );
  assert.equal(pauseRangeLabel({ kind: "extension", starts_on: null, ends_on: null, days: 7 }), "만료일 +7일");
  assert.equal(pauseStatusTone("active"), "amber");
  assert.equal(pauseStatusTone("scheduled"), "forest");
  assert.equal(pauseStatusTone("canceled"), "line");
});

test("업체 비교 칸: 표본이 없으면 순위를 지어내지 않는다", () => {
  const base: VendorCompareVendor = {
    vendor_id: "ven-1",
    name: "A필라테스",
    branch: "연남점",
    industry: "필라테스",
    region: "서울 마포구",
    district: "마포구",
    neighborhood: "연남동",
    business_status: "unknown",
    business_status_label: "미확인",
    business_status_checked: false,
    price: {
      count: 0,
      median: null,
      min: null,
      max: null,
      median_per_session: null,
      per_session_count: 0,
      latest_observed_on: null,
      public_sample_count: 0,
      verified_report_count: 0,
      sufficient_for_rank: false,
    },
    transfer: { listing_count: 0, lowest_price: null, lowest_price_per_session: null },
    my_passes: [],
    my_pass_count: 0,
    rankable: false,
    badges: [],
  };
  assert.equal(vendorTitle(base), "A필라테스 연남점");
  assert.equal(vendorMetricText(base, "business_status"), "미확인");
  assert.equal(vendorMetricText(base, "sample_count"), "모인 가격 없음");
  assert.equal(vendorMetricText(base, "median_price"), "모인 가격 없음");
  assert.equal(vendorMetricText(base, "median_per_session"), "모인 가격 없음");
  assert.equal(vendorMetricText(base, "listing_count"), "없음");
  assert.equal(vendorMetricText(base, "my_pass_count"), "없음");
  assert.equal(vendorMetricText(base, "etc"), "—");

  const withData: VendorCompareVendor = {
    ...base,
    price: { ...base.price, count: 3, median: 1000000, median_per_session: 28571, sufficient_for_rank: true },
    transfer: { listing_count: 2, lowest_price: 600000, lowest_price_per_session: 50000 },
    my_pass_count: 1,
  };
  assert.equal(vendorMetricText(withData, "sample_count"), "가격 3건");
  assert.equal(vendorMetricText(withData, "median_price"), "1,000,000원");
  assert.equal(vendorMetricText(withData, "median_per_session"), "28,571원");
  assert.equal(vendorMetricText(withData, "listing_count"), "2건");
  assert.equal(vendorMetricText(withData, "my_pass_count"), "1장");
});

test("검색 스니펫 강조 구간을 안전하게 자른다", () => {
  const parts = highlightParts("계약서 위약금 조항", [[4, 7], [4, 6], [99, 120]]);
  assert.deepEqual(parts, [
    { text: "계약서 ", hit: false },
    { text: "위약금", hit: true },
    { text: " 조항", hit: false },
  ]);
  assert.deepEqual(highlightParts("", []), [{ text: "", hit: false }]);
  assert.deepEqual(highlightParts("원문", [[-5, 1]]), [
    { text: "원", hit: true },
    { text: "문", hit: false },
  ]);
});

test("증빙 묶음 요약과 내려받기 파일 이름", () => {
  assert.equal(
    bundleSummary({ item_count: 3, scope_label: "이용권", created_at: "2026-12-23T10:00:00+09:00" }),
    "증빙 3개 · 이용권 · 2026-12-23",
  );
  assert.equal(safeDownloadName("ttedon-evidence-bundle-abc.zip"), "ttedon-evidence-bundle-abc.zip");
  assert.equal(safeDownloadName("../../evil/증빙.z ip"), "증빙.z_ip");
  assert.equal(safeDownloadName(null), "ttedon-evidence.zip");
  assert.equal(safeDownloadName("   "), "ttedon-evidence.zip");
});
