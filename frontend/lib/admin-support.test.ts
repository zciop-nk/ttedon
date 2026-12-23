import assert from "node:assert/strict";
import { test } from "node:test";
import { ADMIN_ACTIONS, isOverdue } from "./admin-support.ts";
import { createV2Api, describeV2Error, V2ApiError } from "./v2-api.ts";

type Call = { url: string; method: string; headers: Record<string, string>; body: unknown };

function apiWith(reply: unknown, status = 200) {
  const calls: Call[] = [];
  const api = createV2Api({
    baseUrl: "http://backend.test",
    ensureSession: async () => { throw new Error("담당자 API는 이용자 세션을 만들지 않는다"); },
    fetch: async (url, init) => {
      calls.push({ url, method: init?.method ?? "GET", headers: init?.headers as Record<string, string>, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      return new Response(JSON.stringify(reply), { status, headers: { "Content-Type": "application/json" } });
    },
  });
  return { api, calls };
}

const ticket = { ticket_id: "tkt-1", category: "bug", subject: "오류 제보", body: "안 열려요", status: "received", sla_due_at: "2026-12-24T10:00:00+09:00", events: [], owner_kind: "guest", anonymized: false };
const report = { report_id: "rpt-1", category: "fraud", reason: "허위 매물", details: null, status: "resolved", flow: "abuse", events: [{ resolution: "비공개 처리", at: "2026-12-23T10:00:00+09:00" }], owner_kind: "user", anonymized: false };

test("관리자 키는 헤더로만 보내고 주소에 넣지 않는다", async () => {
  const { api, calls } = apiWith({ open: [ticket], done: [report], done_total: 7 });
  const inbox = await api.adminInbox("test-admin-token");
  assert.equal(calls[0].url, "http://backend.test/api/admin/support");
  assert.equal(calls[0].headers["X-Admin-Token"], "test-admin-token");
  assert.deepEqual([inbox.open[0].kind, inbox.open[0].title, inbox.open[0].open], ["ticket", "오류 제보", true]);
  assert.deepEqual([inbox.done[0].kind, inbox.done[0].replies[0].text, inbox.done_total], ["report", "비공개 처리", 7]);
});

test("문의는 reply, 신고는 resolution으로 보내고 빈 글은 보내지 않는다", async () => {
  const { api, calls } = apiWith({ notification_created: true });
  assert.deepEqual(await api.adminUpdate("k", { kind: "ticket", id: "tkt 1" }, { status: "answered", text: "고쳤어요" }), { notified: true });
  await api.adminUpdate("k", { kind: "report", id: "rpt-1" }, { status: "resolved", text: "처리했어요" });
  await api.adminUpdate("k", { kind: "report", id: "rpt-1" }, { status: "reviewing", text: "" });
  assert.equal(calls[0].url, "http://backend.test/api/support/tickets/tkt%201/status");
  assert.deepEqual(calls.map((c) => c.body), [{ status: "answered", reply: "고쳤어요" }, { status: "resolved", resolution: "처리했어요" }, { status: "reviewing" }]);
});

test("한글이 섞인 키는 보내지 않고 연결 실패로 보이지 않는다", async () => {
  const { api, calls } = apiWith({});
  await assert.rejects(api.adminInbox("관리자키"), (e) => describeV2Error(e).title === "관리자 키가 맞지 않아요" && !describeV2Error(e).disconnected);
  assert.equal(calls.length, 0);
});

test("키가 틀리거나 없으면 이유를 보여 준다", () => {
  assert.equal(describeV2Error(new V2ApiError(403, "admin_required", "확인해 주세요")).title, "관리자 키가 맞지 않아요");
  assert.equal(describeV2Error(new V2ApiError(503, "admin_not_configured", "")).title, "관리자 키가 아직 없어요");
});

test("끝난 일은 기한이 지나도 늦었다고 하지 않는다", () => {
  const due = "2026-12-24T10:00:00+09:00";
  const after = Date.parse("2026-12-24T11:00:00+09:00");
  assert.equal(isOverdue({ open: true, sla_due_at: due }, after), true);
  assert.equal(isOverdue({ open: false, sla_due_at: due }, after), false);
  assert.equal(isOverdue({ open: true, sla_due_at: null }, after), false);
});

test("결론을 내는 상태는 글을 꼭 받는다", () => {
  const need = (k: "ticket" | "report") => ADMIN_ACTIONS[k].filter((a) => a.needsText).map((a) => a.status);
  assert.deepEqual([need("ticket"), need("report")], [["answered"], ["resolved", "rejected"]]);
});
