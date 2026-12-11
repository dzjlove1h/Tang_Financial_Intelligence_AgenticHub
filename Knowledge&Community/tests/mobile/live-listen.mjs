import assert from "node:assert/strict";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";

const { upstream, authorization, title } = JSON.parse(readFileSync(0, "utf8").replace(/^\uFEFF/, ""));
const require = createRequire(import.meta.url);
const { chromium, webkit, devices } = require(process.env.MOBILE_PLAYWRIGHT || "playwright");
const server = createMobileServer({ upstream, previewToken: authorization.replace(/^Bearer /, "") }).listen(0, "127.0.0.1");
await once(server, "listening");
try {
  for (const { engine, device } of [
    { engine: chromium, device: "Pixel 7" },
    { engine: chromium, device: "iPhone 13" },
    ...(process.env.MOBILE_TEST_WEBKIT ? [{ engine: webkit, device: "iPhone 13" }] : []),
  ]) {
    const browser = await engine.launch(engine === chromium ? { args: ["--no-proxy-server"] } : {});
    try {
      const profile = devices[device];
      const page = engine === webkit ? await browser.newPage() : await browser.newPage(profile);
      if (engine === webkit) {
        await page.setViewportSize(profile.viewport);
        await page.addInitScript((userAgent) => Object.defineProperty(navigator, "userAgent", { get: () => userAgent }),
          profile.userAgent);
      }
      const base = `http://127.0.0.1:${server.address().port}`;
      await page.goto(base, { waitUntil: "domcontentloaded" });
      await page.locator("#feed .item", { hasText: title }).first().click();
      await page.locator("#page-article .article h1").waitFor();
      const requested = performance.now();
      // 没有可朗读正文的内容：自动改为现场生成 AI 摘要，摘要显示后再转成语音。
      await page.getByRole("button", { name: "听这篇文章" }).click();
      await page.locator("#toast", { hasText: "这篇没有可朗读的正文" }).waitFor();
      const player = page.locator("#player-sheet");
      await player.locator(".p-summary .sum-lead").waitFor({ timeout: 60000 });
      const summaryShown = performance.now() - requested;
      const play = player.locator(".controls .play");
      await page.waitForFunction(() => ["暂停", "播放"].includes(document.querySelector("#player-sheet .controls .play").getAttribute("aria-label")),
        null, { timeout: 60000 });
      if (await play.getAttribute("aria-label") === "播放") await play.click();
      await page.waitForFunction(() => /^00:0[1-9]/.test(document.querySelector("#player-sheet .clock span").textContent), null, { timeout: 30000 });
      const firstPlay = performance.now() - requested;
      await play.click();
      assert.equal(await play.getAttribute("aria-label"), "播放");
      await player.locator(".seekbar").evaluate((element) => {
        element.value = "0.1";
        element.dispatchEvent(new Event("input", { bubbles: true }));
      });
      assert.equal(await player.locator(".clock span").first().textContent(), "00:00");
      console.log(`PASS ${device} live AI summary shown before speech, pause and seek`);
      console.log(`TIMING ${device} click to summary ${Math.round(summaryShown)} ms, click to playback ${Math.round(firstPlay)} ms`);
    } finally {
      await browser.close();
    }
  }
} finally {
  await new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
}
