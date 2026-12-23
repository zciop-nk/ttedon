import assert from "node:assert/strict";
import { test } from "node:test";
import {
  connectableFamilySubscriptions,
  familyConnectButtonState,
  familyConnectErrorText,
  type FamilyConnectGate,
} from "./family-billing.ts";

const readyGate: FamilyConnectGate = {
  allowed: true,
  payment_connected: false,
  payment_test_mode: true,
  billing_provider: "none",
  missing_env: [],
  reason_code: "ready",
  reason: "테스트 모드예요. 실제 청구 없이 가족 구독을 연결할 수 있어요",
  action: "POST /api/family/groups/fam-1/billing",
  note: "가족 구독은 가족 대표가 결제해요",
};

const lockedGate: FamilyConnectGate = {
  ...readyGate,
  allowed: false,
  payment_test_mode: false,
  reason_code: "payment_provider_not_configured",
  reason: "실제 결제(PG)가 연결되기 전에는 가족 구독을 연결할 수 없어요.",
};

const subs = [
  { subscription_id: "sub-1", plan_id: "subscription_family", plan_name: "구독 — 가족", status: "active" },
  { subscription_id: "sub-2", plan_id: "subscription_personal", plan_name: "구독 — 개인", status: "active" },
  { subscription_id: "sub-3", plan_id: "subscription_family", plan_name: "구독 — 가족", status: "cancelled" },
  { subscription_id: "sub-4", plan_id: "subscription_family", plan_name: "구독 — 가족", status: "active" },
];

test("연결 가능한 구독은 활성 가족 구독만 고르고 이미 연결된 구독은 뺀다", () => {
  assert.deepEqual(connectableFamilySubscriptions(subs).map((s) => s.subscription_id), ["sub-1", "sub-4"]);
  assert.deepEqual(
    connectableFamilySubscriptions(subs, "sub-1").map((s) => s.subscription_id),
    ["sub-4"],
  );
  assert.deepEqual(connectableFamilySubscriptions([], null), []);
});

test("PG 미연결 게이트면 버튼을 잠그고 사유를 그대로 보여 준다", () => {
  const state = familyConnectButtonState(lockedGate, connectableFamilySubscriptions(subs));
  assert.equal(state.disabled, true);
  assert.equal(state.subscriptionId, null);
  assert.match(state.reason, /PG/);
  assert.equal(state.showUpgradeLink, false);
});

test("게이트가 열렸으면 활성 가족 구독이 있을 때만 버튼이 열린다", () => {
  const noSub = familyConnectButtonState(readyGate, []);
  assert.equal(noSub.disabled, true);
  assert.equal(noSub.showUpgradeLink, true);
  assert.match(noSub.reason, /활성 가족 구독이 없어요/);

  const candidates = connectableFamilySubscriptions(subs);
  const ok = familyConnectButtonState(readyGate, candidates);
  assert.equal(ok.disabled, false);
  assert.equal(ok.subscriptionId, "sub-1");
  assert.match(ok.reason, /2개 중/);
});

test("이미 연결됐거나 게이트가 없으면 잠근다", () => {
  const connected = familyConnectButtonState({ ...readyGate, allowed: false, reason_code: "already_connected", reason: "이미 가족 구독이 연결돼 있어요" }, []);
  assert.equal(connected.disabled, true);
  assert.equal(connected.label, "가족 구독 연결됨");
  const unknown = familyConnectButtonState(null, []);
  assert.equal(unknown.disabled, true);
  assert.match(unknown.reason, /확인하지 못했어요/);
});

test("연결 실패 안내는 서버 detail을 우선하고 503에는 PG 안내를 쓴다", () => {
  assert.equal(familyConnectErrorText(503, "실제 결제(PG)가 연결되기 전에는 가족 구독을 연결할 수 없어요"), "실제 결제(PG)가 연결되기 전에는 가족 구독을 연결할 수 없어요");
  assert.match(familyConnectErrorText(503, null), /PG/);
  assert.match(familyConnectErrorText(500, ""), /연결하지 못했어요/);
});
