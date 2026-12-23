import assert from "node:assert/strict";
import { test } from "node:test";
import {
  LIFE_CHANGE_OPTIONS,
  MAX_LIFE_CHANGES,
  describeLifeDelta,
  lifeOptionLabel,
  lifePercent,
  lifeSteps,
  previewCombinedFactor,
  toggleLifeChange,
} from "./life-scenario.ts";
import type { LifeScenarioComparison } from "./v2-api.ts";

function comparison(over: Partial<LifeScenarioComparison>): LifeScenarioComparison {
  return {
    horizon_days: 90,
    baseline: {
      horizon_days: 90,
      weekly_uses: 2.33,
      used_sessions: 25,
      unused_sessions: 0,
      expiring_sessions: 8,
      unused_expiry_value_krw: 480000,
      expires_within_horizon: true,
      basis: "만료까지 51일 · 이 속도면 약 8회가 만료 시 소멸 예상",
    },
    changed: {
      horizon_days: 90,
      weekly_uses: 1.31,
      used_sessions: 16.8,
      unused_sessions: 8.2,
      expiring_sessions: 15.48,
      unused_expiry_value_krw: 928800,
      expires_within_horizon: true,
      basis: "만료까지 51일 · 이 속도면 약 15.48회가 만료 시 소멸 예상",
    },
    delta_unused_sessions: 7.48,
    delta_unused_expiry_value_krw: 448800,
    direction: "more_loss",
    ...over,
  };
}

test("생활 변화 선택지: 서버 LIFE_CHANGES 11종과 kind·이름·계수가 같고 요구된 종류를 모두 담는다", () => {
  const kinds = LIFE_CHANGE_OPTIONS.map((o) => o.kind);
  assert.equal(kinds.length, 11);
  assert.equal(new Set(kinds).size, 11);
  for (const required of ["job_change", "relocation", "injury", "childbirth", "business_trip", "childcare"]) {
    assert.ok(kinds.includes(required), required);
  }
  const factor = Object.fromEntries(LIFE_CHANGE_OPTIONS.map((o) => [o.kind, o.factor]));
  assert.deepEqual(factor, {
    job_change: 0.7,
    relocation: 0.8,
    injury: 0.3,
    childbirth: 0.4,
    business_trip: 0.5,
    childcare: 0.6,
    semester_start: 0.8,
    vacation: 1.3,
    remote_work: 1.3,
    retirement: 1.4,
    income_drop: 0.8,
  });
  assert.equal(lifeOptionLabel("job_change"), "이직·취업");
  assert.equal(lifeOptionLabel("unknown_kind"), "unknown_kind");
});

test("toggleLifeChange: 여러 개를 고르고 빼며, 5개를 넘기면 더하지 않고 limitReached로 알린다", () => {
  let picked = toggleLifeChange([], "job_change");
  assert.deepEqual(picked.selected, ["job_change"]);
  assert.equal(picked.limitReached, false);

  // 고른 순서와 상관없이 선택지 순서(이직 → 이사)로 돌려준다
  picked = toggleLifeChange(picked.selected, "relocation");
  assert.deepEqual(picked.selected, ["job_change", "relocation"]);

  picked = toggleLifeChange(picked.selected, "job_change");
  assert.deepEqual(picked.selected, ["relocation"]);

  // 모르는 kind는 무시
  assert.deepEqual(toggleLifeChange(picked.selected, "nope"), { selected: ["relocation"], limitReached: false });

  let full: string[] = [];
  for (const kind of ["job_change", "relocation", "injury", "childcare", "childbirth"]) {
    const next = toggleLifeChange(full, kind);
    assert.equal(next.limitReached, false);
    full = next.selected;
  }
  assert.equal(full.length, MAX_LIFE_CHANGES);

  const over = toggleLifeChange(full, "vacation");
  assert.equal(over.limitReached, true);
  assert.deepEqual(over.selected, full);

  // 이미 고른 것은 5개여도 뺄 수 있다
  const removed = toggleLifeChange(full, "injury");
  assert.equal(removed.limitReached, false);
  assert.equal(removed.selected.length, 4);
  assert.ok(!removed.selected.includes("injury"));
});

test("previewCombinedFactor: 고른 계수를 곱해 4자리로 맞춘다 (부상 0.3 × 육아 0.6 = 0.18)", () => {
  assert.equal(previewCombinedFactor([]), 1);
  assert.equal(previewCombinedFactor(["injury", "childcare"]), 0.18);
  assert.equal(previewCombinedFactor(["job_change", "relocation"]), 0.56);
  assert.equal(previewCombinedFactor(["retirement", "vacation"]), 1.82);
  assert.equal(previewCombinedFactor(["injury", "nope"]), 0.3);
});

test("describeLifeDelta: 더 나올 때·덜 나올 때·같을 때·모를 때를 문구와 색으로 구분한다", () => {
  const more = describeLifeDelta(comparison({}));
  assert.equal(more.tone, "due");
  assert.equal(more.headline, "448,800원 더 나올 수 있어요");
  assert.equal(more.sessions, "+7.48회");

  const less = describeLifeDelta(
    comparison({ delta_unused_expiry_value_krw: -120000, delta_unused_sessions: -2, direction: "less_loss" }),
  );
  assert.equal(less.tone, "good");
  assert.equal(less.headline, "120,000원 덜 나올 수 있어요");
  assert.equal(less.sessions, "-2회");

  const same = describeLifeDelta(
    comparison({ delta_unused_expiry_value_krw: 0, delta_unused_sessions: 0, direction: "same" }),
  );
  assert.equal(same.tone, "same");
  assert.equal(same.headline, "차이 없어요");
  assert.equal(same.sessions, null);

  // 모르는 값은 0원으로 바꾸지 않는다
  const unknown = describeLifeDelta(
    comparison({ delta_unused_expiry_value_krw: null, delta_unused_sessions: null, direction: null }),
  );
  assert.equal(unknown.tone, "none");
  assert.equal(unknown.headline, "계산할 수 없어요");
  assert.equal(unknown.sessions, null);
});

test("lifeSteps: 앞에서 줄어든 횟수에 다음 비율을 적용해 단계마다 퍼센트로 보여 준다", () => {
  assert.deepEqual(lifeSteps(["job_change", "childcare"]).map((s) => `${s.label} ${s.percent}`), ["이직·취업 70%", "육아·돌봄 42%"]);
  assert.deepEqual(lifeSteps(["nope"]), []);
  assert.equal(lifePercent(1.3), "130%");
  assert.equal(lifePercent(0.168), "16.8%");
});
