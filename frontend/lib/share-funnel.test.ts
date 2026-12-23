import assert from "node:assert/strict";
import { test } from "node:test";
import { SHARE_STAGE_LABEL, recordSharedView, stagesForSharedReport } from "./share-funnel.ts";

test("공유 확인서가 유료 전체면 click→free→paid, 미리보기면 click→free", () => {
  assert.deepEqual(stagesForSharedReport({ paid: true, locked_count: 0, items: [] }), ["click", "free", "paid"]);
  assert.deepEqual(stagesForSharedReport({ paid: false, locked_count: 3, items: [] }), ["click", "free"]);
  // paid 필드가 없어도 잠긴 항목이 없으면 무료 전체로 본다
  assert.deepEqual(
    stagesForSharedReport({ paid: false, locked_count: 0, items: [{} as never, {} as never] }),
    ["click", "free", "paid"],
  );
  assert.equal(SHARE_STAGE_LABEL.click, "공유 링크 유입");
});

test("유입 기록은 단계별로 보내고, 하나가 실패해도 나머지를 보낸다", async () => {
  const called: { token: string; stage: string; visitor_id?: string }[] = [];
  const api = {
    recordShareEvent: async (token: string, input: { stage: string; visitor_id?: string }) => {
      called.push({ token, ...input });
      if (input.stage === "free") throw new Error("network");
      return {};
    },
  };
  const sent = await recordSharedView(api, "tok-1", { paid: true, locked_count: 0, items: [] }, "v-1");
  assert.deepEqual(called, [
    { token: "tok-1", stage: "click", visitor_id: "v-1" },
    { token: "tok-1", stage: "free", visitor_id: "v-1" },
    { token: "tok-1", stage: "paid", visitor_id: "v-1" },
  ]);
  assert.deepEqual(sent, ["click", "paid"]);
});
