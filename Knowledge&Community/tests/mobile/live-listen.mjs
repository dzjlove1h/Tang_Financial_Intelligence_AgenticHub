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
      await page.getByRole("button", { name: title, exact: true }).click();
      const requested = performance.now();
      await page.getByRole("button", { name: "听原文章" }).click();
      await page.getByText("该文章将使用AI摘要来解读", { exact: true }).waitFor();
      const notice = performance.now();
      await page.locator("#listen-meta").getByText(/AI 摘要/).waitFor();
      const switchTime = performance.now() - notice;
      assert.ok(switchTime >= 2500 && switchTime <= 4500);
      await page.waitForFunction(() => {
        const audio = document.querySelector("#listen-audio");
        return !audio.paused || document.querySelector("#listen-status").textContent === "已就绪，点按播放";
      });
      if (await page.getByText("已就绪，点按播放").isVisible()) await page.locator("#listen-toggle").click();
      await page.waitForFunction(() => document.querySelector("#listen-audio").currentTime > 0.2);
      const firstPlay = performance.now() - requested;
      await page.locator("#listen-toggle").click();
      assert.equal(await page.locator("#listen-audio").evaluate((element) => element.paused), true);
      await page.locator("#listen-seek").evaluate((element) => {
        element.value = "0.1";
        element.dispatchEvent(new Event("input", { bubbles: true }));
      });
      assert.ok(await page.locator("#listen-audio").evaluate((element) => element.currentTime) < 0.25);
      console.log(`PASS ${device} authenticated media-summary audio, three-second switch, pause and seek`);
      console.log(`TIMING ${device} notice to summary ${Math.round(switchTime)} ms, click to playback ${Math.round(firstPlay)} ms`);
    } finally {
      await browser.close();
    }
  }
} finally {
  await new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
}
