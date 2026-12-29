// 키보드·포커스·뒤로가기·필터 유지·명도(axe)·움직임 줄이기 검사. 실제 백엔드(대역 모드)와 production build에 붙는다.
// 사용: AXE=/tmp/axe/node_modules/axe-core/axe.min.js node e2e/ux-access.mjs   (AXE가 없으면 axe 검사는 '안 함'으로 남긴다)
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
const UI = process.env.UI_URL || "http://127.0.0.1:13106", API = process.env.API_URL || "http://127.0.0.1:18106", AXE = process.env.AXE;
for (const url of [UI, API]) if (!/^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(url)) throw new Error("로컬 주소만 허용");
const results = [];
const check = (name, ok, detail = "") => { results.push({ name, ok: !!ok, detail: String(detail).slice(0, 400) }); };
const browser = await chromium.launch({ args: ["--lang=ko-KR"], ...(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {}) });
const open = async (width) => {
  const ctx = await browser.newContext({ viewport: { width, height: width < 700 ? 844 : 900 }, reducedMotion: "reduce" });
  ctx.setDefaultTimeout(8000);
  await ctx.request.post(`${API}/api/session`); await ctx.request.patch(`${API}/api/profile`, { data: { display_name: "민지", expected_version: 0 } });
  const call = async (method, path, data) => (await ctx.request.fetch(API + path, { method, data })).json().catch(() => null);
  const n = await call("POST", "/api/notices", { pass_id: "pass-a", body: "안녕하세요 A필라테스 연남점입니다. 사정으로 12월 15일부로 운영을 종료합니다.", source_trust: "official", channel: "manual" });
  for (let i = 0; i < 80; i++) { if ((await call("GET", `/api/cases/${n.case_id}`))?.decision) break; await new Promise((r) => setTimeout(r, 100)); }
  const loan = (await call("POST", "/api/loans", { counterparty_ref: "친구 B", principal: 1000000, due_on: "2027-01-25", interest_kind: "none_explicit", interest_basis: "메신저 무이자 약속", funded: true })).loan.loan_id;
  const goal = (await call("POST", "/api/goals", { case_id: n.case_id })).goal_id;
  return { ctx, page: await ctx.newPage(), call, caseId: n.case_id, loan, goal };
};
const step = async (name, fn) => { try { await fn(); } catch (e) { check(name, false, e.message); } };
const active = (page) => page.evaluate(() => { const e = document.activeElement; return { tag: e?.tagName, text: (e?.getAttribute("aria-label") || e?.textContent || "").trim().slice(0, 40), inDialog: !!e?.closest("[role=dialog],dialog") }; });
try {
  await Promise.all([390, 1280].map(async (w) => {
    const s = await open(w), { page } = s, go = (p) => page.goto(UI + p, { waitUntil: "networkidle" });
    await step(`${w} 홈에서 한 번 눌러 핵심 행동`, async () => {
      await go("/"); await page.locator(".btn.pri").first().click(); await page.waitForURL(/cases\//); check(`${w} 홈에서 한 번 눌러 핵심 행동`, true);
    });
    await step(`${w} 근거를 두 번 안에 열기`, async () => {
      await go("/"); await page.locator(".btn.pri").first().click(); await page.waitForURL(/cases\//);
      if (/view=drafts/.test(page.url())) { check(`${w} 근거를 두 번 안에 열기`, await page.getByText("함께 볼 자료").first().isVisible()); return; }
      await page.locator("summary", { hasText: "근거" }).first().click(); check(`${w} 근거를 두 번 안에 열기`, true);
    });
    await step(`${w} 키보드만으로 Tab 이동·포커스 표시`, async () => {
      await go("/"); const seen = []; let ring = true;
      for (let i = 0; i < 14; i++) { await page.keyboard.press("Tab"); seen.push((await active(page)).text);
        const visibleFocus = await page.evaluate(() => { const e = document.activeElement; if (!e || e === document.body) return true; const ring = getComputedStyle(e.matches(".composer input") ? e.closest(".box") ?? e : e); return (ring.outlineStyle !== "none" && parseFloat(ring.outlineWidth) >= 2) || ring.boxShadow !== "none"; });
        if (!visibleFocus) { ring = false; console.error("Missing focus ring", w, await active(page)); }
      }
      check(`${w} 키보드만으로 Tab 이동·포커스 표시`, ring && new Set(seen).size > 7, seen.join(" > "));
    });
    await step(`${w} 승인 창 키보드 열기·가두기·Esc·포커스 복귀`, async () => {
      await go(`/cases/${s.caseId}?view=drafts`); const b = page.getByRole("button", { name: "내용 확인했어요" }).first(); await b.focus(); await page.keyboard.press("Enter");
      const d = page.getByRole("dialog"); await d.waitFor(); await page.waitForTimeout(200); let inside = true;
      for (let i = 0; i < 8; i++) { await page.keyboard.press("Tab"); inside &&= (await active(page)).inDialog; }
      await page.keyboard.press("Escape"); await d.waitFor({ state: "hidden" }); await page.waitForTimeout(150); const back = await active(page);
      const outbox = await s.call("GET", "/api/outbox");
      check(`${w} 승인 창 키보드 열기·가두기·Esc·포커스 복귀`, inside && back.text.includes("내용 확인했어요") && outbox.length === 0, `안에 머묾 ${inside}, 돌아온 곳 ${back.text}, 편지함 ${outbox.length}`);
    });
    await step(`${w} 기록 필터를 고르고 갔다가 뒤로 오면 그대로`, async () => {
      await go("/records"); await page.getByRole("tab", { name: /확인할 일/ }).or(page.getByRole("button", { name: /^확인할 일/ })).first().click(); await page.waitForURL(/f=/); const url = page.url();
      await page.locator('main a[href^="/cases/"], main a[href^="/loans/"]').first().click(); await page.waitForURL(/cases|loans/); await page.goBack(); await page.waitForURL(/f=/);
      check(`${w} 기록 필터를 고르고 갔다가 뒤로 오면 그대로`, page.url() === url, page.url());
    });
    await step(`${w} 화면 안 뒤로 버튼`, async () => {
      await go("/passes"); await page.locator('a[href="/passes/pass-a"]').first().click(); await page.waitForURL(/pass-a$/); await page.getByRole("button", { name: /뒤로/ }).or(page.getByRole("link", { name: /뒤로/ })).first().click(); await page.waitForURL(/\/passes$/); check(`${w} 화면 안 뒤로 버튼`, true);
    });
    await step(`${w} 본문 수정 중 취소·입력 유지`, async () => {
      await go(`/cases/${s.caseId}?view=drafts`); await page.getByRole("button", { name: "본문 수정" }).first().click(); const t = page.getByLabel("요청서 본문 수정"); const v = (await t.inputValue()) + " 확인"; await t.fill(v); await page.waitForTimeout(300);
      check(`${w} 본문 수정 중 취소·입력 유지`, (await t.inputValue()) === v);
    });
    await step(`${w} 서버가 끊겨도 적은 내용 유지`, async () => {
      await go("/notices/new"); const t = page.locator("textarea").first(); await t.fill("센터에서 이번 달까지만 한다고 해요."); await page.route(/\/api\/notices$/, (r) => r.abort()); await page.getByLabel("어디서 받은 공지인가요?").click(); await page.getByRole("option", { name: /공식/ }).first().click(); await page.getByRole("button", { name: "내 이용권과 맞춰 보기" }).click(); await page.waitForTimeout(500);
      const alert = await page.getByRole("alert").filter({ hasText: /\S/ }).count(); check(`${w} 서버가 끊겨도 적은 내용 유지`, (await t.inputValue()).includes("이번 달까지만") && alert > 0, `안내 ${alert}`); await page.unroute(/\/api\/notices$/);
    });
    await step(`${w} 움직임 줄이기`, async () => {
      await go("/"); const n = await page.evaluate(() => [...document.querySelectorAll("body *")].filter((e) => { const c = getComputedStyle(e); return c.animationName !== "none" && parseFloat(c.animationDuration) > 0.05 && c.animationIterationCount === "infinite"; }).length); check(`${w} 움직임 줄이기`, n === 0, `계속 움직이는 것 ${n}`);
    });
    await step(`${w} 없는 주소`, async () => { await go("/no-such-page"); check(`${w} 없는 주소`, await page.getByText("화면을 찾을 수 없어요.").isVisible() && await page.getByRole("link", { name: "홈으로 가기" }).isVisible()); });
    await step(`${w} 인터넷 끊김 안내`, async () => { await go("/passes"); await s.ctx.setOffline(true); await page.getByText("인터넷 연결이 끊겼어요").waitFor(); await s.ctx.setOffline(false); await page.getByText("인터넷 연결이 끊겼어요").waitFor({ state: "hidden" }); check(`${w} 인터넷 끊김 안내`, true); });
    // 23개 경로를 주소로 바로 열기 + axe(WCAG 2 A·AA)
    const routes = ["/", "/passes", "/passes/pass-a", "/passes/pass-a/edit", "/loans/new", `/loans/${s.loan}`, "/register", "/register/pass", "/register/upload", "/refunds", "/agent", `/goals/${s.goal}`, "/records", "/notices", "/notices/new", `/cases/${s.caseId}`, `/cases/${s.caseId}/refund`, "/notifications", "/settings", "/goals", "/me", "/results", "/guide", "/register/talk", "/memory", "/login", "/lab", "/design", `/cases/${s.caseId}?view=drafts`];
    for (const path of routes) await step(`${w} 바로 열기 ${path.replace(/(case|loan|goal)[-\w]{6,}/, "[id]")}`, async () => {
      const name = `${w} 바로 열기 ${path.replace(/(case|loan|goal)[-\w]{6,}/, "[id]")}`; await go(path); await page.waitForTimeout(150);
      const st = await page.evaluate(() => ({ h: document.querySelectorAll("h1").length, bad: Array.from(document.querySelectorAll('h1,h2,h3,[role="alert"],.td-err')).map(el => el.innerText).find(text => /찾지 못했|\b404\b|문제가 생겼/.test(text)) || document.body.innerText.match(/\b404\b|문제가 생겼/)?.[0] }));
      let v = "axe 안 함";
      if (AXE) { await page.addScriptTag({ path: AXE }); v = await page.evaluate(async () => (await window.axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21aa"], resultTypes: ["violations"] })).violations.map((x) => `${x.id}(${x.impact}) ${x.nodes.slice(0, 2).map((n) => n.target + " " + (n.any[0]?.message ?? "").slice(0, 110)).join(" ; ")}`).join(" || ")); }
      check(name, st.h >= 1 && !st.bad && (!AXE || !v), `h1 ${st.h} ${st.bad || ""} ${v}`);
    });
    await s.ctx.close();
  }));
} finally { await browser.close(); }
const bad = results.filter((r) => !r.ok);
console.log(JSON.stringify({ total: results.length, passed: results.length - bad.length, failed: bad }, null, 1)); process.exitCode = bad.length ? 1 : 0;
