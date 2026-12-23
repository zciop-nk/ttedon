import assert from "node:assert/strict";
import { test } from "node:test";
import { dDayLabel, formatCount, formatDateKo, formatDateShort, formatKrw, formatUntilKo, formatWeeklyUses } from "./v2-format.ts";

test("금액은 천 단위 콤마와 원 단위로, 음수 부호는 앞에", () => {
  assert.equal(formatKrw(0), "0원");
  assert.equal(formatKrw(2900), "2,900원");
  assert.equal(formatKrw(1920000), "1,920,000원");
  assert.equal(formatKrw(123456789), "123,456,789원");
  assert.equal(formatKrw(-15000), "-15,000원");
  assert.equal(formatKrw(1200.4), "1,200원");
});

test("날짜는 KST 날짜 부분을 그대로 쓰고, UTC(Z)만 서울 시간으로 바꾼다", () => {
  assert.equal(formatDateKo("2026-12-22"), "2026년 12월 22일");
  assert.equal(formatDateKo("2026-12-22T23:30:00+09:00"), "2026년 12월 22일");
  assert.equal(formatDateKo("2026-12-22T20:00:00Z"), "2026년 12월 23일");
  assert.equal(formatDateKo(null), "");
  assert.equal(formatDateKo(""), "");
  assert.equal(formatDateKo("not-a-date"), "");
  assert.equal(formatDateShort("2026-12-22T09:00:00+09:00"), "2026.12.22");
  assert.equal(formatDateShort("2026-01-05"), "2026.01.05");
  assert.equal(formatDateShort(null), "");
});

test("하루 안에 닫히는 링크는 시각까지, 그보다 길면 날짜만 적는다", () => {
  const now = Date.parse("2026-12-23T13:50:00+09:00");
  assert.equal(formatUntilKo("2026-12-23T15:20:00+09:00", now), "12월 23일 오후 3:20");
  assert.equal(formatUntilKo("2027-01-22T13:50:00+09:00", now), "2027년 1월 22일");
  assert.equal(formatUntilKo(null, now), "");
  assert.equal(formatUntilKo("not-a-date", now), "");
});

test("횟수·D-day 표기: 모르는 값은 지어내지 않고 '모름'/미확인", () => {
  assert.equal(formatCount(4), "4");
  assert.equal(formatCount(2.5), "2.5");
  assert.equal(formatCount(null), "모름");
  assert.equal(formatWeeklyUses(3), "3회");
  assert.equal(formatWeeklyUses(null), "모름");
  assert.equal(dDayLabel(12), "D-12");
  assert.equal(dDayLabel(0), "오늘 만료");
  assert.equal(dDayLabel(-3), "3일 지남");
  assert.equal(dDayLabel(null), "만료일 미확인");
});
