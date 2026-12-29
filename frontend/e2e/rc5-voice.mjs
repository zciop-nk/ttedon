// Real browser UI with denied media permission. No microphone capture or paid calls.
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";
const { chromium } = createRequire(import.meta.url)("playwright");
const out = process.env.OUT || "/tmp/rc5-voice";
mkdirSync(out, { recursive: true });
const browser = await chromium.launch(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {});
const checks = [];
try {
  for (const width of [320, 375, 390, 768, 1280]) {
    const page = await browser.newPage({ viewport: { width, height: 844 }, reducedMotion: "reduce" });
    page.setDefaultTimeout(8000);
    const button = name => page.getByRole("button", { name, exact: true });
    const check = (name, ok) => checks.push({ width, name, ok });
    try {
      // 녹음 권한 거절 시나리오에서는 브라우저 내장 인식으로 우회하지 않는다.
      await page.route("**/api/voice/capabilities", async route => {
        const response = await route.fetch();
        await route.fulfill({ response, json: { ...await response.json(), server_stt: true } });
      });
      await page.addInitScript(() => {
        Object.defineProperty(navigator.mediaDevices, "getUserMedia", {
          value: async () => { throw new DOMException("Denied", "NotAllowedError"); },
        });
      });
      await page.goto("http://127.0.0.1:13106/agent", { waitUntil: "networkidle" });
      const field = page.getByLabel("메시지", { exact: true });
      const mic = button("음성으로 말하기");
      check("빈 메시지 전송 차단", await button("보내기").isDisabled());
      check("브리핑", await button("오늘 브리핑 듣기").isVisible());
      await field.fill("상환 약속");
      await mic.click();
      await page.getByText(/마이크 권한이 꺼져/).first().waitFor();
      check("권한 거절 후 재시도", await mic.isEnabled());
      check("거절 후 텍스트 보존", await field.inputValue() === "상환 약속");
      check("텍스트 전송 가능", await button("보내기").isEnabled());
      await page.screenshot({ path: out + "/" + width + "_denied.png" });
      await button("말로 대화하기").click();
      const panel = page.getByRole("region", { name: "떼돈과 연속 대화" });
      await panel.waitFor();
      check("이중 녹음 방지", await mic.isDisabled());
      check("시작 전 승인 안내", (await panel.innerText()).includes("승인"));
      check("가로 넘침 없음", await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await panel.getByRole("button", { name: "닫기", exact: true }).click();
      await panel.waitFor({ state: "hidden" });
      check("닫고 입력 복귀", await mic.isEnabled() && await field.inputValue() === "상환 약속");
    } catch (e) {
      check(e.message.slice(0, 160), false);
    } finally {
      await page.close();
    }
  }
} finally {
  await browser.close();
}
const failed = checks.filter(x => !x.ok);
console.log(JSON.stringify({ voiceUI: checks.length, passed: checks.length - failed.length, failed }));
process.exitCode = failed.length || checks.length !== 45 ? 1 : 0;
