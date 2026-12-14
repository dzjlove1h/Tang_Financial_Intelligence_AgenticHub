import assert from "node:assert/strict";
import { once } from "node:events";
import { appendFile, cp, mkdir, mkdtemp, readFile, realpath, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { basename, dirname, join } from "node:path";
import { pathToFileURL } from "node:url";
import test from "node:test";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.MOBILE_PLAYWRIGHT || "playwright");
const source = new URL("../../", import.meta.url);

test("local CSS updates in place and script changes resume the open article", async (t) => {
  const parent = await realpath(tmpdir());
  const root = await mkdtemp(join(parent, "mobile-live-"));
  let browser;
  let server;
  t.after(async () => {
    await browser?.close();
    server?.closeAllConnections();
    if (server?.listening) await new Promise((resolve) => server.close(resolve));
    const resolved = await realpath(root);
    if (dirname(resolved) === parent && basename(resolved).startsWith("mobile-live-")) {
      await rm(resolved, { recursive: true });
    }
  });

  await mkdir(join(root, "scripts"));
  await mkdir(join(root, "design-preview", "mobile-plaza", "marks"), { recursive: true });
  const files = ["scripts/serve-mobile.mjs", "scripts/mobile-live-reload.mjs",
    "design-preview/mobile-plaza/mobile.css", "design-preview/mobile-plaza/identity.js",
    "design-preview/mobile-plaza/marks/tang-sail.svg"];
  await Promise.all([
    ...files.map((file) => cp(new URL(file, source), join(root, file))),
    cp(new URL("web/mobile/", source), join(root, "web", "mobile"), { recursive: true }),
  ]);
  const { createMobileServer } = await import(pathToFileURL(join(root, "scripts", "serve-mobile.mjs")));
  server = createMobileServer({ watchFrontend: true }).listen(0, "127.0.0.1");
  await once(server, "listening");
  browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await page.addInitScript(() => { window.mobileTestPage = Math.random(); });
  const title = "热更新验收文章";
  const item = { id: "00000000-0000-0000-0000-000000000031", title, platform: "wechat",
    display_time: "2026-12-10T08:00:00+08:00", source_url: "https://example.org/story" };
  await page.route("**/v1/contents**", (route) => {
    if (new URL(route.request().url()).pathname === "/v1/contents") {
      return route.fulfill({ json: { items: [item], next_cursor: null } });
    }
    return route.fulfill({ json: { ...item,
      paragraphs: Array.from({ length: 40 }, (_, index) => ({ text: `热更新验收第 ${index + 1} 段` })),
    } });
  });

  const connected = page.waitForResponse((response) => response.url().endsWith("/__mobile_reload"));
  await page.goto(`http://127.0.0.1:${server.address().port}/`);
  assert.equal((await connected).status(), 200);
  const filter = page.getByLabel("按来源平台筛选");
  await filter.selectOption("wechat");
  await page.getByRole("button", { name: title }).click();
  const dialog = page.getByRole("dialog", { name: title });
  await dialog.getByText("热更新验收第 1 段", { exact: true }).waitFor();
  const body = dialog.locator(".sheet-body");
  await body.evaluate((node) => { node.scrollTop = 300; });
  const scroll = await body.evaluate((node) => node.scrollTop);
  assert.ok(scroll > 0);
  const navigation = await page.evaluate(() => window.mobileTestPage);

  await appendFile(join(root, "web", "mobile", "app.css"), "\n:root { --reload-check: applied; }\n");
  await page.waitForFunction(() => getComputedStyle(document.documentElement).getPropertyValue("--reload-check").trim() === "applied");
  assert.equal(await page.evaluate(() => window.mobileTestPage), navigation);
  assert.equal(await body.evaluate((node) => node.scrollTop), scroll);

  const script = join(root, "web", "mobile", "reader.mjs");
  const previous = await readFile(script, "utf8");
  await writeFile(script, previous.replace("企业广场发表暂未开放", "更新后的发表占位"));
  await page.getByTitle("更新后的发表占位").waitFor();
  await dialog.getByText("热更新验收第 1 段", { exact: true }).waitFor();
  assert.notEqual(await page.evaluate(() => window.mobileTestPage), navigation);
  assert.equal(await filter.inputValue(), "wechat");
  assert.equal(await body.evaluate((node) => node.scrollTop), scroll);
});
