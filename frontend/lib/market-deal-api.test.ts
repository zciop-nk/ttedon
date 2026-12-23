import assert from "node:assert/strict";
import { test } from "node:test";
import { createV2Api, describeV2Error, V2ApiError } from "./v2-api.ts";

type Call = { path: string; method: string; body: unknown };

function apiWith(reply: unknown, status = 200) {
  const calls: Call[] = [];
  const api = createV2Api({
    baseUrl: "http://backend.test",
    ensureSession: async () => {},
    fetch: async (url, init) => {
      calls.push({ path: url.replace("http://backend.test", ""), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined });
      return new Response(JSON.stringify(reply), { status, headers: { "Content-Type": "application/json" } });
    },
  });
  return { api, calls };
}

const listing = { listing_id: "lst-1", industry: "헬스", region: "서울 금천구", status: "active", is_public: true, is_mine: false, price: 400000 };
const application = { application_id: "apl-1", listing_id: "lst-1", listing, my_role: "buyer", status: "pending", message: null, chat_id: null, created_at: null };
const negotiation = {
  negotiation_id: "ngt-1", application_id: "apl-1", my_role: "buyer", status: "pending_human_approval", is_final: false,
  asking_price: 400000, agreement: { proposed_price: 375000 }, agreed_price: null,
  approvals: { seller: { approved: null }, buyer: { approved: true } }, messages: [{ from: "facilitator", price: 375000, message: "합의안" }],
};

test("신청·메시지·승인·인계 요청에 내 역할을 적어 보내지 않는다 (서버가 정한다)", async () => {
  const a = apiWith(application, 201);
  const made = await a.api.applyToListing("lst 1", "평일 저녁 좋아요");
  assert.equal(made.my_role, "buyer");
  assert.deepEqual(a.calls[0], { path: "/api/market/listings/lst%201/applications", method: "POST", body: { message: "평일 저녁 좋아요" } });

  const n = apiWith(negotiation);
  await n.api.answerNegotiation("ngt-1", true);
  await n.api.answerNegotiation("ngt-1", false);
  assert.deepEqual(n.calls.map((c) => c.body), [{ approve: true, consent: true }, { approve: false, consent: false }]);

  const m = apiWith({ message_id: "msg-1", sender: "buyer", is_mine: true, body: "안녕하세요", created_at: null }, 201);
  await m.api.sendMessage("cht-1", "안녕하세요");
  assert.deepEqual(m.calls[0].body, { body: "안녕하세요" });

  const h = apiWith({ handover_id: "hnd-1", application_id: "apl-1", my_role: "seller", completed: false, confirmations: { seller: { confirmed: true }, buyer: { confirmed: false } } });
  const confirmed = await h.api.confirmHandover("hnd-1");
  assert.deepEqual(h.calls[0].body, { consent: true });
  assert.deepEqual(confirmed.confirmed, { seller: true, buyer: false });
  assert.equal(confirmed.completed, false);
});

test("상대방이 승인하지 않은 협의를 확정으로 읽지 않는다", async () => {
  const [n] = await apiWith({ items: [negotiation] }).api.listNegotiations();
  assert.deepEqual(n.approved, { seller: false, buyer: true });
  assert.equal(n.is_final, false);
  assert.equal(n.agreed_price, null);
  assert.equal(n.proposed_price, 375000);
});

test("역할이나 합의 금액이 없는 응답은 채우지 않고 오류로 끝낸다", async () => {
  const bad = (e: unknown) => e instanceof V2ApiError && e.code === "invalid_response";
  await assert.rejects(apiWith({ items: [{ ...application, my_role: undefined }] }).api.listApplications(), bad);
  await assert.rejects(apiWith({ items: [{ ...negotiation, agreement: {} }] }).api.listNegotiations(), bad);
  await assert.rejects(apiWith({ error: undefined }).api.createTicket({ category: "bug", subject: "오류", body: "x" }), bad);
});

test("매물 공개·매칭 동의는 consent로 보내고, 찜은 옮기지 못한 항목을 따로 돌려준다", async () => {
  const p = apiWith(listing);
  await p.api.publishListing("lst-1");
  assert.deepEqual(p.calls[0], { path: "/api/market/listings/lst-1/publish", method: "POST", body: { consent: true } });
  const f = apiWith({ items: [{ listing_id: "lst-1" }, { listing_id: null, wanted_id: "wnt-1" }], errors: [{ item: "lst-old", code: "listing_not_found" }] });
  assert.deepEqual(await f.api.syncFavorites({ add: ["lst-1", "lst-old"] }), { listing_ids: ["lst-1"], failed: ["lst-old"] });
  assert.deepEqual(f.calls[0].body, { add: ["lst-1", "lst-old"], remove: [] });
});

test("문의와 신고는 서버가 준 접수 번호·답변만 읽는다", async () => {
  const t = apiWith({ items: [{ ticket_id: "tkt-1", status: "answered", subject: "오류 제보", body: "x", events: [{ status: "in_progress", reply: null }, { status: "answered", reply: "고쳤어요", at: null }] }] });
  const [ticket] = await t.api.listTickets();
  assert.deepEqual(ticket.replies, [{ reply: "고쳤어요", at: null }]);
  const r = apiWith({ report_id: "rpt-1", status: "received", reason: "기타", target_id: "lst-1" }, 201);
  const report = await r.api.createReport({ target_type: "listing", target_id: "lst-1", category: "other", reason: "기타" });
  assert.equal(report.report_id, "rpt-1");
  assert.equal(r.calls[0].path, "/api/reports");
});

test("연락처 차단 오류는 서버 설명을 그대로 보여 준다", async () => {
  const { api } = apiWith({ error: "masking_failed", detail: "연락처를 안전하게 가릴 수 없어 메시지를 보내지 않았어요" }, 422);
  await assert.rejects(api.sendMessage("cht-1", "카톡 아이디 abc"), (e) => {
    const info = describeV2Error(e);
    return info.title === "연락처가 들어 있어 보내지 않았어요" && /안전하게/.test(info.detail);
  });
});

test("내 위치 반경 검색: lat·lng·radius_km을 함께 보내고 거리·대략 위치를 읽는다 (F06-03)", async () => {
  const a = apiWith({
    items: [{ ...listing, approx_lat: 37.46, approx_lng: 126.9, distance_km: 0.6 }],
    count: 1,
    location_filtered: true,
  });
  const list = await a.api.listListings({ industry: "헬스", lat: 37.4569, lng: 126.8956, radiusKm: 3 });
  assert.equal(
    a.calls[0].path,
    "/api/market/listings?industry=%ED%97%AC%EC%8A%A4&lat=37.4569&lng=126.8956&radius_km=3",
  );
  assert.equal(list.items[0].approx_lat, 37.46);
  assert.equal(list.items[0].approx_lng, 126.9);
  assert.equal(list.items[0].distance_km, 0.6);
});

test("매칭 결과 기록·정확도 요약을 읽고 쓴다 (F06-04)", async () => {
  const fb = apiWith({ match_id: "lst-1|wnt-1", listing_id: "lst-1", wanted_id: "wnt-1", score: 85, outcome: "interested", outcome_source: "user_feedback", decided_at: "2026-12-23T10:00:00+09:00" });
  const out = await fb.api.recordMatchFeedback({ listingId: "lst-1", wantedId: "wnt-1", outcome: "interested" });
  assert.deepEqual(fb.calls[0], {
    path: "/api/market/matches/feedback",
    method: "POST",
    body: { listing_id: "lst-1", wanted_id: "wnt-1", outcome: "interested" },
  });
  assert.equal(out.outcome, "interested");

  const acc = apiWith({
    total_matches: 5,
    decided: 5,
    unrated: 0,
    outcomes: { interested: 2, not_interested: 2, deal_agreed: 1 },
    positive_rate: 0.6,
    deal_rate: 0.2,
    sample_sufficient: true,
    min_sample: 5,
    note: "응답이 기록된 매칭만 셉니다.",
  });
  const summary = await acc.api.getMatchAccuracy();
  assert.equal(acc.calls[0].path, "/api/market/matches/accuracy");
  assert.deepEqual(summary.outcomes, { interested: 2, not_interested: 2, deal_agreed: 1 });
  assert.equal(summary.positive_rate, 0.6);
  assert.equal(summary.sample_sufficient, true);
});

test("가족 그룹 해체는 DELETE /api/family/groups/{id}로 보낸다 (S-11)", async () => {
  const a = apiWith({ family_id: "fam-1", dissolved: true, revoked_share_ids: ["shr-1"], invites_removed: 1, members_removed: 2 });
  const out = await a.api.dissolveFamilyGroup("fam 1");
  assert.deepEqual(a.calls[0], { path: "/api/family/groups/fam%201", method: "DELETE", body: undefined });
  assert.equal(out.dissolved, true);
  assert.deepEqual(out.revoked_share_ids, ["shr-1"]);
});
