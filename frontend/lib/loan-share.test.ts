import assert from "node:assert/strict";
import { test } from "node:test";
import { ApiError, type LoanCase } from "./api.ts";
import { linkState, loanShare, proposalState, shareError, sharePath, whoConfirmed, type OwnerShare, type ShareResponse } from "./loan-share.ts";

const reply = (over: Partial<ShareResponse> = {}): ShareResponse => ({ action: "confirm", message: null, proposed_due_on: null, responded_at: "2026-12-23T10:00:00+09:00",
  state_sync: { status: "synced_confirmation", case_id: "case-link", terms_version: 1, repayment_version: 1 }, ...over });
const share = (over: Partial<OwnerShare> = {}): OwnerShare => ({ token: "t", loan_id: "l", status: "responded", created_at: "", expires_at: "2026-12-26T10:00:00+09:00", views: 1, response: reply(), ...over });
const kase = (id: string, kind: string, invalidated = false) => ({ case: { case_id: id }, meta: { kind, invalidated } }) as LoanCase;

test("상대방 호출은 세션을 만들지 않고 쿠키도 싣지 않는다", async (t) => {
  const calls: { url: string; init: RequestInit }[] = [];
  t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => { calls.push({ url, init }); return Response.json({ share: {} }); });
  await loanShare.view("a/b");
  await loanShare.respond("a/b", { action: "confirm", idempotency_key: "k" });
  assert.deepEqual(calls.map((c) => new URL(c.url).pathname), ["/api/share/loan/a%2Fb", "/api/share/loan/a%2Fb/respond"]);
  assert.ok(calls.every((c) => c.init.credentials === "omit" && c.init.referrerPolicy === "no-referrer"));
  assert.equal(sharePath("a/b"), "/r/loan/a%2Fb");
});

test("상대가 링크로 한 확인을 내 확인으로 세지 않는다", () => {
  const link = [share()];
  assert.deepEqual(whoConfirmed([kase("case-link", "confirmation"), kase("r", "repayment")], link, 1), { mine: false, theirs: true });
  // 내가 먼저 확인한 뒤 상대가 링크로 날짜 변경을 요청해도 내 확인은 남는다
  const change = [share({ response: reply({ action: "request_change", state_sync: { status: "synced_response", case_id: "case-link", terms_version: 1, repayment_version: 1 } }) })];
  assert.deepEqual(whoConfirmed([kase("case-link", "response"), kase("me", "confirmation")], change, 1), { mine: true, theirs: false });
  // 상환 기록이 바뀐 뒤에는 예전 버전의 확인을 세지 않는다
  assert.equal(whoConfirmed([kase("r2", "repayment"), kase("case-link", "confirmation", true)], link, 2).theirs, false);
  assert.equal(whoConfirmed([kase("me", "confirmation")], [], 1).mine, true);
});

test("제안한 날짜는 같은 약속 버전일 때만 바로 반영할 수 있다", () => {
  const r = reply({ action: "request_change", proposed_due_on: "2027-02-01" });
  assert.equal(proposalState(r, { due_on: "2027-01-15", terms_version: 1 }), "ready");
  assert.equal(proposalState(r, { due_on: "2027-02-01", terms_version: 2 }), "applied");
  assert.equal(proposalState(r, { due_on: "2027-01-20", terms_version: 2 }), "outdated");
  assert.equal(proposalState(reply(), { due_on: null, terms_version: 1 }), "none");
});

test("서버가 active로 남겨도 만료 시각이 지나면 기간 끝남으로 본다", () => {
  const at = Date.parse("2026-12-26T10:00:00+09:00");
  assert.equal(linkState(share({ status: "active" }), at - 1), "open");
  assert.equal(linkState(share({ status: "active" }), at), "expired");
  assert.equal(linkState(share({ status: "cancelled" }), at), "closed");
  assert.equal(linkState(share(), at + 1), "answered");
});

test("다시 눌러도 소용없는 오류에는 다시 시도를 권하지 않는다", () => {
  for (const [status, error] of [[410, "share_expired"], [410, "share_cancelled"], [404, "share_not_found"], [409, "stale"], [409, "loan_not_active"], [410, "share_owner_unavailable"], [409, "already_responded"]] as const)
    assert.equal(shareError(new ApiError(status, { error })).retry, false, error);
  assert.equal(shareError(new TypeError("network")).retry, true);
});
