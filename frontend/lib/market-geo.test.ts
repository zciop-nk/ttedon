import assert from "node:assert/strict";
import { test } from "node:test";
import { formatDistanceKm, geoErrorMessage, isValidRadius, toGeoQuery } from "./market-geo.ts";

test("formatDistanceKm: 거리 표기를 넘기지 않고 거리대별로 읽기 쉽게 보여 준다", () => {
  assert.equal(formatDistanceKm(null), null);
  assert.equal(formatDistanceKm(undefined), null);
  assert.equal(formatDistanceKm(-1), null);
  assert.equal(formatDistanceKm(Number.NaN), null);
  assert.equal(formatDistanceKm(0.04), "약 100m 안쪽");
  assert.equal(formatDistanceKm(0.62), "약 600m");
  assert.equal(formatDistanceKm(0.98), "약 1000m");
  assert.equal(formatDistanceKm(1.24), "약 1.2km");
  assert.equal(formatDistanceKm(10.56), "약 10.6km");
});

test("toGeoQuery: 위치·반경을 검증하고 소수 넷째 자리로 줄여 보낸다", () => {
  assert.equal(toGeoQuery(null), null);
  assert.deepEqual(toGeoQuery({ lat: 37.4569123, lng: 126.8956311, radiusKm: 3 }), {
    lat: 37.4569,
    lng: 126.8956,
    radiusKm: 3,
  });
  assert.equal(toGeoQuery({ lat: 91, lng: 126.9, radiusKm: 3 }), null);
  assert.equal(toGeoQuery({ lat: 37.45, lng: 181, radiusKm: 3 }), null);
  assert.equal(toGeoQuery({ lat: 37.45, lng: 126.9, radiusKm: 0 }), null);
  assert.equal(toGeoQuery({ lat: 37.45, lng: 126.9, radiusKm: 51 }), null);
  assert.equal(toGeoQuery({ lat: Number.POSITIVE_INFINITY, lng: 126.9, radiusKm: 3 }), null);
});

test("isValidRadius·geoErrorMessage: 반경 한도와 위치 오류 코드를 정직하게 안내한다", () => {
  assert.equal(isValidRadius(0.1), true);
  assert.equal(isValidRadius(50), true);
  assert.equal(isValidRadius(0), false);
  assert.equal(isValidRadius(50.1), false);
  assert.match(geoErrorMessage(1), /권한/);
  assert.match(geoErrorMessage(2), /찾을 수 없/);
  assert.match(geoErrorMessage(3), /오래 걸려요/);
  assert.match(geoErrorMessage(99), /지역으로/);
});
