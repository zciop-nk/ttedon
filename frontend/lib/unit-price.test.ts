import assert from "node:assert/strict";
import { test } from "node:test";
import { unitCompareText, unitPriceQuery, type UnitComparison } from "./unit-price.ts";

const base: UnitComparison = { own: 9000, status: "ok", market_median: 10000, sample_count: 4 };

test("하루 단가가 시세보다 싸면 비율을 보여 준다", () => {
  assert.equal(unitCompareText({ ...base, position: "below_median", diff_from_median_pct: -10 }), "시세 10,000원보다 10% 싸요");
  assert.equal(unitCompareText({ ...base, own: 12000, market_median: 10000, position: "above_median", diff_from_median_pct: 20 }), "시세 10,000원보다 20% 비싸요");
  assert.equal(unitCompareText({ ...base, own: 10000, position: "at_median", diff_from_median_pct: 0 }), "시세 중앙값 10,000원과 같아요");
});

test("표본 3건 미만이면 중앙값만 참고로 말한다", () => {
  const text = unitCompareText({ own: 9000, status: "sample_too_small", market_median: 10000, sample_count: 1 });
  assert.match(text, /참고 중앙값 10,000원/);
  assert.match(text, /표본 1건/);
  assert.equal(unitCompareText({ own: 9000, status: "insufficient_data", market_median: null, sample_count: 0 }), "비교할 표본이 아직 없어요");
  assert.equal(unitCompareText({ own: null, status: "not_computed", market_median: null, sample_count: 0 }), "계산할 수 없어요");
});

test("단위 가격 비교 주소에 입력값을 담는다", () => {
  assert.equal(
    unitPriceQuery({ price: 270000, expiresOn: "2027-01-31", industry: "필라테스", region: "마포구 연남동" }),
    "price=270000&expires_on=2027-01-31&industry=%ED%95%84%EB%9D%BC%ED%85%8C%EC%8A%A4&region=%EB%A7%88%ED%8F%AC%EA%B5%AC+%EC%97%B0%EB%82%A8%EB%8F%99",
  );
  assert.equal(unitPriceQuery({ price: 300000, durationDays: "30", remainingSessions: "18" }), "price=300000&duration_days=30&remaining_sessions=18");
});
