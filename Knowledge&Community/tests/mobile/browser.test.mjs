import assert from "node:assert/strict";
import { once } from "node:events";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { after, before, test } from "node:test";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";

const require = createRequire(import.meta.url);
const { chromium, devices } = require(process.env.MOBILE_PLAYWRIGHT || "playwright");
let browser;
let server;
let base;

before(async () => {
  server = createMobileServer().listen(0, "127.0.0.1");
  await once(server, "listening");
  base = `http://127.0.0.1:${server.address().port}`;
  browser = await chromium.launch({ args: ["--no-proxy-server"] });
});

after(async () => {
  await browser?.close();
  server?.close();
});

const uuid = (number) => `00000000-0000-0000-0000-${String(number).padStart(12, "0")}`;

function item(number, fields = {}) {
  return {
    id: uuid(number), version: 1, title: `验收文章 ${number}`, author_name: "验收编辑部", platform: "x",
    display_time: "2026-12-09T16:20:00Z", body_preview: "可读正文预览", source_url: "https://x.com/a/status/1", ...fields,
  };
}

const paragraphs = (count, label = "正文") => Array.from({ length: count }, (_, index) => ({ text: `${label}第 ${index + 1} 段。` }));

/**
 * 打开一个移动端页面，并按需模拟接口：
 * list(route, query) / detail(route, id) / v2(route, id) / summary(route, body)
 */
async function open(t, mocks = {}, device = "Pixel 7") {
  const context = await browser.newContext(typeof device === "string" ? devices[device] : device);
  t.after(() => context.close());
  await context.route("**/v1/contents**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/v1/contents") return mocks.list ? mocks.list(route, url.searchParams) : route.fulfill({ json: { items: [], next_cursor: null } });
    const detail = /^\/v1\/contents\/([0-9a-f-]{36})$/.exec(url.pathname);
    if (detail && mocks.detail) return mocks.detail(route, detail[1]);
    if (mocks.other) return mocks.other(route, url);
    return route.fulfill({ status: 404, json: { code: "not_found" } });
  });
  await context.route("**/v2/contents/**", (route) => {
    const id = /^\/v2\/contents\/([0-9a-f-]{36})$/.exec(new URL(route.request().url()).pathname)?.[1];
    if (id && mocks.v2) return mocks.v2(route, id);
    if (mocks.media) return mocks.media(route);
    return route.fulfill({ status: 404, json: { code: "not_found" } });
  });
  await context.route("**/bridge/summary/stream", (route) => (mocks.summary
    ? mocks.summary(route, route.request().postDataJSON())
    : route.fulfill({ status: 503, json: { code: "deepseek_not_configured" } })));
  const page = await context.newPage();
  page.setDefaultTimeout(6500);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  t.after(() => assert.deepEqual(errors, [], "no uncaught page errors"));
  return page;
}

const reply = (route, items, next = null) => route.fulfill({ json: { items, next_cursor: next } });
const ndjson = (events) => `${events.map((event) => JSON.stringify(event)).join("\n")}\n`;
const card = (page, title) => page.locator("#feed .item", { hasText: title });

test("01 the feed shows the wordmark without a page title, groups by day and pages on scroll", async (t) => {
  const first = item(1);
  const second = item(2);
  const previousDay = item(3, { display_time: "2026-12-09T15:59:00Z", body_preview: null });
  const requests = [];
  const page = await open(t, {
    list(route, query) {
      assert.equal(route.request().headers().authorization, undefined);
      requests.push(query.toString());
      return query.has("cursor") ? reply(route, [first, second, previousDay]) : reply(route, [first], first.id);
    },
  });
  // 固定“今天”为上海时间 12 月 10 日：16:20Z 属于 10 日，15:59Z 属于 9 日。
  await page.clock.setFixedTime(new Date("2026-12-10T12:00:00+08:00"));
  await page.goto(base);
  await card(page, previousDay.title).waitFor();
  assert.deepEqual(requests, ["limit=20", `limit=20&cursor=${first.id}`], "the next page loads when the list end is visible");
  assert.equal(await page.locator("#page-feed .wordmark").innerText(), "领宽科技");
  assert.equal(await page.locator("#page-feed h1").count(), 0, "no large page title");
  assert.equal(await card(page, first.title).count(), 1, "duplicate rows across pages are merged");
  assert.deepEqual(await page.locator("#feed h2.day").evaluateAll((days) => days.map((day) => day.firstChild.textContent)),
    ["今天", "昨天"], "Shanghai day boundaries");
  assert.match(await page.locator("#feed h2.day small").last().innerText(), /12月9日/);
  assert.equal(await card(page, previousDay.title).locator("p").count(), 0, "no preview row without a body preview");
  await page.locator("#feed .more", { hasText: "已经到底了" }).waitFor();
  assert.deepEqual(await page.locator("#dock [data-go]").allInnerTexts().then((labels) => labels.map((label) => label.trim())),
    ["信息广场", "财经电报", "企业广场", "我的"]);
});

test("02 channels filter by platform and a slow stale reply never replaces the newer channel", async (t) => {
  const x = item(1);
  const wechat = item(2, { platform: "wechat", title: "公众号文章" });
  let unblock;
  const slow = new Promise((resolve) => { unblock = resolve; });
  t.after(() => unblock());
  const requests = [];
  const page = await open(t, {
    async list(route, query) {
      requests.push(query.get("platform") || "all");
      if (query.get("platform") === "x") { await slow; return reply(route, [x]).catch(() => {}); }
      if (query.get("platform") === "wechat") return reply(route, [wechat]);
      if (query.get("platform") === "douyin") return reply(route, []);
      return reply(route, [x, wechat]);
    },
  });
  await page.goto(base);
  await card(page, wechat.title).waitFor();
  const channels = page.locator("#channels");
  await channels.getByRole("button", { name: "X", exact: true }).click();
  await channels.getByRole("button", { name: "公众号", exact: true }).click();
  await card(page, wechat.title).waitFor();
  unblock();
  await page.waitForTimeout(300);
  assert.equal(await card(page, x.title).count(), 0, "stale X reply is ignored");
  assert.equal(await channels.getByRole("button", { name: "公众号", exact: true }).getAttribute("aria-pressed"), "true");

  await channels.getByRole("button", { name: "抖音", exact: true }).click();
  await page.getByText("抖音暂无文章").waitFor();
  await page.getByRole("button", { name: "查看全部" }).click();
  await card(page, x.title).waitFor();
  assert.deepEqual(requests, ["all", "x", "wechat", "douyin", "all"]);
});

test("03 weak-network failures keep loaded rows, retry the failed page and explain a 401", async (t) => {
  const first = item(1);
  const second = item(2);
  let listCalls = 0;
  let failMore = true;
  const page = await open(t, {
    list(route, query) {
      listCalls++;
      if (listCalls <= 2) return route.fulfill({ status: 503, json: {} });  // 首屏失败（含一次自动重试）
      if (query.has("cursor") && failMore) { failMore = false; return route.fulfill({ status: 401, json: {} }); }
      return query.has("cursor") ? reply(route, [second]) : reply(route, [first], first.id);
    },
  });
  await page.goto(base);
  await page.getByText("信息广场暂时打不开").waitFor();
  await page.getByRole("button", { name: "重新加载" }).click();
  await card(page, first.title).waitFor();
  await page.getByRole("button", { name: /访问凭据已失效.*点此重试/ }).click();
  await card(page, second.title).waitFor();
  assert.equal(await card(page, first.title).count(), 1, "rows loaded before the failure stay in place");
});

test("04 the reader lays out v2 text, inline images and videos, and returns to the list position", async (t) => {
  const rows = Array.from({ length: 12 }, (_, index) => item(index + 1, { platform: "wechat", title: `长列表文章 ${index + 1}` }));
  const target = rows[9];
  const media = (n) => `/v2/contents/${target.id}/versions/1/media/${uuid(100 + n)}`;
  const page = await open(t, {
    list: (route) => reply(route, rows),
    v2: (route, id) => route.fulfill({ json: {
      id, version: 1, platform: "wechat", title: target.title, author_name: "验收编辑部", source_url: "https://mp.weixin.qq.com/s/a",
      published_at: "2026-12-09T07:30:00Z", body_text: "第一段\n第二段",
      content_blocks: [
        { type: "paragraph", text: "图文第一段。" },
        { type: "image", availability: "ready", url: media(1), media_type: "image/png" },
        { type: "paragraph", text: "图文第二段。" },
        { type: "image", availability: "pending" },
        { type: "video", availability: "ready", url: media(2), media_type: "video/mp4" },
        { type: "video", availability: "reference_only" },
        { type: "image", availability: "ready", url: "https://evil.example/x.png" },
      ],
    } }),
    // 图片返回 404，验证失败提示；视频请求挂起，保持播放器在原位。
    media: (route) => (route.request().url().includes(uuid(102)) ? undefined : route.fulfill({ status: 404, body: "" })),
  });
  await page.goto(base);
  await card(page, target.title).scrollIntoViewIfNeeded();
  const listY = await page.evaluate(() => window.scrollY);
  assert.ok(listY > 0);
  await card(page, target.title).click();
  const article = page.locator("#page-article .article");
  await article.getByText("图文第二段。").waitFor();
  assert.equal(await page.evaluate(() => location.hash), `#/a/${target.id}`);
  assert.equal(await article.locator("h1").innerText(), target.title);
  assert.deepEqual(await article.locator(".prose > *").evaluateAll((nodes) => nodes.map((node) => node.tagName + (node.className ? `.${node.className.split(" ")[0]}` : ""))),
    ["P", "FIGURE.fig", "P", "DIV.media-note", "FIGURE.vid", "DIV.media-note", "DIV.media-note"]);
  await article.locator(".prose > .fig .media-note", { hasText: "图片加载失败" }).waitFor();
  assert.match(await article.locator(".prose > .media-note").nth(0).innerText(), /这张图处理中/);
  assert.equal(await article.locator(".prose > .vid video").getAttribute("src"), media(2));
  assert.equal(await article.locator('img[src^="https://evil"]').count(), 0, "only same-origin v2 media URLs are loaded");
  assert.match(await article.locator(".prose > .media-note").nth(1).innerText(), /视频在公众号原文中/);
  assert.match(await article.locator(".prose > .media-note").nth(2).innerText(), /这张图暂不可用/);
  assert.deepEqual(await page.locator(".fab-bar .fab").allInnerTexts(), ["听", "原", "评"]);
  // 「评」是占位入口（aria-disabled），点按只提示暂未开放。
  await page.getByRole("button", { name: "评论（暂未开放）" }).click({ force: true });
  await page.locator("#toast", { hasText: "评论暂未开放" }).waitFor();

  await page.getByRole("button", { name: "返回" }).click();
  await card(page, target.title).waitFor();
  await page.waitForFunction((y) => Math.abs(window.scrollY - y) < 3, listY);
});

test("05 the v1 fallback keeps archived pictures after the text and removes a title repeated as the first line", async (t) => {
  const target = item(1, { platform: "douyin", title: "抖音标题很长很长的一句话，后面", source_url: "https://www.douyin.com/video/7" });
  const imageId = uuid(50);
  const page = await open(t, {
    list: (route) => reply(route, [target]),
    detail: (route, id) => route.fulfill({ json: { ...target, id,
      paragraphs: [{ text: "抖音标题很长很长的一句话，后面还有半句。" }, { text: "第二行说明。" }],
      images: [{ id: imageId, url: `/v1/contents/${id}/images/${imageId}` }], has_unavailable_images: true } }),
    other: (route) => route.fulfill({ status: 404, body: "" }),
  });
  await page.goto(`${base}/#/a/${target.id}`);
  const article = page.locator("#page-article .article");
  await article.getByText("第二行说明。").waitFor();
  assert.equal(await article.locator(".prose p").first().innerText(), "…还有半句。");
  assert.match(await article.locator(".figures-head").innerText(), /文章配图 · 2/);
  assert.equal(await article.locator(".prose > .fig").count(), 1, "the archived picture follows the text");
  assert.equal(await article.locator(".media-note.hero").count(), 1, "the douyin video leads the page");
  assert.match(await article.locator(".media-note.hero").innerText(), /视频在抖音原文中/);
  assert.equal(await article.getByText("旧版详情接口").count(), 0);
});

test("06 AI summary reads a version on tap, retries and rechecks access when reopened", async (t) => {
  const target = item(1, { platform: "wechat", title: "陶冬最新分享" });
  const text = "## 一句话\n陶冬认为美股或将调整。\n## 关键信息\n- 市值为 GDP 的 2.3 倍\n## 观点\n1. 陶冬：AI 机会在应用\n## 关键词\n美股、AI\n## 分类\n宏观经济\n";
  let calls = 0;
  let release;
  const page = await open(t, {
    list: (route) => reply(route, [target]),
    v2: (route, id) => route.fulfill({ json: { id, version: 1, platform: "wechat", title: target.title,
      content_blocks: [{ type: "paragraph", text: "正文。" }] } }),
    async summary(route, body) {
      calls++;
      assert.deepEqual(body, { content_id: target.id, version: 1 });
      if (calls === 1) return route.fulfill({ contentType: "application/x-ndjson", body: ndjson([{ type: "stage", stage: "reading" }, { type: "error", code: "rate_limited" }]) });
      if (calls === 2) await new Promise((resolve) => { release = resolve; });
      return route.fulfill({ contentType: "application/x-ndjson", body: ndjson([
        { type: "stage", stage: "reading" }, { type: "material", coverage: "完整", paragraphs: 1, images: 0, videos: 0, via: "v2" },
        { type: "stage", stage: "writing" }, ...text.match(/[\s\S]{1,8}/g).map((piece) => ({ type: "delta", text: piece })),
        { type: "done", version: 1, summary_sha256: "a".repeat(64) },
      ]) });
    },
  });
  await page.goto(`${base}/#/a/${target.id}`);
  await page.getByText("正文。").waitFor();
  assert.equal(calls, 0, "nothing is generated before the tap");
  await page.locator(".ai-entry").click();
  const sheet = page.locator("#summary-sheet");
  await sheet.getByText("请求太频繁，请稍后再试").waitFor();
  await sheet.getByRole("button", { name: "重新读取" }).click();
  await sheet.locator(".gen").waitFor();
  await sheet.getByRole("button", { name: "关闭摘要" }).click();
  release();
  await page.locator(".ai-entry").click();
  await sheet.locator(".sum-lead", { hasText: "陶冬认为美股或将调整。" }).waitFor();
  assert.equal(calls, 3, "reopening rechecks access");
  assert.deepEqual(await sheet.locator(".points li").allInnerTexts(), ["陶冬：AI 机会在应用"]);
  assert.equal(await sheet.locator(".num").first().innerText(), "2.3 倍");
  await sheet.getByRole("button", { name: "听摘要" }).waitFor();
  await sheet.getByText("中台已发布的 AI 摘要").waitFor();
  await page.goto(`${base}/#/`);
  assert.equal(await page.locator("#feed .ai-chip").count(), 0, "summaries are not previewed in the list");
});

test("07 mobile proportions hold at narrow, standard, large and short landscape viewports", async (t) => {
  const rows = Array.from({ length: 6 }, (_, index) => item(index + 1, { platform: ["wechat", "x", "xiaohongshu", "douyin"][index % 4],
    title: `一个用来检查折行的很长很长的标题，包含 English words 和数字 2026 ${index}` }));
  for (const [width, height] of [[320, 568], [360, 640], [390, 844], [430, 932], [844, 390]]) {
    await t.test(`${width}×${height}`, async (t) => {
      const page = await open(t, {
        list: (route) => reply(route, rows),
        v2: (route, id) => route.fulfill({ json: { id, version: 1, platform: "wechat", title: rows[0].title,
          content_blocks: paragraphs(30).map((block) => ({ type: "paragraph", ...block })) } }),
      }, { viewport: { width, height }, isMobile: width < 800, hasTouch: true, deviceScaleFactor: 2 });
      await page.goto(base);
      await card(page, rows[5].title).waitFor();
      const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
      assert.ok(await fits(), "feed has no horizontal overflow");
      const dock = await page.locator("#dock").boundingBox();
      assert.ok(dock.y + dock.height <= height + 1 && dock.height >= 48, "dock sits at the bottom with a usable height");
      await page.evaluate(() => window.scrollTo(0, 400));
      const bar = await page.locator("#channels").boundingBox();
      assert.ok(bar.y >= -1 && bar.y < 60, "channel bar stays reachable while scrolling");

      await card(page, rows[0].title).click();
      await page.getByText("正文第 30 段。").waitFor();
      assert.ok(await fits(), "reader has no horizontal overflow");
      for (const fab of await page.locator(".fab-bar .fab").all()) {
        const box = await fab.boundingBox();
        assert.ok(box.x >= 0 && box.x + box.width <= width && box.y + box.height <= height && box.width >= 40, "floating action is reachable");
      }
      const size = await page.locator(".prose p").first().evaluate((node) => parseFloat(getComputedStyle(node).fontSize));
      assert.ok(size >= 15, `body text is readable (${size}px)`);
    });
  }
});

test("08 the company plaza stays on labeled demo data and 我的 keeps reading preferences", async (t) => {
  const page = await open(t, { list: (route) => reply(route, [item(1)]) });
  await page.goto(base);
  await card(page, "验收文章 1").waitFor();
  await page.locator('#dock [data-go="plaza"]').click();
  await page.locator("#page-plaza").getByText("演示数据").first().waitFor();
  const quote = page.locator("#plaza .quote").first();
  await quote.waitFor();
  const story = await quote.innerText();
  await quote.click();
  await page.locator("#page-article .article h1").waitFor();
  assert.match(await page.locator("#page-article .article").innerText(), /演示数据/);
  assert.ok(story.length > 0);
  await page.goBack();
  await page.locator("#plaza .quote").first().waitFor();

  await page.locator('#dock [data-go="me"]').click();
  await page.locator("#me").getByText("阅读偏好").waitFor();
  await page.locator("#me").getByRole("button", { name: "暗灰" }).click();
  assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), "dark");
  await page.locator("#me").getByRole("button", { name: "大", exact: true }).click();
  await page.reload();
  assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), "dark");
  assert.equal(await page.evaluate(() => document.documentElement.dataset.readingSize), "2");
  for (const placeholder of ["我的收藏", "收听记录", "评论与发表"]) {
    assert.match(await page.locator("#me").getByText(placeholder).locator("..").innerText(), /敬请期待/);
  }
});

test("09 live API covers member reads and normal versus throttled mobile timing", {
  skip: !process.env.MOBILE_TEST_SESSION_FILE && "requires a local two-member API fixture",
}, async (t) => {
  const { owner, other } = JSON.parse(await readFile(process.env.MOBILE_TEST_SESSION_FILE, "utf8"));
  async function previewFor(previewToken) {
    const preview = createMobileServer({ previewToken, upstream: process.env.MOBILE_TEST_API }).listen(0, "127.0.0.1");
    t.after(() => preview.close());
    await once(preview, "listening");
    return `http://127.0.0.1:${preview.address().port}`;
  }
  const ownerPreview = await previewFor(owner);
  const otherPreview = await previewFor(other);
  const timings = [];
  for (const network of ["正常", "受限网络"]) {
    const context = await browser.newContext(devices["Pixel 7"]);
    t.after(() => context.close());
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    if (network === "受限网络") {
      const cdp = await context.newCDPSession(page);
      await cdp.send("Network.emulateNetworkConditions", {
        offline: false, latency: 300, downloadThroughput: 160000, uploadThroughput: 64000, connectionType: "cellular3g",
      });
    }
    const report = { network };
    let start = performance.now();
    await page.goto(ownerPreview);
    await page.locator("#feed .item").first().waitFor();
    report.firstListMs = Math.round(performance.now() - start);
    // 先滚动触发第二页。只有末页返回后才显示“已经到底了”。
    await page.locator("#feed .item").last().scrollIntoViewIfNeeded();
    await page.waitForFunction(() => document.querySelectorAll("#feed .item").length === 23);
    await page.locator("#feed .more", { hasText: "已经到底了" }).waitFor();

    start = performance.now();
    await page.locator("#channels").getByRole("button", { name: "公众号", exact: true }).click();
    const wechat = page.locator("#feed .item", { hasText: /移动验收公众号/ }).first();
    await wechat.waitFor();
    report.filterMs = Math.round(performance.now() - start);
    start = performance.now();
    await wechat.click();
    await page.getByText("自有验收正文第一段。", { exact: true }).waitFor();
    report.detailMs = Math.round(performance.now() - start);
    await page.getByRole("button", { name: "返回" }).click();
    assert.equal(await page.locator("#channels").getByRole("button", { name: "公众号", exact: true }).getAttribute("aria-pressed"), "true");

    await page.goto(otherPreview);
    await page.locator("#feed .item", { hasText: /移动验收资料乙/ }).first().waitFor();
    assert.equal(await page.locator("#feed .item", { hasText: /移动验收公众号/ }).count(), 0);
    timings.push(report);
  }
  t.diagnostic(JSON.stringify(timings));
});
