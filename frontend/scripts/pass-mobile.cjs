(async () => {
  const { chromium } = await import(process.env.NODE_PATH + "/playwright-core/index.mjs");
  const { default: assert } = await import("node:assert/strict");
  const browser = await chromium.launch({channel:"chrome",headless:true});
  try {
    for (const width of [320,390]) {
      const page = await browser.newPage({viewport:{width,height:780},isMobile:true,hasTouch:true});
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      await page.goto("http://127.0.0.1:3123/check/pass",{waitUntil:"networkidle"});
      await page.getByText("예시 값으로 바꿔 보기").click();
      await page.getByText(/320,000원/).waitFor({timeout:6000});
      await page.evaluate(() => document.fonts.ready);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),true);
      await page.screenshot({path:"pass-mobile-"+width+".png",fullPage:true});
      await page.getByText("사용 통계 참여 (선택)").click();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),true);
      await page.getByText("초기화",{exact:true}).click();
      await page.getByText("무료로 계산하기").click();
      await page.getByText(/실제 결제액을 1원/).waitFor({timeout:5000});
      assert.deepEqual(errors,[]);
      console.log("PASS mobile calculator", width);
      await page.close();
    }
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
