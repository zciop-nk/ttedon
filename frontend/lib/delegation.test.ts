import assert from "node:assert/strict";
import { test } from "node:test";
import { delegationCardView, delegationSavedMessage } from "./delegation.ts";

const base = {
  confirmation_id: "conf-1",
  action: "delegate_task",
  summary: "음성으로 맡긴 일을 저장하기 전에 확인이 필요해요.",
  status: "pending",
  expires_at: "2026-12-23T19:00:00+09:00",
};

test("음성 위임 확인 카드는 '맡긴 일로 저장' 버튼을 연다", () => {
  const view = delegationCardView(base, Date.parse("2026-12-23T18:30:00+09:00"));
  assert.equal(view.canSave, true);
  assert.equal(view.label, "맡긴 일로 저장");
  assert.match(view.note, /외부 실행/);
});

test("다른 요청·이미 저장·만료된 카드는 저장 버튼을 열지 않는다", () => {
  const now = Date.parse("2026-12-23T18:30:00+09:00");
  assert.equal(delegationCardView({ ...base, action: "update_profile" }, now).canSave, false);
  assert.equal(delegationCardView({ ...base, confirmation_id: undefined }, now).canSave, false);
  assert.equal(delegationCardView({ ...base, status: "saved" }, now).label, "이미 저장됨");
  const expired = delegationCardView(base, Date.parse("2026-12-23T19:00:01+09:00"));
  assert.equal(expired.canSave, false);
  assert.equal(expired.label, "시간 지남");
  assert.equal(delegationCardView(null, now).canSave, false);
});

test("저장 결과 문구는 중복과 제목을 구분한다", () => {
  assert.match(delegationSavedMessage({ duplicate: true, task: null }), /이미 맡긴 일/);
  assert.equal(
    delegationSavedMessage({ duplicate: false, task: { task_id: "task-1", title: "센터에 환불 조건 확인" } }),
    "맡긴 일로 저장했어요 · 센터에 환불 조건 확인",
  );
  assert.equal(delegationSavedMessage(null), "맡긴 일로 저장했어요");
});
