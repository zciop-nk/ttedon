// 공통 입력 부품 실제 브라우저 검사: 날짜 칸·달력, 금액 칸, 선택 목록.
// 실제 백엔드(대역 모드)와 production build에 붙습니다. 외부 발송·결제 없음.
// 사용: CHROMIUM=/usr/bin/google-chrome OUT=/tmp/fields node e2e/ux-fields.mjs
import { createRequire } from "node:module";
import { mkdirSync, writeFileSync } from "node:fs";
const { chromium } = createRequire(import.meta.url)("playwright");
const UI = process.env.UI_URL || "http://127.0.0.1:13106", API = process.env.API_URL || "http://127.0.0.1:18106";
const OUT = process.env.OUT || "/tmp/ux-fields";
for (const url of [UI, API]) if (!/^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(url)) throw new Error("로컬 주소만 허용");
mkdirSync(OUT, { recursive: true });
const results = [];
const check = (width, name, ok, detail = "") => { results.push({ width, name, ok: !!ok, detail }); };
const today = new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10);

const browser = await chromium.launch({ ...(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {}) });
try {
  for (const width of [320, 390, 1280]) {
    const ctx = await browser.newContext({ viewport: { width, height: width < 700 ? 760 : 900 }, isMobile: width < 700, hasTouch: width < 700, reducedMotion: "reduce" });
    ctx.setDefaultTimeout(8000);
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await ctx.request.post(`${API}/api/session`);
    await page.goto(`${UI}/loans/new`, { waitUntil: "networkidle" });

    // 1) 날짜 칸: 아이콘이 아니라 칸의 글자 부분을 눌러도 열림
    const due = page.locator("#due");
    await due.click({ position: { x: 24, y: 20 } });
    const dp = page.locator(".dp");
    check(width, "date: 칸 글자 부분 클릭으로 달력 열림", await dp.isVisible());
    const dpBox = await dp.boundingBox();
    check(width, "date: 달력이 화면 폭 안", dpBox && dpBox.x >= 0 && dpBox.x + dpBox.width <= width + 1, JSON.stringify(dpBox));
    check(width, "date: 오늘 표시", (await page.locator(".dp-day.today").count()) === 1);
    check(width, "date: 눌러서 열면 날짜에 네모가 없음", await page.evaluate(() => { const c = getComputedStyle(document.activeElement); return c.outlineStyle === "none" || c.outlineWidth === "0px"; }));
    check(width, "date: 오늘에 크레용 동그라미", (await page.locator(".dp-day.today .crayon").count()) === 1);
    // 키보드: 오른쪽 2번 → Enter
    await page.keyboard.press("ArrowRight"); await page.keyboard.press("ArrowRight"); await page.keyboard.press("Enter");
    const v1 = (await due.textContent()) ?? "";
    check(width, "date: 키보드(→→ Enter)로 선택하고 닫힘", !(await dp.isVisible()) && /년 .*월 .*일/.test(v1), v1);
    check(width, "date: 닫힌 뒤 초점이 칸으로", await page.evaluate(() => document.activeElement?.id === "due"));
    // 다음 달 이동 후 1일 클릭
    await due.click();
    await page.getByRole("button", { name: "다음 달" }).click();
    const title = await page.locator(".dp-title").textContent();
    await page.locator(".dp-day").filter({ hasText: /^1$/ }).first().click();
    check(width, "date: 다음 달 이동·날짜 클릭", /1일/.test((await due.textContent()) ?? ""), `${title} → ${await due.textContent()}`);
    // 직접 입력
    await due.click();
    await page.getByPlaceholder("직접 입력 · 예: 2027.01.25").fill("2027.2.30");
    await page.getByRole("button", { name: "적용" }).click();
    check(width, "date: 없는 날짜 직접 입력은 오류 문구", await page.locator(".dp-err").isVisible());
    await page.getByPlaceholder("직접 입력 · 예: 2027.01.25").fill("20270125");
    await page.keyboard.press("Enter");
    check(width, "date: 직접 입력 20270125 반영", ((await due.textContent()) ?? "").includes("2027년 1월 25일 (월)"), await due.textContent());
    // Esc·바깥 클릭으로 닫힘
    await due.click(); await page.keyboard.press("Escape");
    check(width, "date: Esc로 닫힘", !(await dp.isVisible()));
    await due.click(); await page.mouse.click(5, 5);
    check(width, "date: 바깥 클릭으로 닫힘", !(await dp.isVisible()));
    // 월 바꾸기 화면
    await due.click(); await page.locator(".dp-title").click();
    await page.locator(".dp-mgrid button").filter({ hasText: "6월" }).click();
    check(width, "date: 월 목록에서 6월로 이동", ((await page.locator(".dp-title").textContent()) ?? "").includes("6월"));
    await page.keyboard.press("Escape");

    // 2) 금액 칸: 천 단위 쉼표, 커서 위치 유지
    const amt = page.locator("#amt");
    await amt.click(); await amt.pressSequentially("1000000");
    check(width, "amount: 쉼표 1,000,000", (await amt.inputValue()) === "1,000,000", await amt.inputValue());
    await amt.evaluate((el) => el.setSelectionRange(1, 1)); // "1|,000,000"
    await page.keyboard.type("5");
    const caret = await amt.evaluate((el) => [el.value, el.selectionStart]);
    check(width, "amount: 가운데 입력 뒤 커서가 친 숫자 바로 뒤", caret[0] === "15,000,000" && caret[1] === 2, JSON.stringify(caret));
    await amt.fill("");
    await amt.pressSequentially("abc0007");
    check(width, "amount: 글자·앞자리 0 제거", (await amt.inputValue()) === "7", await amt.inputValue());
    check(width, "amount: 숫자 키패드(inputmode)", (await amt.getAttribute("inputmode")) === "numeric");

    // 3) 저장까지 실제 API: 약속 저장 → 상세 이동
    await amt.fill(""); await amt.pressSequentially("500000");
    await page.locator("#who").fill("시험 C");
    await page.locator("#basis").fill("카톡 12월 14일");
    await page.getByRole("button", { name: "약속 저장하기" }).click();
    await page.waitForURL(/\/loans\/[^/]+$/);
    check(width, "API: 날짜·금액 저장 후 상세로 이동", /\/loans\//.test(page.url()));
    await page.screenshot({ path: `${OUT}/${width}_loan-saved.png` });

    // 4) 확인창(시트) 안의 날짜·금액: 상환 기록
    await page.getByRole("button", { name: /받은 돈 기록하기/ }).first().click();
    const sheet = page.locator(".sj-sheet");
    await sheet.locator("#rcvon").click();
    const sdp = sheet.locator(".dp");
    check(width, "sheet: 시트 안에서 달력 열림", await sdp.isVisible());
    const r = await sdp.boundingBox();
    check(width, "sheet: 시트 안 달력이 화면 폭 안", r && r.x >= 0 && r.x + r.width <= width + 1);
    await page.screenshot({ path: `${OUT}/${width}_sheet-calendar.png` });
    // 오늘 이후는 고를 수 없음(max=today)
    const tomorrowDisabled = await sdp.locator(".dp-day:disabled").count();
    check(width, "sheet: 미래 날짜 비활성(받은 날은 오늘까지)", tomorrowDisabled > 0 || today.endsWith("31"), `${tomorrowDisabled}`);
    await sdp.getByRole("button", { name: "오늘", exact: true }).click();
    await sheet.locator("#rcv").pressSequentially("600000");
    check(width, "sheet: 남은 금액보다 많으면 오류", await sheet.locator("#rcv-h.err").isVisible());
    await page.keyboard.press("Escape");
    await ctx.close();

    // 5) 선택 목록: 받은 소식 넣기 화면
    const ctx2 = await browser.newContext({ viewport: { width, height: width < 700 ? 760 : 900 }, isMobile: width < 700, hasTouch: width < 700 });
    const p2 = await ctx2.newPage();
    await ctx2.request.post(`${API}/api/session`);
    await p2.goto(`${UI}/notices/new`, { waitUntil: "networkidle" });
    const ddBtn = p2.locator(".sj-dd > button").nth(1);
    await ddBtn.click({ position: { x: 20, y: 20 } });
    const list = p2.locator(".sj-dd[data-open] .dd-menu");
    check(width, "select: 칸 왼쪽 글자 눌러도 열림", await list.isVisible());
    const lb = await list.boundingBox();
    check(width, "select: 목록이 화면 폭 안", lb && lb.x >= 0 && lb.x + lb.width <= width + 1);
    const boxed = () => p2.evaluate(() => { const c = getComputedStyle(document.activeElement); return c.outlineStyle !== "none" && c.outlineWidth !== "0px"; });
    check(width, "select: 눌러서 열면 고른 항목에 네모가 없음", !(await boxed()));
    check(width, "select: 단추가 적는 칸과 다르게 생김", await ddBtn.evaluate((b) => getComputedStyle(b).borderTopWidth === "0px" && getComputedStyle(b).backgroundColor !== "rgb(255, 255, 255)"));
    await p2.keyboard.press("ArrowDown"); check(width, "select: 키보드로 움직이면 초점이 보임", await boxed()); await p2.keyboard.press("Enter");
    check(width, "select: 키보드로 고르고 닫힘", !(await list.isVisible()));
    await ddBtn.click(); await p2.keyboard.press("Escape");
    check(width, "select: Esc로 닫힘", !(await list.isVisible()));
    await p2.screenshot({ path: `${OUT}/${width}_notice-select.png` });
    await ctx2.close();
    check(width, "콘솔·페이지 오류 0", errors.length === 0, errors.join(" | "));
  }
} finally { await browser.close(); }
const failed = results.filter((r) => !r.ok);
writeFileSync(`${OUT}/fields.json`, JSON.stringify({ total: results.length, passed: results.length - failed.length, failed, results }, null, 1));
console.log(JSON.stringify({ total: results.length, passed: results.length - failed.length, failed }, null, 1));
process.exit(failed.length ? 1 : 0);
