import assert from "node:assert/strict";
import { test } from "node:test";
import { createV2Api, describeV2Error, normalizeLifeScenarios, normalizeTwinSimulation, V2ApiError, visibleDraftSteps } from "./v2-api.ts";

/* ───────────────────────── 테스트 도우미 ───────────────────────── */

type Call = { url: string; init: RequestInit };

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function mockFetch(handler: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const calls: Call[] = [];
  const fetchFn = async (url: string, init: RequestInit = {}) => {
    calls.push({ url, init });
    return handler(url, init);
  };
  return { fetch: fetchFn, calls };
}

const okSession = () => jsonResponse({ created: true, expires_in_s: 3600 }, 201);

function bodyOf(call: Call): unknown {
  return call.init.body === undefined ? undefined : JSON.parse(String(call.init.body));
}

/* ───────────────────────── 응답 픽스처 ───────────────────────── */

const checkView = {
  check_id: "chk-abc123",
  created_at: "2026-12-22T10:00:00+09:00",
  as_of: "2026-12-22",
  source: "text",
  paid: false,
  preview: true,
  locked_count: 1,
  summary: {
    overall: "red",
    headline: "계약서에서 위험 조항 1건을 찾았어요",
    caution_count: 3,
    red_count: 1,
    amber_count: 2,
    green_count: 2,
    confirmed_count: 4,
    estimated_count: 1,
  },
  items: [
    {
      id: "penalty",
      label: "위약금·해지",
      level: "red",
      status: "risk",
      verification: "confirmed",
      locked: false,
      blurred: false,
      headline: "위약금이 30%로 적혀 있어요 (참고 기준 10% 초과)",
      summary: "위약금 조항이 30%로 적혀 있어요.",
      evidence: [{ clause_id: "c1", title: "", quote: "중도 해지 시 잔여 수강료의 30%를 위약금으로 공제한다." }],
      details: { percentages: [30] },
      basis_note: "계약서 문구에서 확인",
    },
    {
      id: "transfer",
      label: "양도 제한",
      level: "amber",
      status: "caution",
      verification: "estimated",
      locked: true,
      blurred: true,
      headline: "잠금 해제 후 확인할 수 있어요",
      summary: null,
      evidence: [],
      details: null,
      basis_note: null,
    },
  ],
  privacy: { mask_pii: true, masked: true, note: "원문 전체는 저장·응답하지 않고, 조항 근거도 개인정보를 가린 발췌만 씁니다" },
  ocr: {},
  disclaimer: "이 점검은 계약서 문구와 입력값을 규칙으로 분석한 사전 점검이에요. 법률 자문·거래 보증이 아니며 실제 양도 가능 여부·수수료·명의 변경은 센터의 최신 약관과 확인에 따릅니다.",
  unlock: {
    price_krw: 2900,
    available: true,
    endpoint: "/api/check/chk-abc123/unlock",
    payment_connected: false,
    note: "실제 결제는 아직 연결되지 않았어요. PAYMENT_TEST_MODE=true에서만 모의 해제로 시험할 수 있어요",
  },
};

const passItem = {
  record_id: "pass-1",
  record_type: "pass",
  label: "바디핏 금천",
  product_name: "3개월 헬스",
  remaining_sessions: 20,
  value_krw: 400000,
  estimated: true,
  basis: "결제금액 ÷ 총 횟수 × 남은 횟수 (단순 환산 추정, 실제 환불·양도가 아님)",
  expires_on: "2027-01-10",
  days_left: 19,
};

function emptySection(label: string) {
  return { label, total_krw: 0, count: 0, estimated: true, basis: "기록이 없어 계산할 금액이 없어요", items: [], record_ids: [] };
}

const twinSummary = {
  as_of: "2026-12-22",
  generated_at: "2026-12-22T10:05:00+09:00",
  no_combined_total: true,
  separation_note: "이용권 잔여가치·받을 차용금·갚을 차용금·환불 예정액·만료 위험은 서로 다른 돈이라 하나로 합치지 않아요.",
  passes_remaining_value: {
    label: "이용권 남은 횟수 추정가치",
    total_krw: 400000,
    count: 1,
    valued_count: 1,
    unknown_count: 0,
    estimated: true,
    basis: "결제금액 ÷ 총 횟수 × 남은 횟수 (단순 환산 추정, 실제 환불·양도가 아님)",
    items: [passItem],
    record_ids: ["pass-1"],
    note: "실제 환불액·양도가는 계약 조항과 센터 정책에 따라 달라요",
  },
  loans_receivable: { ...emptySection("받을 차용금 잔액"), unknown_count: 0 },
  loans_payable: { ...emptySection("갚을 차용금 잔액"), unknown_count: 0 },
  refunds_expected: { ...emptySection("환불 예정액"), confirmed: false, note: "아직 받지 못한 예상 금액이라 실제 수령액과 합치지 않아요" },
  at_risk_30d: {
    ...emptySection("30일 안에 만료되는 이용권 잔여 위험액"),
    not_added_to_any_total: true,
    items: [
      {
        record_id: "pass-1",
        record_type: "pass",
        label: "바디핏 금천",
        remaining_sessions: 20,
        value_krw: 400000,
        expires_on: "2027-01-10",
        days_left: 19,
        estimated: true,
        basis: "30일 안에 만료되는 이용권의 남은 횟수 단순 환산 (확정 아님)",
      },
    ],
    total_krw: 400000,
    count: 1,
    record_ids: ["pass-1"],
  },
};

function horizon(days: number, value: number | null) {
  return {
    horizon_days: days,
    weekly_uses: 2,
    used_sessions: 8,
    unused_sessions: 12,
    expiring_sessions: 12,
    unused_expiry_value_krw: value,
    expires_within_horizon: true,
    basis: `만료까지 19일 · 이 속도면 약 12회가 만료 시 소멸 예상`,
  };
}

const passSimulation = {
  pass_id: "pass-1",
  business_name: "바디핏 금천",
  product_name: "3개월 헬스",
  as_of: "2026-12-22",
  expires_on: "2027-01-10",
  days_left: 19,
  total_sessions: 32,
  used_sessions: 12,
  remaining_sessions: 20,
  price_krw: 640000,
  price_per_session_krw: 20000,
  current_weekly_uses: 2,
  pace_source: "usage_log",
  pace_basis: "14일 동안 4회 사용 기록",
  scenarios: {
    current_pace: { weekly_uses: 2, factor: 1, horizon_30d: horizon(30, 120000), horizon_90d: horizon(90, 240000) },
    reduced: { weekly_uses: 1, factor: 0.5, horizon_30d: horizon(30, 200000), horizon_90d: horizon(90, 240000) },
    pause: { weekly_uses: 0, factor: 0, horizon_30d: horizon(30, null), horizon_90d: horizon(90, 240000) },
  },
  break_even: {
    weekly_uses_required: 7.37,
    possible_before_expiry: false,
    reason: null,
    basis: "남은 20회 ÷ 만료까지 19일(약 2.71주) → 주당 7.37회 필요",
  },
  alternatives: [
    { id: "continue", label: "계속 쓰기", estimated_recovery_krw: 160000, requires_confirmation: false, basis: "향후 90일 현재 속도로 쓸 수 있는 추정가치", recommended: true },
    { id: "pause", label: "휴회", estimated_recovery_krw: 400000, requires_confirmation: true, basis: "휴회가 가능하면 만료가 미뤄져 남은 횟수를 지킬 수 있다고 가정(센터 확인 필요)", recommended: false },
    { id: "transfer", label: "양도", estimated_recovery_krw: 400000, requires_confirmation: true, basis: "남은 횟수 추정가치(양도 수수료 미확인 — 확인 필요)", fee_krw: null, fee_known: false, recommended: false },
    { id: "refund", label: "해지·환불", estimated_recovery_krw: 400000, requires_confirmation: true, basis: "남은 횟수 단순 환산 상한(실제 공제·위약금은 계약 조항과 협의에 따라 달라요)", recommended: false },
  ],
  best_alternative: "continue",
  notes: [
    "모든 금액은 단순 환산 추정이며 확정된 환불·양도 대금이 아니에요",
    "휴회·양도 가능 여부와 수수료는 센터 확인이 필요해요",
    "이 계산은 이용권 1개 기준이며 다른 이용권·차용금과 합산하지 않아요",
  ],
};

/* ───────────────────────── 점검 (/api/check) ───────────────────────── */

test("analyzeCheck: POST /api/check/analyze 로 JSON을 보내고 201 응답만 결과로 돌려준다", async () => {
  const { fetch, calls } = mockFetch(() => jsonResponse(checkView, 201));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });

  const view = await api.analyzeCheck({ text: "중도 해지 시 위약금 30%" });

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://backend.test/api/check/analyze");
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[0].init.credentials, "include");
  assert.deepEqual(bodyOf(calls[0]), { text: "중도 해지 시 위약금 30%", mask_pii: true });

  assert.equal(view.check_id, "chk-abc123");
  assert.equal(view.summary.overall, "red");
  assert.equal(view.summary.caution_count, 3);
  assert.equal(view.items[0].locked, false);
  assert.equal(view.items[0].evidence[0].quote, "중도 해지 시 잔여 수강료의 30%를 위약금으로 공제한다.");
  assert.equal(view.items[1].locked, true);
  assert.equal(view.items[1].summary, null); // 잠긴 항목은 서버도 내용을 싣지 않는다
  assert.equal(view.unlock.payment_connected, false);
  assert.equal(view.unlock.price_krw, 2900);
});

test("analyzeCheck: mask_pii=false는 그대로 보내고, 조항 입력(clauses)도 전달한다", async () => {
  const { fetch, calls } = mockFetch(() => jsonResponse(checkView, 201));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  await api.analyzeCheck({ clauses: [{ clause_id: "c1", title: "해지", text: "위약금 10%" }], mask_pii: false });
  assert.deepEqual(bodyOf(calls[0]), {
    clauses: [{ clause_id: "c1", title: "해지", text: "위약금 10%" }],
    mask_pii: false,
  });
});

test("getCheck: id를 주소에 안전하게 넣고, 404면 code·detail을 보존한 오류로 던진다", async () => {
  const notFound = mockFetch(() => jsonResponse({ error: "check_not_found", detail: "점검 기록을 찾을 수 없어요" }, 404));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch: notFound.fetch });

  await assert.rejects(
    () => api.getCheck("chk/../x"),
    (err: unknown) => {
      assert.ok(err instanceof V2ApiError);
      assert.equal(err.status, 404);
      assert.equal(err.code, "check_not_found");
      assert.equal(err.message, "점검 기록을 찾을 수 없어요");
      return true;
    },
  );
  assert.equal(notFound.calls[0].url, "http://backend.test/api/check/chk%2F..%2Fx");
  assert.equal(notFound.calls[0].init.method, "GET");

  const info = describeV2Error(new V2ApiError(404, "check_not_found", "점검 기록을 찾을 수 없어요"));
  assert.equal(info.title, "점검 기록을 찾을 수 없어요");
  assert.equal(info.disconnected, false);
});

test("shareCheck: POST로 발급된 토큰·경로·만료를 돌려주고, 응답에 토큰이 없으면 성공으로 보지 않는다", async () => {
  const ok = mockFetch(() =>
    jsonResponse({
      token: "tok-xyz",
      path: "/r/tok-xyz",
      url: "/r/tok-xyz",
      created_at: "2026-12-22T10:10:00+09:00",
      expires_at: "2027-01-21T10:10:00+09:00",
      ttl_days: 30,
      views: 0,
    }),
  );
  const api = createV2Api({ baseUrl: "http://backend.test", fetch: ok.fetch });
  const link = await api.shareCheck("chk-abc123");
  assert.equal(ok.calls[0].url, "http://backend.test/api/check/chk-abc123/share");
  assert.equal(ok.calls[0].init.method, "POST");
  assert.equal(link.path, "/r/tok-xyz");
  assert.equal(link.ttl_days, 30);

  const bogus = mockFetch(() => jsonResponse({ path: "/r/tok-xyz" }));
  const api2 = createV2Api({ baseUrl: "http://backend.test", fetch: bogus.fetch });
  await assert.rejects(
    () => api2.shareCheck("chk-abc123"),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
});

test("getSharedReport: /api/r/{token}을 부르고, 만료(410)·없음(404)을 정직한 문구로 바꾼다", async () => {
  const shareView = {
    ...checkView,
    items: [checkView.items[0], { ...checkView.items[1], locked: false, blurred: false, headline: "양도 조건을 확인해야 해요", summary: "사업자 동의·수수료를 확인해 주세요.", evidence: [] }],
    public: true,
    title: "떼돈 안심 체크 확인서",
    token: "tok-xyz",
    views: 3,
    expires_at: "2027-01-21T10:10:00+09:00",
    privacy: { masked: true, residual_pii_removed: false },
  };
  const ok = mockFetch(() => jsonResponse(shareView));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch: ok.fetch });
  const report = await api.getSharedReport("tok/weird");
  assert.equal(ok.calls[0].url, "http://backend.test/api/r/tok%2Fweird");
  assert.equal(report.title, "떼돈 안심 체크 확인서");
  assert.equal(report.views, 3);
  assert.equal(report.public, true);
  assert.equal(report.items.length, 2);

  const expired = mockFetch(() => jsonResponse({ error: "share_expired", detail: "공유 링크가 만료됐어요" }, 410));
  const api2 = createV2Api({ baseUrl: "http://backend.test", fetch: expired.fetch });
  await assert.rejects(
    () => api2.getSharedReport("old"),
    (err: unknown) => {
      assert.ok(err instanceof V2ApiError);
      const info = describeV2Error(err);
      assert.equal(info.title, "공유 링크가 만료됐어요");
      return true;
    },
  );

  const missing = mockFetch(() => jsonResponse({ error: "share_not_found", detail: "공유 점검서를 찾을 수 없어요" }, 404));
  const api3 = createV2Api({ baseUrl: "http://backend.test", fetch: missing.fetch });
  await assert.rejects(
    () => api3.getSharedReport("nope"),
    (err: unknown) => err instanceof V2ApiError && describeV2Error(err).title === "공유 점검서를 찾을 수 없어요",
  );
});

test("claimCheck: 로그인 전(401)이면 login_required를 보존해 던진다", async () => {
  const { fetch, calls } = mockFetch(() => jsonResponse({ error: "login_required", detail: "로그인한 계정만 점검을 이관받을 수 있어요" }, 401));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  await assert.rejects(
    () => api.claimCheck("chk-abc123"),
    (err: unknown) => {
      assert.ok(err instanceof V2ApiError);
      assert.equal(err.status, 401);
      assert.equal(err.code, "login_required");
      assert.equal(describeV2Error(err).title, "로그인이 필요해요");
      return true;
    },
  );
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[0].url, "http://backend.test/api/check/chk-abc123/claim");
});

test("claimCheck: 저장 성공이면 계정 보관 상태의 점검을 돌려준다", async () => {
  const { fetch } = mockFetch(() => jsonResponse({ check_id: "chk-abc123", claimed: true, user_id: "usr-1", saved_to_account: true, check: { ...checkView, storage: "account" } }));
  const out = await createV2Api({ baseUrl: "http://backend.test", fetch }).claimCheck("chk-abc123");
  assert.equal(out.saved_to_account, true);
  assert.equal(out.check.storage, "account");
  assert.equal(out.check.expires_at, null);
});

test("revokeCheckShare: 철회 건수를 그대로 돌려주고, 만료(410)를 공유 만료로 부르지 않는다", async () => {
  const ok = mockFetch(() => jsonResponse({ check_id: "chk-abc123", revoked: true, revoked_count: 2, already_revoked_count: 1, revoked_at: "x" }));
  const out = await createV2Api({ baseUrl: "http://backend.test", fetch: ok.fetch }).revokeCheckShare("chk-abc123");
  assert.deepEqual(out, { check_id: "chk-abc123", revoked_count: 2, already_revoked_count: 1 });
  assert.equal(ok.calls[0].init.method, "POST");
  assert.equal(ok.calls[0].url, "http://backend.test/api/check/chk-abc123/share/revoke");

  const gone = mockFetch(() => jsonResponse({ error: "check_expired", detail: "비회원 점검 임시 보관 시간이 지났어요" }, 410));
  await assert.rejects(
    () => createV2Api({ baseUrl: "http://backend.test", fetch: gone.fetch }).revokeCheckShare("chk-abc123"),
    (err: unknown) => describeV2Error(err).title === "점검 보관 시간이 지났어요",
  );
  const odd = mockFetch(() => jsonResponse({ ok: true }));
  await assert.rejects(
    () => createV2Api({ baseUrl: "http://backend.test", fetch: odd.fetch }).revokeCheckShare("chk-abc123"),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
});

test("createCheckGoalDraft: 초안을 읽고, 잠긴 항목의 설명은 화면용 단계에서 뺀다", async () => {
  const { fetch, calls } = mockFetch(() => jsonResponse({
    draft_id: "gdr-1", check_id: "chk-abc123",
    goal: { title: "위약금 확인", summary: "2개 중 2개", steps: [
      { step_id: "step-penalty", title: "위약금·해지 확인", detail: "위약금이 30%예요" },
      { step_id: "step-transfer", title: "양도 확인", detail: "유료 항목 설명" },
    ] },
    request_draft: { title: "[위약금] 요청", body: "안녕하세요." },
  }, 201));
  const draft = await createV2Api({ baseUrl: "http://backend.test", fetch }).createCheckGoalDraft("chk-abc123");
  assert.equal(calls[0].url, "http://backend.test/api/check/chk-abc123/goal-draft");
  assert.equal(draft.request_body, "안녕하세요.");
  const item = { label: "", level: "red", status: "", verification: "confirmed", headline: "", summary: null, evidence: [], details: null, basis_note: null } as const;
  const steps = visibleDraftSteps(draft, [{ ...item, evidence: [], id: "penalty", locked: false }, { ...item, evidence: [], id: "transfer", locked: true }]);
  assert.deepEqual(steps.map((s) => s.detail), ["위약금이 30%예요", ""]);
});

test("getCheckReportPdf: PDF만 파일로 돌려주고, 잠김(402)과 PDF가 아닌 응답은 던진다", async () => {
  const client = (r: () => Response) => createV2Api({ baseUrl: "http://backend.test", fetch: mockFetch(r).fetch });
  const blob = await client(() => new Response("%PDF-1.4", { headers: { "Content-Type": "application/pdf" } })).getCheckReportPdf("chk-abc123");
  assert.equal(await blob.text(), "%PDF-1.4");
  await assert.rejects(
    () => client(() => jsonResponse({ error: "payment_required", detail: "잠금해제한 점검만 PDF로 받을 수 있어요" }, 402)).getCheckReportPdf("chk-abc123"),
    (err: unknown) => err instanceof V2ApiError && err.status === 402 && err.code === "payment_required",
  );
  await assert.rejects(
    () => client(() => new Response("<html>", { headers: { "Content-Type": "text/html" } })).getCheckReportPdf("chk-abc123"),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
  await assert.rejects(
    () => client(() => { throw new TypeError("offline"); }).getCheckReportPdf("chk-abc123"),
    (err: unknown) => err instanceof V2ApiError && describeV2Error(err).disconnected,
  );
});

/* ───────────────────────── 트윈 (/api/twin) ───────────────────────── */

test("getTwinSummary: 세션을 먼저 열고, as_of를 붙여 부르며, 분야별 합계를 합산 없이 그대로 돌려준다", async () => {
  const { fetch, calls } = mockFetch((url, init) => {
    if (url.endsWith("/api/session") && init.method === "POST") return okSession();
    if (url.includes("/api/twin/summary")) return jsonResponse(twinSummary);
    throw new Error(`unexpected ${url}`);
  });
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const summary = await api.getTwinSummary({ asOf: "2026-12-22" });

  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, "http://backend.test/api/session");
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[1].url, "http://backend.test/api/twin/summary?as_of=2026-12-22");
  assert.equal(calls[1].init.credentials, "include");

  assert.equal(summary.no_combined_total, true);
  assert.equal(summary.passes_remaining_value.total_krw, 400000);
  assert.equal(summary.at_risk_30d.not_added_to_any_total, true);
  assert.equal(summary.at_risk_30d.total_krw, 400000);
  assert.equal(summary.loans_payable.count, 0);
  assert.equal(summary.loans_payable.items.length, 0);
});

test("getTwinSummary: no_combined_total이 없는 응답은 합산된 값으로 오해하지 않게 거부한다", async () => {
  const bogus = { ...twinSummary, no_combined_total: false, grand_total_krw: 999999 };
  const { fetch } = mockFetch((url) => (url.endsWith("/api/session") ? okSession() : jsonResponse(bogus)));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  await assert.rejects(
    () => api.getTwinSummary(),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
});

test("simulateTwin: pass_id가 있으면 단건 응답을 같은 목록 모양으로 정규화한다", async () => {
  const { fetch, calls } = mockFetch((url) => (url.endsWith("/api/session") ? okSession() : jsonResponse(passSimulation)));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const result = await api.simulateTwin({ pass_id: "pass-1", current_weekly_uses: 3 });

  const simCall = calls.find((c) => c.url.endsWith("/api/twin/simulate"))!;
  assert.equal(simCall.init.method, "POST");
  assert.deepEqual(bodyOf(simCall), { pass_id: "pass-1", current_weekly_uses: 3 });

  assert.equal(result.passes.length, 1);
  const sim = result.passes[0];
  assert.equal(sim.pass_id, "pass-1");
  assert.equal(sim.scenarios.current_pace.horizon_30d.unused_expiry_value_krw, 120000);
  assert.equal(sim.scenarios.pause.horizon_30d.unused_expiry_value_krw, null); // 모르는 값은 0으로 바꾸지 않는다
  assert.equal(sim.break_even.weekly_uses_required, 7.37);
  assert.equal(sim.alternatives.find((a) => a.id === "continue")?.recommended, true);
});

test("normalizeTwinSimulation: {passes:[…]} 목록 응답과 잘못된 응답", () => {
  const list = normalizeTwinSimulation({ as_of: "2026-12-22", count: 1, passes: [passSimulation], note: "이용권별로 따로 계산하며 서로 합산하지 않아요" });
  assert.equal(list.passes.length, 1);
  assert.equal(list.note, "이용권별로 따로 계산하며 서로 합산하지 않아요");

  assert.throws(
    () => normalizeTwinSimulation({ as_of: "2026-12-22", passes: [{ pass_id: "x" }] }),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
  assert.throws(
    () => normalizeTwinSimulation({ ok: true }),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
});

/* ───────────────────────── 생활 변화 시나리오 (/api/twin/life-scenarios) ───────────────────────── */

function lifeHorizon(days: number, expiring: number, value: number) {
  return {
    horizon_days: days,
    weekly_uses: 2.33,
    used_sessions: 20,
    unused_sessions: 5,
    expiring_sessions: expiring,
    unused_expiry_value_krw: value,
    expires_within_horizon: value > 0,
    basis: "만료까지 51일 · 이 속도면 약 8회가 만료 시 소멸 예상",
  };
}

function lifeComparison(
  days: number,
  baseValue: number,
  changedValue: number,
  deltaSessions: number,
  direction: "more_loss" | "less_loss" | "same",
) {
  return {
    horizon_days: days,
    baseline: lifeHorizon(days, baseValue > 0 ? 8 : 0, baseValue),
    changed: lifeHorizon(days, changedValue > 0 ? 15.48 : 0, changedValue),
    delta_unused_sessions: deltaSessions,
    delta_unused_expiry_value_krw: changedValue - baseValue,
    direction,
  };
}

const lifeComparisons = [
  lifeComparison(30, 0, 0, 0, "same"),
  lifeComparison(60, 480000, 928800, 7.48, "more_loss"),
  lifeComparison(90, 480000, 928800, 7.48, "more_loss"),
];

/** 백엔드 POST /api/twin/life-scenarios (pass_id 지정 시 단건 평면 응답) 그대로 */
const lifeScenarioFlat = {
  as_of: "2026-11-25",
  changes: [
    { kind: "job_change", label: "이직·취업", weekly_factor: 0.7, why: "주간 시간이 줄어든다고 가정", assumption: "기본 가정값" },
    { kind: "relocation", label: "이사", weekly_factor: 0.8, why: "이동 거리가 늘어난다고 가정", assumption: "기본 가정값" },
  ],
  combined_weekly_factor: 0.56,
  horizons: [30, 60, 90],
  count: 1,
  note: "생활 변화 계수는 '이렇게 바뀐다고 가정'한 값이에요. 실제 이용 속도는 달라질 수 있어요",
  pass_id: "pass-1",
  product_name: "40회 이용권",
  expires_on: "2027-01-15",
  days_left: 51,
  total_sessions: 40,
  used_sessions: 15,
  remaining_sessions: 25,
  price_krw: 2400000,
  baseline_weekly_uses: 2.33,
  pace_source: "usage_log",
  pace_basis: "18일 동안 6회 사용 기록",
  status: "ok",
  reason: null,
  message: null,
  changes_weekly_uses: 1.31,
  comparison: { "30": lifeComparisons[0], "60": lifeComparisons[1], "90": lifeComparisons[2] },
  comparisons: lifeComparisons,
};

test("lifeScenarios: POST /api/twin/life-scenarios 로 고른 변화를 보내고 30·60·90일 비교를 정규화한다", async () => {
  const { fetch, calls } = mockFetch((url) => (url.endsWith("/api/session") ? okSession() : jsonResponse(lifeScenarioFlat)));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const result = await api.lifeScenarios({
    pass_id: "pass-1",
    changes: [{ kind: "job_change" }, { kind: "relocation" }],
  });

  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, "http://backend.test/api/session");
  const call = calls[1];
  assert.equal(call.url, "http://backend.test/api/twin/life-scenarios");
  assert.equal(call.init.method, "POST");
  assert.equal(call.init.credentials, "include");
  // 계수는 서버 기본 가정값을 쓰도록 kind만 보낸다 (extra=forbid라 필요한 필드만)
  assert.deepEqual(bodyOf(call), { pass_id: "pass-1", changes: [{ kind: "job_change" }, { kind: "relocation" }] });

  assert.equal(result.combined_weekly_factor, 0.56);
  assert.equal(result.changes[1].label, "이사");
  assert.equal(result.passes.length, 1);
  const pass = result.passes[0];
  assert.equal(pass.pass_id, "pass-1");
  assert.equal(pass.status, "ok");
  assert.equal(pass.baseline_weekly_uses, 2.33);
  assert.equal(pass.changes_weekly_uses, 1.31);
  // comparison 객체({ "30":… })를 기간 순 목록으로 바꾼다
  assert.deepEqual(pass.comparisons.map((c) => c.horizon_days), [30, 60, 90]);
  assert.equal(pass.comparisons[1].baseline.unused_expiry_value_krw, 480000);
  assert.equal(pass.comparisons[1].changed.unused_expiry_value_krw, 928800);
  assert.equal(pass.comparisons[1].delta_unused_expiry_value_krw, 448800);
  assert.equal(pass.comparisons[1].direction, "more_loss");
  assert.equal(pass.comparisons[2].horizon_days, 90);
  assert.equal(pass.comparisons[2].delta_unused_expiry_value_krw, 448800);
});

test("lifeScenarios: 백엔드 422(unknown_change)는 그대로 오류로 올려보내고 숫자를 만들지 않는다", async () => {
  const { fetch } = mockFetch((url) =>
    url.endsWith("/api/session")
      ? okSession()
      : jsonResponse({ error: "unknown_change", detail: "알 수 없는 생활 변화: 'nope'" }, 422),
  );
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  await assert.rejects(
    () => api.lifeScenarios({ pass_id: "pass-1", changes: [{ kind: "nope" }] }),
    (err: unknown) => err instanceof V2ApiError && err.status === 422 && err.code === "unknown_change",
  );
  const info = describeV2Error(new V2ApiError(422, "unknown_change", "알 수 없는 생활 변화: 'nope'"));
  assert.equal(info.status, 422);
  assert.match(info.detail, /알 수 없는 생활 변화/);
});

test("normalizeLifeScenarios: {passes:[…]} 목록과 status=unknown(비교 없음)을 받아들이고, 깨진 응답은 거부한다", () => {
  const unknownPass = {
    pass_id: "pass-2",
    product_name: "10회 이용권",
    as_of: "2026-11-25",
    status: "unknown",
    reason: "insufficient_data",
    message: "남은 횟수나 이용 속도를 알 수 없어 생활 변화 시나리오를 계산하지 않았어요",
    baseline_weekly_uses: null,
    changes_weekly_uses: null,
    comparison: null,
    comparisons: null,
  };
  const list = normalizeLifeScenarios({
    as_of: "2026-11-25",
    changes: lifeScenarioFlat.changes,
    combined_weekly_factor: 0.56,
    horizons: [30, 60, 90],
    count: 2,
    note: lifeScenarioFlat.note,
    passes: [lifeScenarioFlat, unknownPass],
  });
  assert.equal(list.passes.length, 2);
  assert.equal(list.passes[0].comparisons.length, 3);
  assert.equal(list.passes[1].status, "unknown");
  assert.deepEqual(list.passes[1].comparisons, []);
  assert.equal(list.passes[1].baseline_weekly_uses, null);

  // status=ok인데 비교 숫자가 없으면 0원으로 지어내지 않고 거절
  assert.throws(
    () =>
      normalizeLifeScenarios({
        as_of: "2026-11-25",
        changes: lifeScenarioFlat.changes,
        combined_weekly_factor: 0.56,
        horizons: [30, 60, 90],
        passes: [{ pass_id: "x", status: "ok", comparisons: [] }],
      }),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
  assert.throws(
    () => normalizeLifeScenarios({ ok: true }),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
  assert.throws(
    () =>
      normalizeLifeScenarios({
        as_of: "2026-11-25",
        changes: lifeScenarioFlat.changes,
        combined_weekly_factor: 0.56,
        horizons: [30, 60, 90],
        passes: [{ pass_id: "x", status: "ok", comparisons: [{ horizon_days: 30, delta_unused_expiry_value_krw: 0 }] }],
      }),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
});

/* ───────────────────────── 장터 (/api/market) ───────────────────────── */

const listingView = {
  listing_id: "lst-1",
  kind: "listing",
  status: "active",
  industry: "헬스",
  region: "서울 금천구",
  district: "금천구",
  neighborhood: null,
  business_name: "바디핏",
  branch: "가산점",
  remaining_sessions: 20,
  total_sessions: 32,
  price: 150000,
  asking_price: 150000,
  original_price: 640000,
  price_per_session: 7500,
  expires_on: "2027-01-10",
  days_left: 19,
  transfer_fee: null,
  transfer_fee_known: false,
  created_at: "2026-12-22T09:00:00+09:00",
  updated_at: "2026-12-22T09:00:00+09:00",
  flags: [{ code: "fee_unknown", label: "양도 수수료 확인 필요" }],
  check: { attached: true, check_id: "chk-abc123", share_token: null, summary: { overall: "amber" }, masked: true },
  description: "가산점 인근, 주 3회 가능",
};

const wantedView = {
  wanted_id: "wnt-1",
  kind: "wanted",
  status: "active",
  industry: "헬스",
  region: "서울 금천구",
  district: "금천구",
  neighborhood: null,
  max_budget: 150000,
  budget: 150000,
  min_remaining_sessions: 10,
  max_price_per_session: null,
  min_days_left: null,
  created_at: "2026-12-22T09:10:00+09:00",
  updated_at: "2026-12-22T09:10:00+09:00",
  description: "주 3회 가능",
};

const matchView = {
  listing_id: "lst-1",
  wanted_id: "wnt-1",
  score: 95,
  max_score: 100,
  breakdown: { industry: 30, region: 25, remaining_sessions: 15, budget: 20, expiry: 5 },
  reasons: ["같은 지역", "남은 20회 ≥ 희망 10회", "150,000원 ≤ 예산 150,000원", "만료까지 19일"],
  listing: listingView,
  wanted: wantedView,
};

const pricesOk = {
  status: "ok",
  sample_count: 1,
  as_of: "2026-12-22",
  filters: { industry: "헬스", region: "금천구" },
  groups: [
    {
      region: "서울 금천구",
      industry: "헬스",
      sample_count: 1,
      price_per_session: { median: 7500, min: 7500, max: 7500, sample_count: 1 },
      asking_price: { median: 150000, min: 150000, max: 150000, sample_count: 1 },
      median_price_per_session: 7500,
      range_price_per_session: { min: 7500, max: 7500 },
      basis: "현재 세션 저장소에 등록된 활성 양도 매물 표본",
    },
  ],
  note: "표본이 3건 미만이면 참고용이에요. 실제 시세는 업종·지점·잔여 횟수·만료일에 따라 달라요",
};

test("listListings: 세션을 먼저 열고, 백엔드 쿼리(industry·region…)를 그대로 보내며 0건은 0건으로 돌려준다", async () => {
  const { fetch, calls } = mockFetch((url, init) => {
    if (url.endsWith("/api/session") && init.method === "POST") return okSession();
    if (url.includes("/api/market/listings")) return jsonResponse({ items: [], count: 0, as_of: "2026-12-22", filters: {} });
    throw new Error(`unexpected ${url}`);
  });
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const list = await api.listListings({ industry: "헬스", region: "금천구", minPrice: 100000, maxPrice: 200000, minRemainingSessions: 10, hasCheck: true });

  assert.equal(calls[0].url, "http://backend.test/api/session");
  const listCall = calls.find((c) => c.url.includes("/api/market/listings"))!;
  assert.equal(
    listCall.url,
    "http://backend.test/api/market/listings?industry=%ED%97%AC%EC%8A%A4&region=%EA%B8%88%EC%B2%9C%EA%B5%AC&min_price=100000&max_price=200000&min_remaining_sessions=10&has_check=true",
  );
  assert.equal(listCall.init.method, "GET");
  assert.deepEqual(list.items, []);
  assert.equal(list.count, 0);

  const noQuery = mockFetch((url) => (url.endsWith("/api/session") ? okSession() : jsonResponse([])));
  const api2 = createV2Api({ baseUrl: "http://backend.test", fetch: noQuery.fetch });
  const bare = await api2.listListings();
  assert.equal(noQuery.calls[1].url, "http://backend.test/api/market/listings");
  assert.equal(bare.count, 0);
});

test("listListings: 매물 응답(industry·region·price·flags·check)을 그대로 읽고, 형식이 깨진 항목은 거부한다", async () => {
  const { fetch } = mockFetch((url) =>
    url.endsWith("/api/session") ? okSession() : jsonResponse({ items: [listingView], count: 1, as_of: "2026-12-22" }),
  );
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const list = await api.listListings();
  const item = list.items[0];
  assert.equal(item.listing_id, "lst-1");
  assert.equal(item.industry, "헬스");
  assert.equal(item.region, "서울 금천구");
  assert.equal(item.price, 150000);
  assert.equal(item.asking_price, 150000);
  assert.equal(item.price_per_session, 7500);
  assert.equal(item.remaining_sessions, 20);
  assert.equal(item.days_left, 19);
  assert.equal(item.transfer_fee_known, false);
  assert.deepEqual(item.flags, [{ code: "fee_unknown", label: "양도 수수료 확인 필요" }]);
  assert.equal(item.check?.attached, true);

  const bad = mockFetch((url) => (url.endsWith("/api/session") ? okSession() : jsonResponse({ items: [{ listing_id: "lst-2" }], count: 1 })));
  const api2 = createV2Api({ baseUrl: "http://backend.test", fetch: bad.fetch });
  await assert.rejects(
    () => api2.listListings(),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
});

test("listWanted·registerWanted·listMatches: WantedIn 본문과 매칭 점수 응답을 백엔드와 1:1로 주고받는다", async () => {
  const { fetch, calls } = mockFetch((url, init) => {
    if (url.endsWith("/api/session") && init.method === "POST") return okSession();
    if (url.includes("/api/market/wanted") && init.method === "POST") return jsonResponse(wantedView, 201);
    if (url.includes("/api/market/wanted")) return jsonResponse({ items: [wantedView], count: 1 });
    if (url.includes("/api/market/matches")) {
      return jsonResponse({ items: [matchView], count: 1, max_score: 100, min_score: 0, as_of: "2026-12-22", method: "deterministic_weights: industry 30 · region 25 · remaining 15 · budget 20 · expiry 10" });
    }
    throw new Error(`unexpected ${url}`);
  });
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });

  const list = await api.listWanted({ industry: "헬스", region: "금천구" });
  assert.equal(list.count, 1);
  assert.equal(list.items[0].max_budget, 150000);
  assert.equal(list.items[0].min_remaining_sessions, 10);
  const wantedCall = calls.find((c) => c.url.includes("/api/market/wanted") && c.init.method === "GET")!;
  assert.equal(wantedCall.url, "http://backend.test/api/market/wanted?industry=%ED%97%AC%EC%8A%A4&region=%EA%B8%88%EC%B2%9C%EA%B5%AC");

  const created = await api.registerWanted({ industry: "헬스", region: "서울 금천구", district: "금천구", max_budget: 150000, min_remaining_sessions: 10, description: "주 3회 가능" });
  assert.equal(created.wanted_id, "wnt-1");
  const postCall = calls.find((c) => c.url.endsWith("/api/market/wanted") && c.init.method === "POST")!;
  assert.deepEqual(bodyOf(postCall), { industry: "헬스", region: "서울 금천구", district: "금천구", max_budget: 150000, min_remaining_sessions: 10, description: "주 3회 가능" });

  const matches = await api.listMatches();
  assert.equal(matches.count, 1);
  assert.equal(matches.max_score, 100);
  const m = matches.items[0];
  assert.equal(m.score, 95);
  assert.equal(m.max_score, 100);
  assert.equal(m.listing.listing_id, "lst-1");
  assert.equal(m.wanted.max_budget, 150000);
  assert.deepEqual(m.reasons, matchView.reasons);
  assert.ok(matches.method?.includes("deterministic_weights"));
});

test("listPrices: 표본이 있으면 그룹 통계를 읽고, insufficient_data(표본 0건)는 0건 그대로 둔다(지어내지 않음)", async () => {
  const { fetch, calls } = mockFetch((url, init) => {
    if (url.endsWith("/api/session") && init.method === "POST") return okSession();
    if (url.includes("/api/market/prices")) return jsonResponse(pricesOk);
    throw new Error(`unexpected ${url}`);
  });
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const prices = await api.listPrices({ region: "금천구", industry: "헬스" });
  const priceCall = calls.find((c) => c.url.includes("/api/market/prices"))!;
  assert.equal(priceCall.url, "http://backend.test/api/market/prices?industry=%ED%97%AC%EC%8A%A4&region=%EA%B8%88%EC%B2%9C%EA%B5%AC");
  assert.equal(prices.status, "ok");
  assert.equal(prices.sample_count, 1);
  assert.equal(prices.groups[0].region, "서울 금천구");
  assert.equal(prices.groups[0].price_per_session?.median, 7500);
  assert.equal(prices.groups[0].asking_price.median, 150000);
  assert.equal(prices.groups[0].price_per_day, null);

  const insufficient = {
    status: "insufficient_data",
    reason: "no_listing_samples",
    sample_count: 0,
    as_of: "2026-12-22",
    filters: {},
    groups: [],
    note: "표본이 없어 시세를 지어내지 않아요. 매물이 등록되면 그때 계산해요",
  };
  const noSamples = mockFetch((url) => (url.endsWith("/api/session") ? okSession() : jsonResponse(insufficient)));
  const api2 = createV2Api({ baseUrl: "http://backend.test", fetch: noSamples.fetch });
  const zero = await api2.listPrices();
  assert.equal(zero.status, "insufficient_data");
  assert.equal(zero.sample_count, 0);
  assert.deepEqual(zero.groups, []);
  assert.match(zero.note ?? "", /지어내지 않아요/);

  const bad = mockFetch((url) => (url.endsWith("/api/session") ? okSession() : jsonResponse({ status: "ok", sample_count: 1, as_of: "2026-12-22", groups: [{ region: "서울", industry: "헬스" }] })));
  const api3 = createV2Api({ baseUrl: "http://backend.test", fetch: bad.fetch });
  await assert.rejects(
    () => api3.listPrices(),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
});

/* ───────────────────────── 미연결·오류를 성공으로 바꾸지 않는다 ───────────────────────── */

test("연결 실패(네트워크)는 status 0·network_error로 던지고 '연결하지 못했어요'로 안내한다", async () => {
  const { fetch } = mockFetch(() => {
    throw new TypeError("fetch failed: ECONNREFUSED");
  });
  const api = createV2Api({ baseUrl: "http://127.0.0.1:9", fetch });

  for (const call of [
    () => api.analyzeCheck({ text: "위약금 30%" }),
    () => api.listListings(),
    () => api.getSharedReport("tok"),
    () => api.getTwinSummary(),
  ]) {
    await assert.rejects(call, (err: unknown) => {
      assert.ok(err instanceof V2ApiError);
      assert.equal(err.status, 0);
      assert.equal(err.code, "network_error");
      const info = describeV2Error(err);
      assert.equal(info.disconnected, true);
      assert.equal(info.title, "연결하지 못했어요");
      return true;
    });
  }
});

test("세션 시작(POST /api/session)이 실패하면 트윈 API를 부르지 않고 미연결 오류로 멈춘다", async () => {
  const { fetch, calls } = mockFetch((url) => {
    if (url.endsWith("/api/session")) throw new TypeError("fetch failed");
    throw new Error("twin must not be called");
  });
  const api = createV2Api({ baseUrl: "http://127.0.0.1:9", fetch });
  await assert.rejects(
    () => api.getTwinSummary(),
    (err: unknown) => err instanceof V2ApiError && err.status === 0 && err.code === "network_error",
  );
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://127.0.0.1:9/api/session");
});

test("501(결제 미연결 등)은 성공이 아니라 '아직 연결되지 않은 기능' 안내로 바꾼다", async () => {
  const { fetch } = mockFetch(() => jsonResponse({ error: "payment_not_configured", detail: "실제 결제가 아직 연결되지 않았어요. 지금은 잠금 해제를 처리하지 않습니다." }, 501));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  await assert.rejects(
    () => api.shareCheck("chk-1"),
    (err: unknown) => {
      assert.ok(err instanceof V2ApiError);
      assert.equal(err.status, 501);
      assert.equal(err.code, "payment_not_configured");
      const info = describeV2Error(err);
      assert.equal(info.disconnected, false);
      assert.equal(info.title, "결제가 아직 연결되지 않았어요");
      assert.match(info.detail, /연결되지 않았어요/);
      return true;
    },
  );
});

test("200이어도 JSON이 아니거나(HTML) 빈 본문이면 invalid_response — 가짜 성공을 만들지 않는다", async () => {
  const html = mockFetch(() => new Response("<!DOCTYPE html><html><body>Not Found</body></html>", { status: 200, headers: { "Content-Type": "text/html" } }));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch: html.fetch });
  await assert.rejects(
    () => api.listListings(),
    (err: unknown) => {
      assert.ok(err instanceof V2ApiError);
      assert.equal(err.code, "invalid_response");
      assert.equal(describeV2Error(err).title, "결과를 확인하지 못했어요");
      return true;
    },
  );

  const empty = mockFetch(() => new Response("", { status: 201 }));
  const api2 = createV2Api({ baseUrl: "http://backend.test", fetch: empty.fetch });
  await assert.rejects(
    () => api2.analyzeCheck({ text: "위약금 30%" }),
    (err: unknown) => err instanceof V2ApiError && err.code === "invalid_response",
  );
});

test("호출부가 끊은 요청(AbortError)은 오류 안내로 바꾸지 않고 그대로 올려보낸다", async () => {
  const controller = new AbortController();
  controller.abort();
  const { fetch } = mockFetch((_url, init) => {
    throw init.signal?.reason ?? new DOMException("Aborted", "AbortError");
  });
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  await assert.rejects(
    () => api.listListings({}, { signal: controller.signal }),
    (err: unknown) => !(err instanceof V2ApiError) && (err as Error).name === "AbortError",
  );
});

test("describeV2Error: 404(일반)·422·429·500을 화면 문구로 바꾼다", () => {
  assert.equal(describeV2Error(new V2ApiError(404, "http_404", "Not Found")).title, "찾을 수 없어요");
  assert.match(describeV2Error(new V2ApiError(404, "http_404", "Not Found")).detail, /준비되지 않은 기능/);
  assert.equal(describeV2Error(new V2ApiError(422, "empty_text", "점검할 계약서나 텍스트를 입력해 주세요")).title, "입력한 내용을 다시 확인해 주세요");
  assert.equal(describeV2Error(new V2ApiError(422, "empty_text", "점검할 계약서나 텍스트를 입력해 주세요")).detail, "점검할 계약서나 텍스트를 입력해 주세요");
  assert.equal(describeV2Error(new V2ApiError(429, "service_budget_exceeded", "오늘 사용할 수 있는 양을 다 썼어요")).title, "잠시 쉬었다가 다시 시도해 주세요");
  assert.equal(describeV2Error(new V2ApiError(500, "internal", "")).title, "잠시 문제가 생겼어요");
  assert.equal(describeV2Error(new Error("boom")).title, "잠시 문제가 생겼어요");
});

/* ───────────────────────── 결제(PG 체크아웃) API ───────────────────────── */

const billingPayment = {
  payment_id: "pay-abc123",
  plan_id: "report_single",
  amount_krw: 2900,
  status: "pending",
  test_mode: false,
  real_payment: false,
  pg_provider: "toss",
  withdrawn_consent_at: "2026-12-23T12:00:00+09:00",
  withdrawal_consent_version: "2026-12-23.v1",
  idempotent_replay: false,
};

const checkoutReady = {
  catalog_version: "2026-12-22.hypothesis",
  payment_test_mode: false,
  payment_gate: {
    billing_provider: "toss",
    provider_configured: true,
    real_pg_connected: true,
    missing_env: [],
  },
};

test("getBillingCheckoutReady: /api/billing/plans의 실제 PG 준비 상태만 읽는다", async () => {
  const { fetch, calls } = mockFetch(() => jsonResponse(checkoutReady));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const ready = await api.getBillingCheckoutReady();
  assert.equal(calls[0].url, "http://backend.test/api/billing/plans");
  assert.deepEqual(ready, {
    billing_provider: "toss",
    provider_configured: true,
    real_pg_connected: true,
    payment_test_mode: false,
    missing_env: [],
  });

  const notReady = mockFetch(() =>
    jsonResponse({
      payment_test_mode: false,
      payment_gate: { billing_provider: "toss", provider_configured: false, missing_env: ["TOSS_PAYMENTS_CLIENT_KEY"] },
    }),
  );
  const api2 = createV2Api({ baseUrl: "http://backend.test", fetch: notReady.fetch });
  const ready2 = await api2.getBillingCheckoutReady();
  assert.equal(ready2.provider_configured, false);
  assert.deepEqual(ready2.missing_env, ["TOSS_PAYMENTS_CLIENT_KEY"]);
});

test("createBillingPayment: 세션을 연 뒤 청약철회 동의·멱등키를 그대로 보낸다", async () => {
  const { fetch, calls } = mockFetch((url) => {
    if (url.endsWith("/api/session")) return okSession();
    if (url.endsWith("/api/billing/payments")) return jsonResponse(billingPayment, 201);
    throw new Error(`unexpected ${url}`);
  });
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const body = {
    plan_id: "report_single",
    idempotency_key: "checkout-report_single-1",
    amount_krw: 2900,
    withdrawal_consent: { agreed: true, wording_version: "2026-12-23.v1", agreed_at: "2026-12-23T03:00:00.000Z" },
  };
  const created = await api.createBillingPayment(body);
  assert.equal(calls[0].url, "http://backend.test/api/session");
  assert.equal(calls[1].url, "http://backend.test/api/billing/payments");
  assert.equal(calls[1].init.method, "POST");
  assert.equal(calls[1].init.credentials, "include");
  assert.deepEqual(bodyOf(calls[1]), body);
  assert.equal(created.payment_id, "pay-abc123");
  assert.equal(created.status, "pending");
  assert.equal(created.withdrawn_consent_at, "2026-12-23T12:00:00+09:00");
  assert.equal(created.withdrawal_consent_version, "2026-12-23.v1");
});

test("createBillingPayment: 서버가 422 withdrawal_consent_required를 주면 코드·문구를 보존한다", async () => {
  const { fetch } = mockFetch((url) =>
    url.endsWith("/api/session")
      ? okSession()
      : jsonResponse({ error: "withdrawal_consent_required", detail: "디지털 콘텐츠 청약철회 제한 안내에 동의해야 결제를 진행할 수 있어요" }, 422),
  );
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  await assert.rejects(
    () =>
      api.createBillingPayment({
        plan_id: "report_single",
        idempotency_key: "k1",
        withdrawal_consent: { agreed: false, wording_version: "2026-12-23.v1" },
      }),
    (err: unknown) => {
      assert.ok(err instanceof V2ApiError);
      assert.equal(err.status, 422);
      assert.equal(err.code, "withdrawal_consent_required");
      return true;
    },
  );
});

test("startBillingCheckout: 주문번호 주소로 결제창 파라미터를 받고 시크릿 키는 오지 않는다", async () => {
  const session = {
    payment_id: "pay-abc123",
    payment_status: "pending",
    amount_krw: 2900,
    hypothesis: true,
    provider: "toss",
    order_id: "pay-abc123",
    order_name: "단건 안심 리포트",
    currency: "KRW",
    client_fields: { clientKey: "test_ck_unit", orderId: "pay-abc123", amount: { currency: "KRW", value: 2900 } },
    real_pg_connected: true,
  };
  const { fetch, calls } = mockFetch((url) => {
    if (url.endsWith("/api/session")) return okSession();
    if (url.endsWith("/api/billing/payments/pay-abc123/checkout")) return jsonResponse(session);
    throw new Error(`unexpected ${url}`);
  });
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const out = await api.startBillingCheckout("pay-abc123", {
    success_url: "https://ttedon.example/check/payment/success/chk-1",
    fail_url: "https://ttedon.example/check/payment/fail/chk-1",
  });
  const call = calls.find((c) => c.url.includes("/checkout"))!;
  assert.equal(call.init.method, "POST");
  assert.deepEqual(bodyOf(call), {
    success_url: "https://ttedon.example/check/payment/success/chk-1",
    fail_url: "https://ttedon.example/check/payment/fail/chk-1",
  });
  assert.equal(out.provider, "toss");
  assert.equal(out.order_id, "pay-abc123");
  assert.equal(out.client_fields.clientKey, "test_ck_unit");
  assert.equal(out.real_pg_connected, true);
});

test("confirmBillingPayment: paymentKey·amount를 보내고 paid 여부를 돌려준다", async () => {
  const { fetch, calls } = mockFetch((url) => {
    if (url.endsWith("/api/session")) return okSession();
    if (url.endsWith("/api/billing/payments/pay-abc123/confirm")) {
      return jsonResponse({
        payment_id: "pay-abc123",
        status: "paid",
        amount_krw: 2900,
        real_payment: true,
        idempotent_replay: false,
        provider: "toss",
      });
    }
    throw new Error(`unexpected ${url}`);
  });
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const confirmed = await api.confirmBillingPayment("pay-abc123", { payment_key: "pk_live_1", amount_krw: 2900 });
  const call = calls.find((c) => c.url.includes("/confirm"))!;
  assert.equal(call.init.method, "POST");
  assert.deepEqual(bodyOf(call), { payment_key: "pk_live_1", amount_krw: 2900 });
  assert.equal(confirmed.status, "paid");
  assert.equal(confirmed.real_payment, true);
});

test("unlockCheck: 결제 id를 /api/check/{id}/unlock에 보내고 잠금 해제 결과를 돌려준다", async () => {
  const unlockedView = {
    ...checkView,
    paid: true,
    preview: false,
    locked_count: 0,
    unlock: {
      price_krw: 2900,
      available: false,
      endpoint: "/api/check/chk-abc123/unlock",
      payment_connected: true,
      billing_provider: "toss",
      payment_test_mode: false,
      note: "잠금 해제됨",
    },
  };
  const { fetch, calls } = mockFetch((url) => {
    if (url.endsWith("/api/session")) return okSession();
    if (url.endsWith("/api/check/chk-abc123/unlock")) return jsonResponse(unlockedView);
    throw new Error(`unexpected ${url}`);
  });
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const view = await api.unlockCheck("chk-abc123", { payment_id: "pay-abc123" });
  const call = calls.find((c) => c.url.includes("/unlock"))!;
  assert.equal(call.init.method, "POST");
  assert.deepEqual(bodyOf(call), { payment_id: "pay-abc123" });
  assert.equal(view.paid, true);
  assert.equal(view.unlock.payment_connected, true);
  assert.equal(view.unlock.billing_provider, "toss");
  assert.equal(view.unlock.payment_test_mode, false);
});

test("parseCheckView: 예전 응답(billing_provider·payment_test_mode 없음)도 미연결로 안전하게 읽는다", async () => {
  const { fetch } = mockFetch(() => jsonResponse(checkView));
  const api = createV2Api({ baseUrl: "http://backend.test", fetch });
  const view = await api.getCheck("chk-abc123");
  assert.equal(view.unlock.payment_connected, false);
  assert.equal(view.unlock.billing_provider, "none");
  assert.equal(view.unlock.payment_test_mode, false);
});

test("listPrices: 횟수 없이 기간만 적힌 매물 그룹이 섞여도 나머지 시세를 그대로 읽는다", async () => {
  const empty = { median: null, min: null, max: null, sample_count: 0 };
  const day = { median: 1500, min: 1500, max: 1500, sample_count: 1 };
  const periodOnly = { ...pricesOk.groups[0], region: "마포구", price_per_session: empty, median_price_per_session: null, range_price_per_session: null, price_per_day: day };
  const { fetch } = mockFetch((url, init) => {
    if (url.endsWith("/api/session") && init.method === "POST") return okSession();
    return jsonResponse({ ...pricesOk, sample_count: 2, groups: [...pricesOk.groups, periodOnly] });
  });
  const { groups } = await createV2Api({ baseUrl: "http://backend.test", fetch }).listPrices({});
  assert.equal(groups[0].price_per_session?.median, 7500);
  assert.equal(groups[1].price_per_session, null);
  assert.equal(groups[1].price_per_day?.median, 1500);
});
