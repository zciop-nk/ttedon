import assert from "node:assert/strict";
import { test } from "node:test";
import { SHARE_REF_KEY, SHARE_STAGE_LABEL, recordSharedView, rememberShareRef, shareRefInput } from "./share-funnel.ts";

test("공유 확인서를 보면 click→free만 보내고, 하나가 실패해도 나머지를 보낸다", async () => {
  const called: { token: string; stage: string; visitor_id?: string }[] = [];
  const api = {
    recordShareEvent: async (token: string, input: { stage: string; visitor_id?: string }) => {
      called.push({ token, ...input });
      if (input.stage === "click") throw new Error("network");
      return {};
    },
  };
  assert.deepEqual(await recordSharedView(api, "tok-1", "v-1"), ["free"]);
  assert.deepEqual(called, [
    { token: "tok-1", stage: "click", visitor_id: "v-1" },
    { token: "tok-1", stage: "free", visitor_id: "v-1" },
  ]);
  assert.equal(SHARE_STAGE_LABEL.click, "공유 링크 유입");
});

test("공유 링크를 거쳐 온 방문자만 잠금 해제 요청에 링크를 덧붙인다", () => {
  const map = new Map<string, string>();
  const storage = { getItem: (k: string) => map.get(k) ?? null, setItem: (k: string, v: string) => void map.set(k, v) };
  assert.deepEqual(shareRefInput("v-1", storage), {});
  rememberShareRef("tok-1", storage);
  assert.equal(map.get(SHARE_REF_KEY), "tok-1");
  assert.deepEqual(shareRefInput("v-1", storage), { share_token: "tok-1", visitor_id: "v-1" });
  assert.deepEqual(shareRefInput("anonymous", storage), {});
  assert.deepEqual(shareRefInput("v-1", null), {});
});
