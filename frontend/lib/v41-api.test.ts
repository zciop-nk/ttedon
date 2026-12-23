import assert from "node:assert/strict";
import { test } from "node:test";
import { createV2Api } from "./v2-api.ts";

type Call = { url: string; init: RequestInit };

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function mockApi(handler: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const calls: Call[] = [];
  const api = createV2Api({
    baseUrl: "http://api.test",
    ensureSession: async () => {},
    fetch: async (url, init = {}) => {
      calls.push({ url, init });
      return handler(url, init);
    },
  });
  return { api, calls };
}

const bodyOf = (c: Call): unknown => (c.init.body === undefined ? undefined : JSON.parse(String(c.init.body)));

const group = {
  family_id: "fam-1",
  name: "우리 가족",
  role: "owner",
  my_member_id: "mem-1",
  my_alias: "나",
  owner_member_id: "mem-1",
  member_count: 2,
  members: [
    { member_id: "mem-1", family_id: "fam-1", alias: "나", relationship: "본인", role: "owner", status: "active" },
    { member_id: "mem-2", family_id: "fam-1", alias: "엄마", relationship: "가족", role: "member", status: "active" },
  ],
  shares: [
    {
      share_id: "shr-1",
      family_id: "fam-1",
      pass_id: "pass-a",
      member_id: "mem-2",
      permission: "read_only",
      scopes: ["expires_on", "remaining_sessions", "unknown_scope"],
      status: "active",
      version: 1,
      can_record_usage: false,
    },
  ],
};

test("가족 요약: 그룹·구성원·공유를 읽고 허용되지 않은 공유 항목은 버린다", async () => {
  const { api, calls } = mockApi(() => jsonResponse({ count: 1, groups: [group], as_of: "2026-12-23T10:00:00+09:00" }));
  const out = await api.getFamilyOverview();
  assert.equal(calls[0].url, "http://api.test/api/family/overview");
  assert.equal(calls[0].init.method, "GET");
  assert.equal(out.count, 1);
  assert.equal(out.groups[0].members[1].alias, "엄마");
  assert.deepEqual(out.groups[0].shares[0].scopes, ["expires_on", "remaining_sessions"]);
  assert.equal(out.groups[0].shares[0].can_record_usage, false);
});

test("가족 별칭 저장은 PUT …/alias 로 alias·relationship만 보낸다", async () => {
  const { api, calls } = mockApi(() => jsonResponse({ member_id: "mem-2", family_id: "fam-1", alias: "어머니", relationship: "가족", role: "member", status: "active" }));
  const out = await api.updateFamilyAlias("fam-1", "mem-2", "어머니", "가족");
  assert.equal(calls[0].url, "http://api.test/api/family/groups/fam-1/members/mem-2/alias");
  assert.equal(calls[0].init.method, "PUT");
  assert.deepEqual(bodyOf(calls[0]), { alias: "어머니", relationship: "가족" });
  assert.equal(out.alias, "어머니");
});

test("가족 공유 만들기·바꾸기·철회: 백엔드 경로와 본문이 1:1", async () => {
  const share = { ...group.shares[0], scopes: ["expires_on", "remaining_sessions"] };
  const { api, calls } = mockApi((url, init) => {
    if (init.method === "DELETE") return jsonResponse({ ...share, status: "revoked", already_revoked: false });
    return jsonResponse(share, init.method === "POST" ? 201 : 200);
  });
  const created = await api.createFamilyShare("fam-1", { pass_id: "pass-a", member_id: "mem-2", permission: "read_only", scopes: ["expires_on", "remaining_sessions"] });
  assert.equal(calls[0].url, "http://api.test/api/family/groups/fam-1/shares");
  assert.equal(calls[0].init.method, "POST");
  assert.deepEqual(bodyOf(calls[0]), { pass_id: "pass-a", member_id: "mem-2", permission: "read_only", scopes: ["expires_on", "remaining_sessions"] });
  assert.equal(created.share_id, "shr-1");

  await api.updateFamilyShare("shr-1", { scopes: ["remaining_sessions"] });
  assert.equal(calls[1].url, "http://api.test/api/family/shares/shr-1");
  assert.equal(calls[1].init.method, "PATCH");
  assert.deepEqual(bodyOf(calls[1]), { scopes: ["remaining_sessions"] });

  const revoked = await api.revokeFamilyShare("shr-1");
  assert.equal(calls[2].url, "http://api.test/api/family/shares/shr-1");
  assert.equal(calls[2].init.method, "DELETE");
  assert.equal(revoked.status, "revoked");
});

test("결제·구독: 읽기 전용 목록과 요금제 카탈로그를 실제 응답 모양대로 정리한다", async () => {
  const { api, calls } = mockApi((url) => {
    if (url.endsWith("/api/billing/plans")) {
      return jsonResponse({
        plans: [
          { plan_id: "report_single", name: "단건 안심 리포트", kind: "one_time", price_krw: 2900, period: null, includes: ["PDF 저장"], hypothesis: true },
          { plan_id: "subscription_personal", name: "구독 — 개인", kind: "subscription", price_krw: 4900, period: "monthly", includes: ["무제한 기본 관리"], hypothesis: true },
        ],
        plan_count: 2,
        currency: "KRW",
        real_pg_connected: false,
        payment_test_mode: false,
        payment_gate: { payment_configured: false, real_pg_connected: false },
      });
    }
    if (url.endsWith("/api/billing/payments")) {
      return jsonResponse({
        count: 1,
        payments: [{ payment_id: "pay-1", plan_id: "report_single", plan_name: "단건 안심 리포트", amount_krw: 2900, status: "paid", status_label: "결제 완료", test_mode: true, created_at: "2026-12-22T10:00:00+09:00" }],
        total_paid_krw: 2900,
        total_refunded_krw: 0,
        net_paid_krw: 2900,
        note: "합계는 테스트 모드 모의 결제 기준이며 실제 청구액이 아니에요.",
      });
    }
    return jsonResponse({
      count: 1,
      subscriptions: [{ subscription_id: "sub-1", plan_id: "subscription_personal", plan_name: "구독 — 개인", status: "active", monthly_price_krw: 4900, next_billing_on: "2027-01-23" }],
      real_pg_connected: false,
    });
  });

  const plans = await api.getBillingPlans();
  assert.equal(calls[0].url, "http://api.test/api/billing/plans");
  assert.equal(plans.plans[1].kind, "subscription");
  assert.deepEqual(plans.plans[1].includes, ["무제한 기본 관리"]);
  assert.equal(plans.real_pg_connected, false);

  const payments = await api.listBillingPayments();
  assert.equal(calls[1].url, "http://api.test/api/billing/payments");
  assert.equal(payments.payments[0].status_label, "결제 완료");
  assert.equal(payments.total_paid_krw, 2900);

  const subs = await api.listBillingSubscriptions();
  assert.equal(calls[2].url, "http://api.test/api/billing/subscriptions");
  assert.equal(subs.subscriptions[0].next_billing_on, "2027-01-23");
});

test("장터 매물은 실거래가(actual_price)·월당 가격을 보존한다", async () => {
  const { api } = mockApi(() =>
    jsonResponse({
      items: [
        {
          listing_id: "lst-1",
          industry: "헬스",
          region: "서울 금천구",
          status: "active",
          price: 85000,
          asking_price: 85000,
          actual_price: 80000,
          original_price: 300000,
          price_per_session: 8500,
          price_per_month: 51000,
          remaining_sessions: 10,
          transfer_fee: 30000,
          transfer_fee_known: true,
          flags: [],
        },
      ],
      count: 1,
      as_of: "2026-12-23",
    }),
  );
  const out = await api.listListings();
  assert.equal(out.items[0].actual_price, 80000);
  assert.equal(out.items[0].price_per_month, 51000);
  assert.equal(out.items[0].transfer_fee, 30000);
});
