import assert from "node:assert/strict";
import { test } from "node:test";
import { ApiError } from "./api.ts";
import {
  ANDROID_BODY_EXAMPLE, ANDROID_CANNOT, ANDROID_FILTER_RULES, ANDROID_READY, ENTRY_LABELS, SOURCE_LABELS,
  categoryBadge, endpointFor, formatWhen, formatWon, ingestApi, iosSteps, loanLine, loanProgress, sampleEvent,
  sendTestEvent, shortcutBody, timelineBadge, tokenState, tokenUsage,
  type IngestTimeline, type IngestToken,
} from "./ingest.ts";

const token = (over: Partial<IngestToken> = {}): IngestToken => ({
  token_id: "itk-1", label: "내 아이폰", created_at: "2026-12-23T09:00:00+09:00", daily_limit: 100,
  revoked_at: null, last_used_at: null, last_used_on: null, last_source: null, total_events: 0, used_today: 0, remaining_today: 100, ...over,
});
const timeline = (over: Partial<IngestTimeline> = {}): IngestTimeline => ({
  timeline_id: "tl-1", sender_name: "김민수", created_at: "", updated_at: "", entries: [], loan: null,
  counts: { total: 0, pass_payment: 0, refund_closure: 0, loan: 0 }, ...over,
});
const loan = (over: Partial<NonNullable<IngestTimeline["loan"]>> = {}) => ({
  principal: 500_000, repaid: 0, balance: 500_000, due_on: null, status: "candidate" as const, warning: false, ...over,
});

test("금액·시각 표시는 한국 시간·원 표기로 고정된다", () => {
  assert.equal(formatWon(500_000), "500,000원");
  assert.equal(formatWon(null), "금액 미확인");
  assert.equal(formatWhen("2026-12-23T00:00:00+00:00"), "12월 23일 09:00");
  assert.equal(formatWhen("2026-12-23T09:00:00+09:00"), "12월 23일 09:00");
  assert.equal(formatWhen("not-a-date"), "not-a-date");
});

test("사람별 타임라인 배지는 미상환 경고를 가장 먼저 보여 준다", () => {
  assert.deepEqual(timelineBadge(timeline({ loan: loan({ warning: true, balance: 200_000, repaid: 300_000, status: "active" }) })), { label: "미상환 경고", tone: "coral" });
  assert.deepEqual(timelineBadge(timeline({ loan: loan({ status: "repaid", balance: 0, repaid: 500_000 }) })), { label: "다 갚았어요", tone: "forest" });
  assert.deepEqual(timelineBadge(timeline({ loan: loan() })), { label: "차용 후보", tone: "amber" });
  assert.deepEqual(timelineBadge(timeline({ loan: loan({ status: "active", balance: 200_000, repaid: 300_000 }) })), { label: "갚는 중", tone: "forest" });
  assert.deepEqual(timelineBadge(timeline({ counts: { total: 1, pass_payment: 0, refund_closure: 1, loan: 0 } })), { label: "환불·폐업 신호", tone: "coral" });
  assert.deepEqual(timelineBadge(timeline({ counts: { total: 1, pass_payment: 1, refund_closure: 0, loan: 0 } })), { label: "이용권 결제 후보", tone: "amber" });
  assert.deepEqual(timelineBadge(timeline()), { label: "기록", tone: "line" });
});

test("차용 잔액·진행률 계산", () => {
  assert.equal(loanProgress(null), 0);
  assert.equal(loanProgress(loan()), 0);
  assert.equal(loanProgress(loan({ repaid: 300_000, balance: 200_000, status: "active" })), 0.6);
  assert.equal(loanProgress(loan({ principal: 0 })), 0);
  assert.equal(loanLine(loan({ repaid: 300_000, balance: 200_000, due_on: "2027-01-15", status: "active" })), "잔액 200,000원 · 갚은 돈 300,000원 · 기한 2027-01-15");
  assert.equal(loanLine(loan({ principal: null, balance: null, status: "active" })), "원금 미확인");
  assert.equal(loanLine(null), null);
});

test("이벤트 배지·토큰 상태·사용량 문구", () => {
  assert.deepEqual(categoryBadge({ category: "general_ignore", ignored: true }), { label: "무시", tone: "line" });
  assert.deepEqual(categoryBadge({ category: "loan", ignored: false }), { label: "차용", tone: "amber" });
  assert.deepEqual(categoryBadge({ category: "pass_payment", ignored: false }), { label: "이용권 결제 후보", tone: "forest" });
  assert.deepEqual(categoryBadge({ category: "refund_closure", ignored: false }), { label: "환불·폐업 신호", tone: "coral" });
  assert.deepEqual(tokenState(token()), { label: "사용 중", tone: "forest" });
  assert.deepEqual(tokenState(token({ revoked_at: "2026-12-23T10:00:00+09:00" })), { label: "폐기됨", tone: "line" });
  assert.equal(tokenUsage(token({ used_today: 3, daily_limit: 100 })), "오늘 3 / 100번");
  assert.equal(SOURCE_LABELS.android_notification, "Android 알림");
  assert.equal(ENTRY_LABELS.loan_reask_warning, "미상환 경고");
});

test("단축어 주소는 로컬 기본값이면 화면 주소의 /api 프록시를 쓴다", () => {
  assert.equal(endpointFor("http://localhost:8000/"), "http://localhost:8000/api/ingest/event");
  assert.equal(endpointFor("http://localhost:8000", "https://ttedon.vercel.app"), "https://ttedon.vercel.app/api/ingest/event");
  assert.equal(endpointFor("https://api.ttedon.example", "https://ttedon.vercel.app"), "https://api.ttedon.example/api/ingest/event");
  assert.equal(endpointFor("http://localhost:8000", "http://localhost:3000"), "http://localhost:8000/api/ingest/event");
});

test("iOS 3스텝 가이드와 요청 본문 예시는 연결에 필요한 값을 모두 담는다", () => {
  const steps = iosSteps("https://ttedon.vercel.app/api/ingest/event");
  assert.equal(steps.length, 3);
  assert.deepEqual(steps.map((s) => s.no), ["01", "02", "03"]);
  assert.ok(steps[0].lines.some((l) => l.includes("https://ttedon.vercel.app/api/ingest/event")));
  assert.ok(steps[0].lines.some((l) => l.includes("Authorization: Bearer")));
  assert.ok(steps[1].lines.some((l) => l.includes("카톡")));
  for (const source of ["ios_sms", "ios_email", "ios_share"] as const) {
    const body = JSON.parse(shortcutBody(source));
    assert.equal(body.source, source);
    for (const key of ["sender_name", "text", "occurred_at", "external_id"]) assert.ok(key in body, `${source}:${key}`);
  }
  // 서버 스키마(source 4종)와 안내 문구가 같은 값을 쓴다
  assert.deepEqual(Object.keys(SOURCE_LABELS).sort(), ["android_notification", "ios_email", "ios_share", "ios_sms"]);
});

test("Android 안내는 준비물·한계·1차 필터를 그대로 담는다", () => {
  assert.equal(ANDROID_READY.includes("NotificationListenerService"), true);
  assert.deepEqual(ANDROID_CANNOT, ["무음·알림 끄기", "실시간 대화 열람 중", "미리보기 꺼짐"]);
  assert.equal(ANDROID_FILTER_RULES.filter((r) => r.ok).length, 2);
  const body = JSON.parse(ANDROID_BODY_EXAMPLE);
  assert.equal(body.source, "android_notification");
  for (const key of ["sender_name", "text", "occurred_at", "external_id"]) assert.ok(key in body, key);
});

test("토큰 API는 세션 요청으로 부르고 경로가 맞다", async (t) => {
  const calls: { url: string; init: RequestInit }[] = [];
  t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    if (init.method === "DELETE") return Response.json({ revoked: true, token_id: "itk/1", revoked_at: "2026-12-23T10:00:00+09:00" });
    if (init.method === "POST") return Response.json({ token: "tdi_x", token_id: "itk-1", label: "내 기기", created_at: "", daily_limit: 100, note: "" });
    return Response.json({ tokens: [], default_daily_limit: 100, max_daily_limit: 500 });
  });
  await ingestApi.tokens();
  await ingestApi.createToken({ label: "내 아이폰", daily_limit: 5 });
  await ingestApi.revokeToken("itk/1");
  await ingestApi.events(undefined, 50);
  await ingestApi.timelines();
  // 첫 화면 호출이 세션을 한 번 만들고(POST /api/session) 그다음부터 세션 쿠키로 부른다
  assert.equal(new URL(calls[0].url).pathname, "/api/session");
  assert.deepEqual(calls.slice(1).map((c) => new URL(c.url).pathname + new URL(c.url).search), [
    "/api/ingest/tokens", "/api/ingest/tokens", "/api/ingest/tokens/itk%2F1", "/api/ingest/events?limit=50", "/api/ingest/timelines",
  ]);
  assert.equal(calls[2].init.method, "POST");
  assert.deepEqual(JSON.parse(String(calls[2].init.body)), { label: "내 아이폰", daily_limit: 5 });
  assert.equal(calls[3].init.method, "DELETE");
  assert.ok(calls.every((c) => c.init.credentials === "include"));
});

test("연결 확인은 Bearer 토큰만으로 보내고 external_id가 토큰마다 고정이다", async (t) => {
  const calls: { url: string; init: RequestInit }[] = [];
  t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    return Response.json({ event_id: "ig-1", duplicate: false, accepted: true, category: "loan", intent: "loan_request", ignored: false,
      reason: "loan_request", sender_name: "테스트", occurred_at: "", received_at: "", extracted: { amount: 500_000, due_on: null, vendor: null },
      masked_text: "50만 원 빌려줄 수 있어?", stored: true, timeline_id: "tl-1", timeline_entry_id: "te-1", timeline: null,
      auto_executed: false, approval_required: true, note: "", daily: { used: 1, limit: 100 } });
  });
  const now = new Date("2026-12-23T00:00:00Z");
  const res = await sendTestEvent("tdi_secret", "itk-1", "https://api.example/", now);
  assert.equal(res.event_id, "ig-1");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://api.example/api/ingest/event");
  assert.equal(calls[0].init.credentials, "omit");
  assert.equal((calls[0].init.headers as Record<string, string>).Authorization, "Bearer tdi_secret");
  const body = JSON.parse(String(calls[0].init.body));
  assert.deepEqual(body, sampleEvent("itk-1", now));
  assert.equal(sampleEvent("itk-1", now).external_id, "connect-test-itk-1");
  assert.notEqual(sampleEvent("itk-2", now).external_id, sampleEvent("itk-1", now).external_id);

  t.mock.method(globalThis, "fetch", async () => Response.json({ error: "token_revoked", detail: "폐기한 수신 토큰이에요" }, { status: 401 }));
  await assert.rejects(() => sendTestEvent("tdi_old", "itk-1"), (e: unknown) => e instanceof ApiError && e.status === 401);
});
