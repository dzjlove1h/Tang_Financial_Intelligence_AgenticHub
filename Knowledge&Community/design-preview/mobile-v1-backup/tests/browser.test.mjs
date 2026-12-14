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

function item(number, fields = {}) {
  return {
    id: `00000000-0000-0000-0000-${String(number).padStart(12, "0")}`,
    title: `验收文章 ${number}`,
    author_name: "验收编辑部",
    platform: "x",
    display_time: "2026-12-09T16:20:00Z",
    body_preview: "可读正文预览",
    ...fields,
  };
}

async function open(t, respond, device = "Pixel 7") {
  const context = await browser.newContext(typeof device === "string" ? devices[device] : device);
  t.after(() => context.close());
  if (respond) await context.route("**/v1/contents**", respond);
  const page = await context.newPage();
  page.setDefaultTimeout(6500);
  return page;
}

async function previewFor(t, previewToken) {
  const preview = createMobileServer({ previewToken, upstream: process.env.MOBILE_TEST_API }).listen(0, "127.0.0.1");
  t.after(() => preview.close());
  await once(preview, "listening");
  return `http://127.0.0.1:${preview.address().port}`;
}

function reply(route, items, next = null) {
  return route.fulfill({ json: { items, next_cursor: next } });
}

test("03 timeline uses one request, merges days across pages and rejects a stale filter", async (t) => {
  const first = item(1);
  const second = item(2);
  const previousDay = item(3, { display_time: "2026-12-09T15:59:00Z", body_preview: null });
  const wechat = item(4, { platform: "wechat" });
  const requests = [];
  let unblock;
  const pending = new Promise((resolve) => { unblock = resolve; });
  t.after(unblock);
  const page = await open(t, async (route) => {
    const query = new URL(route.request().url()).searchParams;
    assert.equal(route.request().headers().authorization, undefined);
    requests.push(query.toString());
    if (query.get("platform") === "x") {
      await pending;
      await reply(route, [first]).catch(() => {});
    } else if (query.get("platform") === "wechat") {
      await reply(route, [wechat]);
    } else if (query.has("cursor")) {
      await reply(route, [first, second, previousDay]);
    } else {
      await reply(route, [first], first.id);
    }
  });
  await page.goto(base);
  await page.getByRole("button", { name: first.title }).waitFor();
  assert.deepEqual(requests, ["limit=20"]);
  await page.getByRole("button", { name: "加载更多" }).click();
  await page.getByRole("button", { name: previousDay.title }).waitFor();
  assert.equal(requests[1], `limit=20&cursor=${first.id}`);
  assert.equal(await page.locator(".feed-day").count(), 2);
  assert.equal(await page.locator(".feed-day").first().locator("li").count(), 2);
  assert.equal(await page.locator(".feed-day").last().locator(".excerpt").count(), 0);
  assert.equal(await page.getByRole("button", { name: "加载更多" }).isVisible(), false);

  const slow = page.waitForRequest((request) => request.url().includes("platform=x"));
  await page.getByLabel("按来源平台筛选").selectOption("x");
  await slow;
  await page.getByLabel("按来源平台筛选").selectOption("wechat");
  await page.getByRole("button", { name: wechat.title }).waitFor();
  unblock();
  await page.waitForFunction(() => document.querySelector("#timeline").getAttribute("aria-busy") === "false");
  assert.equal(await page.getByRole("button", { name: first.title }).isVisible(), false);
  assert.equal(await page.getByRole("button", { name: wechat.title }).isVisible(), true);
});

test("03 paginated timestamps retain precision in the timeline and reader", async (t) => {
  const first = item(1);
  const midnight = "2026-12-09T16:00:00Z";
  const legacyDate = item(2, { platform: "wechat", display_time: midnight, published_at: midnight });
  const exactMidnight = item(3, { ...legacyDate, id: item(3).id, title: item(3).title,
    published_precision: "minute" });
  const dateOnly = item(4, { display_time: "2026-12-09" });
  const collectedMidnight = item(5, { platform: "wechat", display_time: midnight,
    published_at: null, collected_at: midnight });
  const preciseTime = item(6, { platform: "wechat", display_time: "2026-12-09T15:59:00Z",
    published_at: "2026-12-09T15:59:00Z" });
  const page = await open(t, async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith(legacyDate.id)) return route.fulfill({ json: legacyDate });
    if (url.searchParams.has("cursor")) {
      return reply(route, [legacyDate, exactMidnight, collectedMidnight, preciseTime, dateOnly]);
    }
    return reply(route, [first], first.id);
  });

  await page.goto(base);
  await page.getByRole("button", { name: "加载更多" }).click();
  await page.getByRole("button", { name: dateOnly.title, exact: true }).waitFor();
  assert.deepEqual(await page.locator(".feed-date > time").allTextContents(), ["12月10日", "12月9日"]);
  assert.deepEqual(await page.locator(".story > time").allTextContents(),
    ["00:20", "12/10", "00:00", "00:00", "23:59", "12/9"]);

  await page.getByRole("button", { name: legacyDate.title, exact: true }).click();
  const detailTime = page.getByRole("dialog").locator("time");
  assert.equal(await detailTime.textContent(), "2026年12月10日");
  assert.equal(await detailTime.getAttribute("datetime"), "2026-12-10");
});

test("07 mobile proportions hold at narrow, standard, large and short landscape viewports", async (t) => {
  const longTitle = "移动端版式验收：制造业库存回升使得采购业务需要同步调整供应周期和运营资金安排，并重新核对季度订单、原料交付和企业现金流预测";
  const articles = [item(1, { title: longTitle }), ...Array.from({ length: 14 }, (_, index) => item(index + 2))];
  const display = [
    { width: 320, height: 568 }, { width: 360, height: 640 }, { width: 390, height: 844 },
    { width: 430, height: 932 }, { width: 844, height: 390 },
  ];
  for (const viewport of display) {
    await t.test(`${viewport.width}×${viewport.height}`, async (size) => {
      const page = await open(size, (route) => {
        if (new URL(route.request().url()).pathname === "/v1/contents") return reply(route, articles);
        return route.fulfill({ json: {
          ...articles[0], source_url: "https://example.org/mobile",
          paragraphs: Array.from({ length: 25 }, (_, index) => ({ text: `第 ${index + 1} 段可滚动的移动端验收正文。` })),
        } });
      }, { ...devices["iPhone 13"], viewport, screen: viewport });
      await page.goto(base);
      const title = page.getByRole("button", { name: longTitle });
      await title.waitFor();

      for (const theme of ["light", "dark"]) {
        assert.equal(await page.locator("html").getAttribute("data-theme"), theme);
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), viewport.width);
        const filter = await page.getByLabel("按来源平台筛选").boundingBox();
        const weekday = await page.locator(".feed-date .day").first().boundingBox();
        assert.ok(weekday.x + weekday.width <= filter.x, "日期文字与筛选器不重叠");
        assert.ok(await title.evaluate((node) => node.clientHeight > parseFloat(getComputedStyle(node).lineHeight)), "长标题换行");
        await page.evaluate(() => scrollTo(0, document.body.scrollHeight));
        const dock = await page.locator("#dock").boundingBox();
        const lastCard = await page.locator(".story").last().boundingBox();
        assert.ok(lastCard.y + lastCard.height <= dock.y + 1, "最后一条没有被导航遮挡");
        await page.evaluate(() => scrollTo(0, 0));
        if (theme === "light") await page.getByRole("button", { name: "切换为暗灰主题" }).click();
      }

      await title.click();
      const dialog = page.getByRole("dialog");
      await dialog.getByText("第 1 段可滚动的移动端验收正文。").waitFor();
      const readingArea = dialog.locator(".sheet-body");
      assert.ok(await readingArea.evaluate((node) => node.scrollHeight > node.clientHeight));
      const rect = await dialog.boundingBox();
      assert.ok(rect.y >= 0 && rect.y + rect.height <= viewport.height + 1);
      const actions = dialog.getByRole("group", { name: "文章操作" });
      const floating = await actions.boundingBox();
      const reader = await readingArea.boundingBox();
      assert.equal(await actions.evaluate((node) => getComputedStyle(node).position), "absolute");
      assert.ok(floating.width < rect.width * 0.7 && floating.x + floating.width < rect.x + rect.width);
      assert.ok(floating.y < reader.y + reader.height, "操作组应浮在阅读区上方");
      const original = dialog.getByRole("link", { name: "原文", exact: true });
      const before = await original.boundingBox();
      await readingArea.evaluate((node) => { node.scrollTop = node.scrollHeight; });
      assert.ok(await readingArea.evaluate((node) => node.scrollTop > 0));
      const after = await original.boundingBox();
      assert.ok(Math.abs(before.y - after.y) <= 1 && after.x > viewport.width / 2);
      const lastParagraph = await dialog.getByText("第 25 段可滚动的移动端验收正文。").boundingBox();
      assert.ok(lastParagraph.y + lastParagraph.height <= floating.y, "滚到底时末段应完全露出");
      assert.equal(await original.getAttribute("href"), "https://example.org/mobile");
    });
  }
});

test("07 live API covers member reads and normal versus throttled mobile timing", {
  skip: !process.env.MOBILE_TEST_SESSION_FILE && "requires a local two-member API fixture",
}, async (t) => {
  const { owner, other } = JSON.parse(await readFile(process.env.MOBILE_TEST_SESSION_FILE, "utf8"));
  const ownerPreview = await previewFor(t, owner);
  const otherPreview = await previewFor(t, other);
  const timings = [];
  for (const network of ["正常", "受限网络"]) {
    const page = await open(t, null);
    if (network === "受限网络") {
      const cdp = await page.context().newCDPSession(page);
      await cdp.send("Network.emulateNetworkConditions", {
        offline: false, latency: 300, downloadThroughput: 160000, uploadThroughput: 64000, connectionType: "cellular3g",
      });
    }
    const requests = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (url.pathname.startsWith("/v1/contents")) requests.push(url.pathname + url.search);
    });
    const filter = page.getByLabel("按来源平台筛选");
    const report = { network };
    let start = performance.now();
    await page.goto(ownerPreview);
    await page.locator(".story").first().waitFor();
    report.firstListMs = Math.round(performance.now() - start);
    assert.deepEqual(requests, ["/v1/contents?limit=20"]);
    await page.getByRole("button", { name: "加载更多" }).click();
    await page.waitForFunction(() => document.querySelectorAll(".story").length === 23);

    start = performance.now();
    await filter.selectOption("wechat");
    const wechat = page.getByRole("button", { name: /^移动验收公众号/ });
    await wechat.waitFor();
    report.filterMs = Math.round(performance.now() - start);
    start = performance.now();
    await wechat.click();
    await page.getByRole("dialog").getByText("自有验收正文第一段。", { exact: true }).waitFor();
    report.detailMs = Math.round(performance.now() - start);
    assert.match(requests.at(-1), /^\/v1\/contents\/[0-9a-f-]{36}$/);
    await page.getByRole("button", { name: "关闭" }).click();
    assert.equal(await filter.inputValue(), "wechat");

    await page.goto(otherPreview);
    await page.getByRole("button", { name: /^移动验收资料乙/ }).waitFor();
    assert.equal(await wechat.count(), 0);
    timings.push(report);
  }
  t.diagnostic(JSON.stringify(timings));
});

test("04 reader opens authorized text and restores scroll and focus", async (t) => {
  const items = Array.from({ length: 18 }, (_, index) => item(index + 1));
  const opened = [];
  const page = await open(t, async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/v1/contents") return reply(route, items);
    const id = path.split("/").at(-1);
    opened.push(id);
    if (id === items[12].id) return route.fulfill({ status: 403, json: { code: "forbidden" } });
    return route.fulfill({ json: {
      ...items.find((entry) => entry.id === id),
      paragraphs: id === items[11].id ? [] : [{ text: "正文 <b>作为文本</b>" }],
      source_url: "https://example.org/article",
    } });
  });

  await page.goto(base);
  const opener = page.getByRole("button", { name: items[10].title, exact: true });
  await opener.scrollIntoViewIfNeeded();
  const beforeScroll = await page.evaluate(() => scrollY);
  assert.ok(beforeScroll > 0);
  assert.deepEqual(opened, []);
  await opener.click();
  await page.getByText("正文 <b>作为文本</b>").waitFor();
  const dialog = page.getByRole("dialog");
  assert.equal(await dialog.getByRole("heading", { name: items[10].title }).count(), 1);
  assert.equal(await dialog.getByText("原文章", { exact: true }).count(), 0);
  assert.equal(await dialog.getByText("查看原文", { exact: true }).count(), 0);
  assert.deepEqual(await dialog.locator(".article-actions > *").allTextContents(), ["听", "原", ""]);
  assert.equal(await dialog.getByRole("button", { name: "听", exact: true }).isEnabled(), false);
  const publish = dialog.getByRole("button", { name: "发表", exact: true });
  assert.equal(await publish.isEnabled(), false);
  assert.equal(await publish.locator('svg[aria-hidden="true"]').isVisible(), true);
  assert.equal(await dialog.getByRole("link", { name: "原文", exact: true }).getAttribute("href"), "https://example.org/article");
  await page.getByRole("button", { name: "关闭" }).click();
  await page.getByRole("dialog").waitFor({ state: "hidden" });
  assert.equal(await opener.evaluate((button) => document.activeElement === button), true);
  assert.ok(Math.abs(await page.evaluate(() => scrollY) - beforeScroll) <= 2);

  await page.getByRole("button", { name: items[11].title, exact: true }).click();
  await page.getByText("暂无可读正文。").waitFor();
  assert.equal(await dialog.getByRole("link", { name: "原文", exact: true }).isVisible(), true);
  await page.keyboard.press("Escape");
  const revoked = page.getByRole("button", { name: items[12].title, exact: true });
  await revoked.click();
  await page.getByText("这篇文章暂不可访问。").waitFor();
  assert.equal(await dialog.getByRole("link", { name: "原文", exact: true }).count(), 0);
  await page.getByRole("button", { name: "关闭" }).click();
  assert.equal(await revoked.count(), 0);
});

test("04 reader displays original archived pictures and a broken image fallback", async (t) => {
  const article = item(1);
  const imageId = item(2).id;
  const unavailableId = item(3).id;
  const imagePath = `/v1/contents/${article.id}/images/`;
  const page = await open(t, async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/v1/contents") return reply(route, [article]);
    if (path === imagePath + imageId) {
      return route.fulfill({ contentType: "image/gif",
        body: Buffer.from("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7", "base64") });
    }
    if (path === imagePath + unavailableId) return route.fulfill({ status: 404 });
    return route.fulfill({ json: {
      ...article, paragraphs: [{ text: "正文保持可读" }], source_url: "https://example.org/article",
      images: [{ id: imageId, url: imagePath + imageId }, { id: unavailableId, url: imagePath + unavailableId }],
      has_unavailable_images: true,
    } });
  });
  await page.goto(base);
  await page.getByRole("button", { name: article.title }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("heading", { name: "原文配图" }).waitFor();
  const image = dialog.getByRole("img", { name: "原文配图 1" });
  await image.scrollIntoViewIfNeeded();
  await page.waitForFunction(() => document.querySelector(".article-gallery img")?.naturalWidth > 0);
  await dialog.getByText("这张配图暂不可用。").waitFor();
  assert.equal(await dialog.getByText("正文保持可读").isVisible(), true);
  assert.equal(await dialog.getByText("部分配图尚未归档。").isVisible(), true);
  assert.equal(await dialog.getByRole("link", { name: "原文", exact: true }).isVisible(), true);
});

test("05 weak-network retries preserve pagination, distinguish empty, and recover from a 401", async (t) => {
  const first = item(1);
  const second = item(2);
  const fresh = item(3, { title: "成员乙的文章" });
  let initialFailures = 0;
  let pages = 0;
  let expired = false;
  let recovered = false;
  const page = await open(t, async (route) => {
    const query = new URL(route.request().url()).searchParams;
    if (recovered) return reply(route, [fresh]);
    if (expired) return route.fulfill({ status: 401, json: { code: "unauthorized" } });
    if (query.has("platform")) return reply(route, []);
    if (query.has("cursor")) {
      assert.equal(query.get("cursor"), first.id);
      pages++;
      if (pages === 1) return route.fulfill({ status: 503, json: { code: "unavailable" } });
      return reply(route, [second]);
    }
    if (initialFailures++ < 2) return route.abort("internetdisconnected");
    return reply(route, [first], first.id);
  });
  await page.goto(base);
  const retry = page.getByRole("button", { name: "重试", exact: true });
  await retry.waitFor();
  assert.equal(initialFailures, 2);
  await retry.click();
  const old = page.getByRole("button", { name: first.title });
  await old.waitFor();
  await page.getByRole("button", { name: "加载更多", exact: true }).click();
  const retryPage = page.getByRole("button", { name: "重试加载更多" });
  await retryPage.waitFor();
  assert.equal(await old.isVisible(), true);
  assert.equal(pages, 1);
  await retryPage.click();
  await page.getByRole("button", { name: second.title }).waitFor();
  assert.equal(pages, 2);

  await page.getByLabel("按来源平台筛选").selectOption("douyin");
  await page.getByText("暂无符合条件的文章。").waitFor();
  await page.getByRole("button", { name: "查看全部平台" }).click();
  await old.waitFor();
  expired = true;
  await page.getByRole("button", { name: "刷新" }).click();
  await page.getByText("暂时无法读取信息广场，请稍后重试。").waitFor();
  assert.equal(await old.count(), 0);
  recovered = true;
  await retry.click();
  await page.getByRole("button", { name: fresh.title }).waitFor();
  assert.equal(await old.count(), 0);
});

test("06 listening and labeled plaza demos preserve the real feed", async (t) => {
  const posts = Array.from({ length: 20 }, (_, index) => item(index + 1, {
    platform: "wechat", version: 1, summary_status: "succeeded", summary_preview: "验收摘要",
  }));
  let feedCalls = 0;
  const page = await open(t, (route) => {
    if (new URL(route.request().url()).searchParams.get("listen") !== "true") feedCalls++;
    return reply(route, posts);
  });
  await page.route("**/v1/speech/models/qwen3-tts", (route) =>
    route.fulfill({ json: { default_voice: "Serena", voices: [{ id: "Serena", label: "温柔女声" }] } }));
  await page.goto(base);
  assert.equal(await page.locator("script[src='/demo-samples.js']").count(), 0);
  const filter = page.getByLabel("按来源平台筛选");
  await page.getByRole("button", { name: posts[0].title, exact: true }).waitFor();
  await filter.selectOption("wechat");
  await page.getByRole("button", { name: posts[0].title, exact: true }).waitFor();

  await page.evaluate(() => scrollTo(0, 530));
  const position = await page.evaluate(() => scrollY);
  assert.ok(position > 0);

  await page.getByRole("button", { name: "听模式" }).click();
  await page.locator("#listen-track").getByText(posts[0].title, { exact: true }).waitFor();
  assert.equal(await page.locator("#listen").getByRole("button", { name: "AI 摘要", exact: true }).isVisible(), true);
  await page.locator("#dock").getByRole("button", { name: "企业广场" }).click();
  await page.getByText("演示数据", { exact: true }).waitFor();
  assert.ok(await page.locator(".post").count() > 0);
  await page.getByRole("button", { name: "我的", exact: true }).click();
  await page.getByRole("button", { name: "航运价格周度跟踪" }).click();
  await page.getByRole("heading", { name: "演示文章" }).waitFor();
  await page.getByRole("button", { name: "关闭" }).click();

  await page.getByRole("button", { name: "信息广场" }).click();
  assert.equal(await filter.inputValue(), "wechat");
  assert.ok(Math.abs(await page.evaluate(() => scrollY) - position) <= 2);
  assert.equal(feedCalls, 2);
});

test("09 the information plaza lists original articles directly", async (t) => {
  const article = item(1, { version: 2, summary_status: "succeeded", summary_preview: "已发布摘要" });
  const pending = item(2, { version: 1, summary_status: "unprocessed", summary_stage: "transcribing" });
  const requests = [];
  const page = await open(t, (route) => {
    requests.push(new URL(route.request().url()).pathname);
    return reply(route, [article, pending]);
  });
  await page.goto(base);
  const feed = page.locator("#feed");
  await feed.getByRole("button", { name: article.title, exact: true }).waitFor();
  await feed.getByRole("button", { name: pending.title, exact: true }).waitFor();
  assert.equal(await feed.getByText(article.body_preview, { exact: true }).count(), 2);
  assert.equal(await feed.getByText(article.summary_preview, { exact: true }).count(), 0);
  assert.equal(await feed.getByRole("button", { name: /^(原文章|AI 摘要)$/ }).count(), 0);
  assert.deepEqual(requests, ["/v1/contents"]);
});
