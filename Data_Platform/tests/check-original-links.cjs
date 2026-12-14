// Run from Data_Platform with Node.js, Playwright and its Chromium installed.
// Intercept all network requests. No member token, source writes or remote navigation.
const assert = require("node:assert/strict");
const path = require("node:path");
const test = require("node:test");
const { chromium } = require("playwright");

test("the source workbench links directly to each latest article in one list request", async () => {
  const links = {
    wechat: "http://mp.weixin.qq.com/s?__biz=abc%3D&mid=10&idx=1&sn=xyz#rd",
    x: "https://x.com/news/status/1234567890123456789",
    douyin: "https://www.douyin.com/video/7654321098765432109",
    xiaohongshu: "https://www.xiaohongshu.com/explore/0123456789abcdef01234567",
  };
  const source = (platform, source_url, id) => ({
    id, platform, display_name: platform, tags: [], category: "", business_status: "active",
    scope: "personal", home_url: "https://example.org/profile", access_status: "sync_ready",
    latest_content: source_url === undefined ? null : { id, source_url, title: "最新 <b>标题</b>" },
  });
  const rows = Object.entries(links).map(([platform, url], i) => source(platform, url, i));
  for (const url of [null, undefined, "javascript:alert(1)", "https://user@invalid.example/"]) {
    rows.push(source("wechat", url, rows.length));
  }
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 360, height: 800 } });
    const calls = [];
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route(/.*/, (route) => {
      const { pathname, search } = new URL(route.request().url());
      if (["/ui/index.html", "/ui/styles.css", "/ui/sources.js"].includes(pathname)) {
        return route.fulfill({ path: path.join(__dirname, "../app/web", path.basename(pathname)) });
      }
      if (pathname === "/v1/auth/session") return route.fulfill({ status: 404, json: {} });
      calls.push(route.request().method() + " " + pathname + search);
      return pathname === "/v1/sources" ? route.fulfill({ json: rows }) : route.abort();
    });
    await page.goto("http://localhost/ui/index.html");
    await page.locator("#list article").last().waitFor({ timeout: 5000 });
    assert.deepEqual(errors, []);
    assert.deepEqual(calls, ["GET /v1/sources?include_latest=true"]);
    assert.equal(await page.locator("#list article").count(), rows.length);
    assert.equal(await page.locator("#list a").count(), 4);
    assert.equal(await page.locator("#list .latest b").count(), 0);
    for (const [platform, url] of Object.entries(links)) {
      await page.locator("#platform").selectOption(platform);
      const link = page.locator("#list a");
      assert.equal(await link.getAttribute("href"), url.replace(/^http:/, "https:"));
      assert.equal(await link.getAttribute("target"), "_blank");
      assert.equal(await link.getAttribute("rel"), "noopener noreferrer");
    }
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    assert.equal(calls.length, 1);
  } finally {
    await browser.close();
  }
});
