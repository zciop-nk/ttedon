// 화면 전수 순회: 28개 경로와 대표 상태를 다섯 폭(320·375·390·768·1280)에서 열어 캡처하고 기본 품질을 검사한다.
// 실제 백엔드(대역 모드)와 production build에 붙는다. 외부 발송·결제·유료 호출 없음.
// 사용: OUT=/tmp/shots/after WIDTHS=320,390 ONLY=home,case node e2e/ux-tour.mjs
// 이름이 mock- 으로 시작하는 상태만 응답을 가짜로 바꾼다(빈 화면·서버 오류). 나머지는 실제 API 값이다.
import { createRequire } from "node:module";
import { mkdirSync, writeFileSync } from "node:fs";
const { chromium } = createRequire(import.meta.url)("playwright");
const UI = process.env.UI_URL || "http://127.0.0.1:13106", API = process.env.API_URL || "http://127.0.0.1:18106";
const OUT = process.env.OUT || "/tmp/ux-tour", WIDTHS = (process.env.WIDTHS || "320,375,390,768,1280").split(",").map(Number);
const ONLY = process.env.ONLY ? new Set(process.env.ONLY.split(",")) : null;
const SCALE = Number(process.env.SCALE || 1);
for (const url of [UI, API]) if (!/^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(url)) throw new Error("로컬 주소만 허용");
mkdirSync(OUT, { recursive: true });
const CLOSURE = "안녕하세요 A필라테스 연남점입니다. 사정으로 12월 15일부로 운영을 종료합니다.";
const day = (n) => new Date(Date.now() + 9 * 3600e3 + n * 864e5).toISOString().slice(0, 10);

async function client(browser, width) {
  const ctx = await browser.newContext({ viewport: { width, height: width < 700 ? 844 : 900 }, deviceScaleFactor: SCALE, reducedMotion: "reduce", isMobile: width < 700, hasTouch: width < 700 });
  ctx.setDefaultTimeout(15000);
  const page = await ctx.newPage();
  const issues = [];
  page.on("pageerror", (e) => issues.push(`pageerror ${e.message}`.slice(0, 300)));
  page.on("console", (m) => { if (m.type() === "error" && !/favicon|Failed to load resource/.test(m.text())) issues.push(`console ${m.text()}`.slice(0, 300)); });
  await ctx.request.post(`${API}/api/session`);
  const call = async (method, path, data) => {
    const r = await ctx.request.fetch(API + path, { method, data });
    const j = await r.json().catch(() => null);
    if (r.status() >= 400) issues.push(`seed ${method} ${path} ${r.status()} ${JSON.stringify(j)}`.slice(0, 300));
    return j;
  };
  return { ctx, page, call, issues };
}
async function seedNotice(call, body, source_trust, pass_id = "pass-a", extra = {}) {
  const n = await call("POST", "/api/notices", { pass_id, body, source_trust, channel: "manual", ...extra });
  for (let i = 0; i < 80; i++) { const c = await call("GET", `/api/cases/${n.case_id}`); if (c?.decision) return c; await new Promise((r) => setTimeout(r, 100)); }
  throw new Error("case not ready");
}

/** 브라우저 안에서: 가로 넘침, 이름 없는 컨트롤, 작은 터치 영역, 깨진 글자. */
const audit = (w) => {
  const vis = (el) => { const r = el.getBoundingClientRect(), s = getComputedStyle(el); return r.width > 1 && r.height > 1 && s.visibility !== "hidden" && s.display !== "none"; };
  const bad = []; // 모바일 에뮬레이션은 넘치면 innerWidth가 같이 늘어나서, 설정한 폭과 비교한다
  const clipped = (el) => { for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) if (/auto|scroll|hidden|clip/.test(getComputedStyle(p).overflowX)) return true; return false; };
  for (const el of document.querySelectorAll("body *")) {
    if (!vis(el) || clipped(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.right > w + 1 || r.left < -1) { bad.push(`${el.tagName}.${String(el.className).slice(0, 40)} ${Math.round(r.left)}~${Math.round(r.right)}`); if (bad.length > 4) break; }
  }
  const unnamed = [], small = [];
  for (const el of document.querySelectorAll("button, a[href], input:not([type=hidden]), select, textarea, summary")) {
    if (!vis(el) || el.closest("[inert]") || el.closest("details:not([open]) > :not(summary)")) continue;
    const by = el.getAttribute("aria-labelledby"), name = (el.getAttribute("aria-label") || (by && by.split(" ").map((i) => document.getElementById(i)?.textContent).join("")) || [...(el.labels ?? [])].map((l) => l.textContent).join("") || el.textContent || el.getAttribute("title") || "").trim();
    if (!name) unnamed.push(`${el.tagName}.${String(el.className).slice(0, 40)}`);
    const r = el.getBoundingClientRect();
    // 문장 안 링크와, label로 넓어진 체크박스는 터치 크기 기준에서 뺀다(WCAG 2.5.8 예외와 같은 이유).
    const inline = el.tagName === "A" && getComputedStyle(el).display === "inline";
    const labelled = el.tagName === "INPUT" && /checkbox|radio|file/.test(el.type);
    // .switch는 ::before로 누르는 영역을 44px까지 넓혀 두었다.
    if (!inline && !labelled && !el.classList.contains("switch") && (r.height < 43.5 || r.width < 43.5)) small.push(`${(name || el.tagName).slice(0, 24)} ${Math.round(r.width)}x${Math.round(r.height)}`);
  }
  return { overflow: document.documentElement.scrollWidth > w + 1 || bad.length > 0, bad, unnamed, small: [...new Set(small)], broken: document.body.innerText.includes("\ufffd"),
    primaries: [...document.querySelectorAll(".btn.pri, .sj-btn--primary, .sj-btn:not([class*='sj-btn--'])")].filter(vis).length };
};

const rows = [];
const browser = await chromium.launch({ args: ["--lang=ko-KR"], env: { ...process.env, LANGUAGE: "ko", LANG: "ko_KR.UTF-8" }, ...(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {}) });
try {
  await Promise.all(WIDTHS.map(async (width) => {
    const main = await client(browser, width);
    const shot = async (c, name, path, opts = {}) => {
      if (ONLY && !ONLY.has(name)) return;
      const before = c.issues.length;
      try {
        await c.page.goto(UI + path, { waitUntil: "networkidle" });
        if (opts.act) await opts.act(c.page);
        await c.page.waitForTimeout(250);
        const a = await c.page.evaluate(audit, width);
        await c.page.screenshot({ path: `${OUT}/${width}_${name}.png`, fullPage: opts.full ?? true });
        if (process.env.TEXT) writeFileSync(`${OUT}/${width}_${name}.txt`, await c.page.evaluate(() => document.body.innerText));
        rows.push({ width, name, path, ...a, issues: c.issues.slice(before) });
      } catch (e) { rows.push({ width, name, path, failed: e.message.slice(0, 300), issues: c.issues.slice(before) }); }
    };
    // 1. 첫 방문·평소
    const empty = await client(browser, width);
    await empty.page.route(/\/api\/(passes|loans)$/, (r) => r.fulfill({ status: 200, contentType: "application/json", headers: { "Access-Control-Allow-Origin": UI, "Access-Control-Allow-Credentials": "true" }, body: "[]" }));
    await shot(empty, "mock-home-first", "/"); await shot(empty, "mock-passes-empty", "/passes");
    const down = await client(browser, width);
    await down.page.route(/\/api\/(passes|loans|cases|records|notifications)$/, (r) => r.fulfill({ status: 500, contentType: "application/json", headers: { "Access-Control-Allow-Origin": UI, "Access-Control-Allow-Credentials": "true" }, body: "{}" }));
    for (const [n, p] of [["mock-home-error", "/"], ["mock-passes-error", "/passes"], ["mock-notifications-error", "/notifications"]]) await shot(down, n, p);
    // 첫 만남: 대화로 이름을 묻고, 되물어 확인한 뒤 저장
    const fresh = await client(browser, width), box = (p) => p.getByLabel("떼돈에게 답하기");
    await shot(fresh, "first-meet", "/");
    const named = async (p) => { await box(p).fill("민지라고 불러 줘"); await p.getByRole("button", { name: "보내기" }).click(); await p.getByRole("button", { name: "네, 맞아요" }).waitFor(); };
    await shot(fresh, "first-confirm", "/", { act: named });
    await shot(fresh, "first-goal", "/", { act: async (p) => { await named(p); await p.getByRole("button", { name: "네, 맞아요" }).click(); await p.getByRole("button", { name: "이용권이 있어요" }).waitFor(); } });
    await fresh.ctx.close();
    const { call } = main;
    await call("PATCH", "/api/profile", { display_name: "민지", expected_version: 0 });
    await shot(main, "home-calm", "/"); await shot(main, "goals-empty", "/goals"); await shot(main, "guide", "/guide"); await shot(main, "notifications-empty", "/notifications"); await shot(main, "records-empty", "/records"); await shot(main, "refunds-empty", "/refunds");
    // 2. 등록
    await shot(main, "register", "/register"); await shot(main, "register-pass", "/register/pass"); await shot(main, "register-upload", "/register/upload");
    const { fileURLToPath } = await import("node:url");
    const doc = fileURLToPath(new URL("./fixtures/contract.pdf", import.meta.url));
    const read = async (p) => {
      await p.setInputFiles("#doc", doc);
      await p.getByRole("button", { name: "이 파일 읽기" }).click();
      const source = p.getByRole("tab", { name: "원문 보기" });
      try {
        await source.waitFor();
        if (await source.getAttribute("aria-selected") !== "true") await source.click();
        await p.locator(".dr-paper img").waitFor();
      } catch (e) {
        const status = await p.locator('[role="alert"],[role="status"]').allTextContents();
        throw new Error("PDF preview " + JSON.stringify(status).slice(0, 180) + " " + e.message);
      }
    };
    await shot(main, "read-overview", "/register/upload", { full: false, act: async (p) => { await read(p); await p.locator(".dr-stage").dispatchEvent("pointerdown"); } });
    await shot(main, "read-zoom", "/register/upload", { full: false, act: async (p) => { await read(p); await p.locator(".dr-stage").dispatchEvent("pointerdown"); await p.getByRole("button", { name: "하나씩 보기" }).click(); await p.waitForTimeout(500); } });
    await shot(main, "read-fields", "/register/upload", { act: async (p) => { await read(p); await p.getByRole("tab", { name: /읽은 값/ }).click(); } }); await shot(main, "register-talk", "/register/talk"); await shot(main, "register-talk-text", "/register/talk", { act: async (p) => { await p.getByLabel("들은 말").fill("친구 B한테 100만 원 1월 25일까지 빌려줬어"); } });
    await shot(main, "loan-from-talk", "/register/talk", { act: async (p) => { await p.getByLabel("들은 말").fill("친구 B한테 100만 원 1월 25일까지 빌려줬어"); await p.getByRole("button", { name: "칸에 옮겨서 확인하기" }).click(); await p.waitForURL("**/loans/new"); await p.getByText("칸을 채워 뒀어요").waitFor(); } });
    await shot(main, "register-before", "/register/pass?before=1");
    await shot(main, "loans-new", "/loans/new"); await shot(main, "pass", "/passes/pass-a"); await shot(main, "pass-edit", "/passes/pass-a/edit");
    // 3. 사건 ACTION · HOLD · SILENT
    const hold = await seedNotice(call, "A필라테스 곧 문 닫는다는 얘기가 있어요.", "community");
    const act = await seedNotice(call, CLOSURE, "official");
    const silent = await seedNotice(call, CLOSURE, "official");
    await shot(main, "home-action", "/"); await shot(main, "case-action", `/cases/${act.case_id}`); await shot(main, "case-hold", `/cases/${hold.case_id}`); await shot(main, "case-silent", `/cases/${silent.case_id}`);
    await shot(main, "case-drafts", `/cases/${act.case_id}?view=drafts`);
    await shot(main, "approve-sheet", `/cases/${act.case_id}?view=drafts`, { full: false, act: async (p) => { await p.getByRole("button", { name: "내용 확인했어요" }).first().click(); await p.getByRole("dialog").waitFor(); } });
    await shot(main, "refund-none", `/cases/${act.case_id}/refund`);
    const goal = await call("POST", "/api/goals", { case_id: act.case_id });
    await shot(main, "goal-approval", `/goals/${goal.goal_id}`);
    for (const d of await call("GET", `/api/cases/${act.case_id}/drafts`)) await call("POST", `/api/drafts/${d.draft_id}/approve`);
    await shot(main, "case-approved", `/cases/${act.case_id}?view=drafts`);
    await call("PUT", `/api/cases/${act.case_id}/refund-plan`, { expected_refund_on: day(-1) });
    await shot(main, "refund-scheduled", `/cases/${act.case_id}/refund`);
    await call("POST", "/api/passes/refund-checks", {});
    await shot(main, "home-overdue", "/"); await shot(main, "refund-asking", `/cases/${act.case_id}/refund`);
    await call("POST", `/api/cases/${act.case_id}/refund-check`, { response: "partial", received_amount: 300000, client_request_id: "tour-partial-1" });
    await shot(main, "refund-partial", `/cases/${act.case_id}/refund`); await shot(main, "goal-waiting", `/goals/${goal.goal_id}`); await shot(main, "goals", "/goals");
    await shot(main, "refund-sheet", `/cases/${act.case_id}/refund`, { full: false, act: async (p) => { await p.getByRole("button", { name: "입금 기록하기" }).click(); await p.getByRole("dialog").waitFor(); } });
    // 4. 차용
    const loan = await call("POST", "/api/loans", { counterparty_ref: "친구 B", principal: 1000000, due_on: "2027-01-25", interest_kind: "none_explicit", interest_basis: "메신저 무이자 약속", funded: true });
    const id = loan.loan.loan_id;
    await shot(main, "loan-new-active", `/loans/${id}`);
    await call("POST", `/api/loans/${id}/repayments`, { amount: 300000, on: day(-12), evidence_ref: "계좌 입금 알림" });
    await shot(main, "loan-partial", `/loans/${id}`); await shot(main, "passes", "/passes");
    await shot(main, "money-agenda", "/passes", { act: async (p) => {
      const summary = p.getByText("내 돈 확인할 일과 예상 미사용 금액", { exact: true });
      const response = p.waitForResponse(r => r.url().endsWith("/api/personal/money-dashboard") && r.request().method() === "GET");
      await summary.click();
      const result = await response;
      if (!result.ok()) throw new Error("money dashboard " + result.status());
      const data = await result.json();
      await p.getByText(data.as_of + " 기준 · 확인할 일 " + data.agenda.items.length + "건", { exact: true }).waitFor();
      const links = p.locator("details").filter({ has: summary }).locator("ol a");
      if (await links.count() !== data.agenda.items.length) throw new Error("missing agenda links");
    } });
    await call("POST", "/api/loans", { counterparty_ref: "동생", principal: 50000, due_on: "2026-12-25", interest_kind: "unknown", funded: true });
    await shot(main, "calendar-busy", "/refunds"); await shot(main, "calendar-day", "/refunds", { full: false, act: async (p) => { await p.getByRole("button", { name: /25일.*일정/ }).first().click(); await p.getByRole("dialog").waitFor(); await p.waitForTimeout(300); } });
    await shot(main, "select-open", "/notices/new", { full: false, act: async (p) => { await p.locator(".sj-dd > button").first().click(); } });
    await shot(main, "date-open", "/loans/new", { full: false, act: async (p) => { await p.locator("#due").click(); await p.waitForTimeout(600); } });
    await shot(main, "time-open", "/settings#notify", { full: false, act: async (p) => { await p.getByRole("button", { name: /^시작/ }).click(); } });
    const late = await call("POST", "/api/loans", { counterparty_ref: "동료 C", principal: 200000, due_on: day(-4), interest_kind: "none_explicit", interest_basis: "메신저", funded: true });
    await shot(main, "loan-overdue", `/loans/${late.loan.loan_id}`);
    const paid = await call("POST", `/api/loans/${id}/repayments`, { amount: 700000, on: day(0), evidence_ref: "계좌 입금 알림 2" });
    await shot(main, "loan-wait-confirm", `/loans/${id}`);
    for (const actor_role of ["owner", "counterparty"]) await call("POST", `/api/loans/${id}/confirmations`, { actor_role, choice: "confirm", target_version: paid.repayment_snapshot.version, target_hash: paid.repayment_snapshot.hash });
    await shot(main, "loan-done", `/loans/${id}`);
    // 5. 완료·기록·알림·보조
    await shot(main, "refunds", "/refunds"); await shot(main, "notifications", "/notifications"); await shot(main, "notices", "/notices"); await shot(main, "notices-new", "/notices/new");
    await shot(main, "records", "/records"); await shot(main, "outbox", "/records?f=outbox");
    // 12/22 새 통합본에서 온 기능: 접힌 칸을 열고 한 번씩 눌러 본 상태
    const open = (...names) => async (p) => { for (const n of names) await p.locator("details.fold > summary", { hasText: n }).first().click(); };
    await shot(main, "outbox-open", "/records?f=outbox", { act: async (p) => { await p.getByRole("button", { name: "글 보고 직접 내기" }).first().click(); await p.getByText("이렇게 직접 내요").waitFor(); } });
    await shot(main, "records-month", "/records", { act: open("이번 달 돈 정리") });
    await shot(main, "pass-review", "/passes/pass-a", { act: async (p) => { await open("놓치면 안 되는 날짜", "내게 불리한 조건이 있나요?", "다른 사람에게 넘길 수 있나요?", "이런 건 확인해 보셨나요?")(p);
      await p.getByLabel("바뀐 만료일").click(); await p.getByPlaceholder("직접 입력 · 예: 2027.01.25").fill("2027.03.31"); await p.keyboard.press("Enter"); await p.getByRole("button", { name: "미리 보기" }).click(); await p.getByText("아직 저장하지 않았어요").waitFor(); } });
    await shot(main, "goal-reply", `/goals/${goal.goal_id}`, { act: async (p) => { await open("답장이 왔나요?")(p); await p.getByLabel("받은 답장 붙여 넣기").fill("30만 원만 1월 5일까지 입금해 드리겠습니다.");
      await p.getByRole("button", { name: "내 요청과 비교하기" }).click(); await p.getByText("상대가 말한 금액").waitFor(); } });
    await call("POST", `/api/cases/${act.case_id}/refund-check`, { response: "received", client_request_id: "tour-received-1" });
    await shot(main, "refund-done", `/cases/${act.case_id}/refund`);
    await shot(main, "agent", "/agent");
    await shot(main, "agent-reply", "/agent", { act: async (p) => { await p.getByLabel("메시지", { exact: true }).fill("친구 B 언제 갚기로 했지?"); await p.getByRole("button", { name: "보내기" }).click(); await p.waitForTimeout(1200); } });
    await shot(main, "home-chat", "/", { full: false, act: async (p) => { await p.getByLabel("메시지", { exact: true }).fill("센터가 문 닫으면 얼마 돌려받아?"); await p.getByRole("button", { name: "보내기" }).click(); await p.waitForTimeout(1200); } });
    await shot(main, "agent-pass", "/agent?pass=pass-a"); await shot(main, "results", "/results"); await shot(main, "me", "/me");
    await shot(main, "menu", "/passes", { full: false, act: async (p) => { await p.getByRole("button", { name: "전체 메뉴" }).click(); await p.getByRole("dialog", { name: "전체 메뉴" }).waitFor(); await p.waitForTimeout(300); } });
    await shot(main, "leave-sheet", "/me", { full: false, act: async (p) => { await p.getByRole("button", { name: /^나가기/ }).click(); await p.getByRole("dialog").waitFor(); } });
    await shot(main, "reset-cancel", "/me", { full: false, act: async (p) => {
      await p.getByRole("button", { name: "내 데이터 모두 지우기" }).click();
      await p.getByRole("dialog").waitFor();
      await p.keyboard.press("Escape");
      await p.getByRole("dialog").waitFor({ state: "hidden", timeout: 3000 });
    } });
    await shot(main, "settings", "/settings"); await shot(main, "memory", "/memory"); await shot(main, "login", "/login"); await shot(main, "lab", "/lab"); await shot(main, "design", "/design");
    rows.push({ width, name: "_seed", path: "", issues: main.issues.filter((i) => i.startsWith("seed")) });
    for (const c of [main, empty, down]) await c.ctx.close();
  }));
} finally { await browser.close(); }
writeFileSync(`${OUT}/tour.json`, JSON.stringify({ at: new Date().toISOString(), rows }, null, 1));
const sum = { captured: rows.filter((r) => r.name !== "_seed" && !r.failed).length, failed: rows.filter((r) => r.failed), overflow: rows.filter((r) => r.overflow).map((r) => `${r.width} ${r.name} ${r.bad.join(" | ")}`),
  unnamed: rows.filter((r) => r.unnamed?.length).map((r) => `${r.width} ${r.name} ${r.unnamed}`), broken: rows.filter((r) => r.broken).length, issues: rows.filter((r) => r.issues.length).map((r) => `${r.width} ${r.name} ${r.issues.join(" | ")}`),
  small: [...new Set(rows.flatMap((r) => (r.small ?? []).map((s) => `${r.name}: ${s}`)))] };
console.log(JSON.stringify({ ...sum, small: process.env.SMALL ? sum.small : sum.small.length }, null, 1));
process.exitCode = sum.failed.length || sum.overflow.length || sum.unnamed.length || sum.broken || sum.issues.length ? 1 : 0;
