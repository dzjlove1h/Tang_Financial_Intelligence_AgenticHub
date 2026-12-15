// 图文阅读的浏览器用例：覆盖真实数据里不易稳定出现的边界（缩略图失败、权限、过期资源、处理中等）。
// 真实文章的逐篇核对见 reader-live.mjs。
import assert from "node:assert/strict";
import { once } from "node:events";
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

const uuid = (number) => `00000000-0000-4000-8000-${String(number).padStart(12, "0")}`;
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
const ARTICLE = uuid(1);
const media = (n, version = 1, id = ARTICLE) => `/v2/contents/${id}/versions/${version}/media/${uuid(100 + n)}`;
const image = (n, extra = {}) => ({ type: "image", role: "image", media_id: uuid(100 + n), availability: "ready", media_type: "image/png",
  url: media(n), thumbnail_url: `${media(n)}?variant=thumbnail`, width: 1080, height: 720, alt: null, ...extra });
const para = (id, text, extra = {}) => ({ type: "paragraph", id, text, style: "body", marks: [], ...extra });
const cover = (n, extra = {}) => ({ ...image(n), role: "cover", source: "original", repeated_in_body: false, width: 900, height: 382, ...extra });

function detail(fields = {}) {
  return { id: ARTICLE, version: 1, platform: "wechat", title: "图文验收文章", author_name: "验收编辑部",
    published_at: "2026-12-12T09:37:37Z", published_precision: "minute", display_time: "2026-12-12T09:37:37Z",
    source_url: "https://mp.weixin.qq.com/s/a", body_text: "", layout_source: "original", cover: null,
    body_chars: 0, reading_minutes: 0, image_count: 0, video_count: 0, ready_media_count: 0, content_status: "ready", content_blocks: [], ...fields };
}

/**
 * 打开页面并接管接口：list(query) 返回列表；v2(path) 返回详情响应 { status, json }；
 * v1(path) 旧接口；file(path, url) 返回媒体 { status, body, type }。requests 记录全部接口请求。
 */
async function open(t, { list, v2, v1, file } = {}, device = devices["Pixel 7"], theme) {
  const context = await browser.newContext(device);
  t.after(() => context.close());
  if (theme) await context.addInitScript((value) => localStorage.setItem("lingkuan.mobile.appearance.v1", JSON.stringify({ theme: value })), theme);
  const requests = [];
  await context.route(/\/v[12]\/contents/, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname + url.search;
    requests.push(path);
    if (url.pathname === "/v1/contents") return route.fulfill({ json: list ? list(url.searchParams) : { items: [], next_cursor: null } });
    if (url.pathname.includes("/media/")) {
      const answer = file ? await file(path, url) : { status: 200, body: PNG, type: "image/png" };
      return route.fulfill({ status: answer.status, body: answer.body ?? "", contentType: answer.type || "image/png" });
    }
    if (url.pathname.startsWith("/v2/")) {
      const answer = v2 ? await v2(path) : { status: 404, json: { code: "not_found", detail: "Not Found" } };
      return route.fulfill({ status: answer.status ?? 200, json: answer.json });
    }
    const answer = v1 ? await v1(path) : { status: 404, json: { code: "not_found", detail: "Content not found" } };
    return route.fulfill({ status: answer.status ?? 200, json: answer.json });
  });
  await context.route("**/bridge/**", (route) => route.fulfill({ status: 503, json: { code: "deepseek_not_configured" } }));
  const page = await context.newPage();
  page.setDefaultTimeout(6500);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  t.after(() => assert.deepEqual(errors, [], "no uncaught page errors"));
  return { page, requests };
}

const prose = (page) => page.locator("#page-article .prose");
const shape = (page) => prose(page).locator(":scope > *").evaluateAll((nodes) => nodes.map((node) => node.tagName + (node.className ? `.${node.className.split(" ")[0]}` : "")));

test("R1 the feed reads one list page, retries a failed thumbnail once with the original and keeps cover-less rows text-only", async (t) => {
  const row = (n, fields) => ({ id: uuid(n), version: 1, platform: "wechat", title: `封面文章 ${n}`, author_name: "验收", display_time: "2026-12-12T09:00:00Z",
    body_preview: "正文预览", reading_minutes: 0, image_count: 0, video_count: 0, ready_media_count: 0, content_status: "ready", cover: null, ...fields });
  const withCover = (n, extra = {}) => ({ ...cover(n), url: media(n, 1, uuid(n)), thumbnail_url: `${media(n, 1, uuid(n))}?variant=thumbnail`, ...extra });
  const items = [
    row(1, { cover: withCover(1), reading_minutes: 5, image_count: 5 }),
    row(2, { cover: withCover(2) }),
    row(3, { reading_minutes: 24 }),
    row(4, { platform: "xiaohongshu", cover: withCover(4, { source: "gallery", repeated_in_body: true }), image_count: 20 }),
    row(5, { cover: withCover(5, { source: "video_poster" }), video_count: 1 }),
    row(6, { content_status: "missing", body_preview: null }),
  ];
  const { page, requests } = await open(t, {
    list: () => ({ items, next_cursor: null }),
    file: (path) => {
      if (path.includes(uuid(101)) && path.endsWith("?variant=thumbnail")) return { status: 422 };
      if (path.includes(uuid(102))) return { status: 404 };
      return { status: 200, body: PNG };
    },
  });
  await page.goto(base);
  const card = (n) => page.locator(`#feed .item[data-id="${uuid(n)}"]`);
  await card(6).waitFor();
  await page.waitForFunction(([id, src]) => document.querySelector(`#feed .item[data-id="${id}"] .thumb img`)?.getAttribute("src") === src, [uuid(1), media(1, 1, uuid(1))]);
  assert.equal(await card(1).locator(".thumb img").getAttribute("src"), media(1, 1, uuid(1)), "after a thumbnail failure the original is tried once");
  await page.waitForFunction((id) => !document.querySelector(`#feed .item[data-id="${id}"] .thumb`), uuid(2));
  assert.equal(await card(2).evaluate((node) => node.classList.contains("has-cover")), false, "both failed: the row falls back to the text layout");
  assert.equal(await card(3).locator(".thumb").count(), 0, "no cover, no placeholder");
  assert.deepEqual(await card(1).locator(".item-meta span").allInnerTexts(), ["5 图"]);
  assert.deepEqual(await card(3).locator(".item-meta span").allInnerTexts(), []);
  assert.equal(await card(4).locator(".thumb .badge").innerText(), "20 图");
  assert.equal(await card(4).locator(".thumb img").getAttribute("alt"), "图集");
  assert.equal(await card(5).locator(".thumb .badge.play").count(), 1);
  assert.equal(await card(5).locator(".thumb img").getAttribute("alt"), "视频海报");
  assert.equal(await card(6).locator(".item-meta .flag").innerText(), "暂无正文");
  const thumb = card(1).locator(".thumb img");
  assert.equal(await thumb.getAttribute("loading"), "lazy");
  assert.deepEqual(await card(1).locator(".thumb").evaluate((node) => [Math.round(node.getBoundingClientRect().width), Math.round(node.getBoundingClientRect().height)]), [112, 75], "the thumbnail space is reserved");
  assert.deepEqual(requests.filter((path) => /^\/v[12]\/contents\/[^/?]+(?:\/versions\/\d+)?$/.test(path)), [], "no per-row detail requests");
  assert.equal(requests.filter((path) => path.startsWith("/v1/contents?")).length, 1);
});

test("R1a the feed shows time since publication, keeps the reading estimate in details and catches up on return", async (t) => {
  const article = detail({ author_name: "福布斯", published_at: "2026-12-14T09:35:00Z", display_time: "2026-12-14T09:35:00Z",
    collected_at: "2026-12-14T09:41:34Z", reading_minutes: 20, body_chars: 8814, content_blocks: [para("p1", "正文")] });
  const { page, requests } = await open(t, { list: () => ({ items: [article] }), v2: () => ({ json: article }) });
  await page.clock.install({ time: new Date("2026-12-15T08:21:00+08:00") });
  await page.clock.pauseAt(new Date("2026-12-15T08:22:00+08:00"));
  await page.goto(base);
  const card = page.locator("#feed .item");
  assert.equal(await card.locator(".byline time").innerText(), "17:35");
  assert.equal(await card.locator(".item-meta").innerText(), "14 小时前");
  await page.clock.fastForward("13:00");
  assert.equal(await card.locator(".item-age").innerText(), "15 小时前");
  assert.deepEqual(requests, ["/v1/contents?limit=20"]);
  await card.click();
  assert.equal(await page.locator("#page-article .read-facts").innerText(), "预计阅读 20 分钟");
  await page.clock.fastForward("09:00:00");
  await page.goBack();
  await card.waitFor();
  assert.equal(await card.locator(".item-age").innerText(), "1 天前");
  assert.equal(requests.filter((path) => path.startsWith("/v1/contents?")).length, 1);
});

test("R1b the Shanghai day heading rolls over while the age uses elapsed minutes and skips imprecise data", async (t) => {
  const row = (n, time, fields = {}) => detail({ id: uuid(n), published_at: time, display_time: time, ...fields });
  const items = [
    row(1, "2026-12-14T15:59:35Z", { published_precision: "second", reading_minutes: 8 }),
    row(2, "2026-12-14T15:42:00Z", { published_at: null, collected_at: "2026-12-14T15:42:00Z", video_count: 1 }),
    row(3, "2026-12-14T00:00:00+08:00", { published_precision: "day" }),
    row(4, "2026-12-13T16:00:00.000Z", { published_precision: null }),
    row(5, "invalid"),
  ];
  const { page, requests } = await open(t, { list: () => ({ items }) }, { ...devices["Pixel 7"], timezoneId: "America/New_York" });
  await page.clock.install({ time: new Date("2026-12-14T23:57:00+08:00") });
  await page.clock.pauseAt(new Date("2026-12-14T23:59:50+08:00"));
  await page.goto(base);
  const heading = page.locator("#feed .day").first();
  const card = page.locator("#feed .item");
  assert.match(await heading.innerText(), /^今天/);
  assert.equal(await card.first().locator(".byline time").innerText(), "23:59");
  assert.deepEqual(await card.locator(".item-age").allInnerTexts(), ["刚刚"]);
  assert.equal(await card.nth(1).locator(".item-meta").innerText(), "视频");
  await page.clock.fastForward(10_000);
  assert.match(await heading.innerText(), /^昨天/);
  assert.equal(await card.first().locator(".item-age").innerText(), "刚刚");
  await page.clock.fastForward(35_000);
  assert.equal(await card.first().locator(".item-age").innerText(), "1 分钟前");
  assert.deepEqual(requests, ["/v1/contents?limit=20"]);
});

test("R2 the original layout keeps block order, formatting, tables, repeated pictures and paragraph IDs", async (t) => {
  const blocks = [
    para("p1", "导语加粗斜体高亮链接坏链", { marks: [
      { start: 2, end: 4, bold: true }, { start: 4, end: 6, italic: true }, { start: 6, end: 8, highlight: true },
      { start: 8, end: 10, href: "https://example.com/a" }, { start: 10, end: 12, href: "javascript:alert(1)" }] }),
    image(1, { width: 1080, height: 1990 }),
    para("p2", "一级小标题", { style: "heading", level: 1 }),
    para("p3", "同一张图在下面再次出现"),
    image(1, { width: 1080, height: 1990 }),
    ...["公司", "产品", "金额", "期限", "状态", "备注"].map((text, index) => para(`p${4 + index}`, text, { style: "table_cell", table: 1, row: 1, column: index + 1, header: true })),
    ...["微光股份", "圆融1号", "4.08亿元", "24个月", "已逾期", "100%计提损失"].map((text, index) => para(`p${10 + index}`, text, { style: "table_cell", table: 1, row: 2, column: index + 1, header: false })),
    para("p15b", "另起一段", { style: "table_cell", table: 1, row: 2, column: 6, marks: [{ start: 2, end: 4, bold: true }] }),
    para("p16", "第一点", { style: "list_item", ordered: true }), para("p17", "第二点", { style: "list_item", ordered: true }),
    para("p18", "被引用的一段话", { style: "quote" }),
    image(2, { width: 120, height: 40 }),
    para("p19", "小图图注", { style: "caption" }),
    { type: "paragraph", id: "d1", text: "", style: "divider", marks: [] },
    para("p20", "未知样式也能读", { style: "marquee" }),
  ];
  const { page } = await open(t, { v2: () => ({ json: detail({ cover: cover(9), content_blocks: blocks, image_count: 3, reading_minutes: 2, body_chars: 600 }) }) },
    { viewport: { width: 320, height: 640 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 });
  await page.goto(`${base}/#/a/${ARTICLE}`);
  await prose(page).getByText("未知样式也能读").waitFor();
  assert.deepEqual(await shape(page), ["P", "FIGURE.fig", "H2", "P", "FIGURE.fig", "DIV.table-wrap", "OL", "BLOCKQUOTE", "FIGURE.fig", "P.caption", "HR", "P"]);
  const first = prose(page).locator("p").first();
  assert.equal(await first.getAttribute("data-pid"), "p1");
  assert.equal(await first.locator("strong").innerText(), "加粗");
  assert.equal(await first.locator("em").innerText(), "斜体");
  assert.equal(await first.locator("mark").innerText(), "高亮");
  assert.equal(await first.locator("a").count(), 1, "only the http(s) link becomes a link");
  assert.deepEqual([await first.locator("a").getAttribute("href"), await first.locator("a").getAttribute("rel")], ["https://example.com/a", "noopener noreferrer"]);
  assert.deepEqual(await prose(page).locator(".fig").evaluateAll((nodes) => nodes.map((node) => node.dataset.mediaId)), [uuid(101), uuid(101), uuid(102)], "the repeated picture keeps both positions");
  const long = prose(page).locator(".fig img").first();
  assert.deepEqual([await long.getAttribute("width"), await long.getAttribute("height")], ["1080", "1990"]);
  const box = await long.boundingBox();
  assert.ok(Math.abs(box.height / box.width - 1990 / 1080) < 0.02, "a long picture keeps its full ratio, not cropped");
  assert.ok((await prose(page).locator(".fig img").nth(2).boundingBox()).width <= 121, "a small picture is not enlarged");
  assert.equal(await page.locator("#page-article .fig.head").count(), 1, "an independent original cover leads the page");
  assert.equal(await prose(page).locator(`.fig[data-media-id="${uuid(109)}"]`).count(), 0, "the cover is not repeated in the body");
  assert.equal(await prose(page).locator("table thead th").count(), 6);
  assert.equal(await prose(page).locator("table tbody td").count(), 6);
  const note = prose(page).locator("table tbody td").last();
  assert.deepEqual(await note.locator("[data-pid]").allTextContents(), ["100%计提损失", "另起一段"]);
  assert.equal(await note.locator('[data-pid="p15b"] strong').innerText(), "一段");
  const table = await prose(page).locator(".table-wrap").evaluate((node) => ({ scroll: node.scrollWidth > node.clientWidth, doc: document.documentElement.scrollWidth <= innerWidth }));
  assert.deepEqual(table, { scroll: true, doc: true }, "a wide table scrolls inside its own area, the page does not");
  assert.deepEqual(await page.locator("#page-article .read-facts span").allInnerTexts(), ["预计阅读 2 分钟", "3 图"]);
  assert.equal(await page.locator("#page-article .byline time").innerText(), "2026年12月12日 17:37");
});

test("R3 pictures open in a zoomable viewer and the back key only closes it, keeping the reading position", async (t) => {
  const blocks = [para("p1", "开头"), ...Array.from({ length: 30 }, (_, index) => para(`p${index + 2}`, `填充段落 ${index}`)), image(1, { width: 1080, height: 3600 }), image(2)];
  const { page } = await open(t, { v2: () => ({ json: detail({ content_blocks: blocks }) }) });
  await page.goto(`${base}/#/a/${ARTICLE}`);
  const tall = prose(page).locator(".fig-btn").first();
  await tall.scrollIntoViewIfNeeded();
  const y = await page.evaluate(() => window.scrollY);
  await tall.click();
  const viewer = page.locator("#viewer");
  await viewer.locator(".v-img").waitFor();
  assert.equal(await viewer.locator(".v-count").innerText(), "1 / 2");
  const fit = await viewer.locator(".v-img").evaluate((node) => node.getBoundingClientRect().width);
  assert.ok(Math.abs(fit - (await page.evaluate(() => innerWidth))) < 2, "a long picture fills the width and scrolls");
  await viewer.getByRole("button", { name: "放大" }).click();
  assert.ok((await viewer.locator(".v-img").evaluate((node) => node.getBoundingClientRect().width)) > fit * 2, "zoom enlarges the picture");
  await viewer.getByRole("button", { name: "还原" }).click();
  // 触屏设备隐藏左右按钮、靠滑动切换；这里用方向键切换。
  await page.keyboard.press("ArrowRight");
  assert.equal(await viewer.locator(".v-count").innerText(), "2 / 2");
  await page.goBack();
  await page.waitForFunction(() => !document.querySelector("#viewer").open);
  assert.equal(await page.evaluate(() => location.hash), `#/a/${ARTICLE}`, "still on the article");
  assert.ok(Math.abs((await page.evaluate(() => window.scrollY)) - y) < 4, "reading position is unchanged");
});

test("R4 grouped, pure-media, body-text and empty articles each read without guessing", async (t) => {
  await t.test("grouped history puts pictures and videos after the text and merges unarchived runs", async (t) => {
    const blocks = [para("p1", "第一段"), image(1), image(2, { availability: "reference_only", url: null, thumbnail_url: null }),
      image(3, { availability: "reference_only", url: null, thumbnail_url: null }), para("p2", "第二段"),
      { type: "video", role: "player", media_id: uuid(110), availability: "reference_only", media_type: null, url: null }];
    const { page } = await open(t, { v2: () => ({ json: detail({ layout_source: "grouped", content_blocks: blocks, content_status: "partial" }) }) });
    await page.goto(`${base}/#/a/${ARTICLE}`);
    await prose(page).getByText("第二段").waitFor();
    assert.deepEqual(await shape(page), ["P", "P", "DIV.figures-head", "FIGURE.fig", "DIV.media-note", "DIV.figures-head", "DIV.media-note"]);
    assert.deepEqual(await prose(page).locator(".figures-head").allInnerTexts(), ["文章配图 · 3", "视频 · 1"]);
    assert.match(await prose(page).locator(".media-note").first().innerText(), /2 张配图未归档到中台/);
    assert.match(await page.locator("#page-article .read-facts").innerText(), /部分媒体暂不可读/);
  });
  await t.test("a pure picture post and a pure video post are readable", async (t) => {
    const video = { type: "video", role: "video", media_id: uuid(120), availability: "ready", media_type: "video/mp4", url: media(20, 1, uuid(2)), width: 1280, height: 720 };
    // 视频文件请求先挂起，断言播放器属性后再结束，避免假数据触发加载失败把播放器换成提示卡片。
    let release;
    const held = new Promise((resolve) => { release = resolve; });
    t.after(() => release());
    const { page } = await open(t, {
      v2: (path) => ({ json: detail(path.endsWith(uuid(2)) ? { id: uuid(2), content_blocks: [video] } : { content_blocks: [image(1), image(2)] }) }),
      file: async (path) => { if (path.includes(uuid(120))) { await held; return { status: 404 }; } return { status: 200, body: PNG }; },
    });
    await page.goto(`${base}/#/a/${ARTICLE}`);
    await prose(page).locator(".fig img").nth(1).waitFor();
    assert.equal(await prose(page).locator(".state").count(), 0, "pictures alone are content");
    await page.goto(`${base}/#/a/${uuid(2)}`);
    const player = prose(page).locator("video");
    await player.waitFor({ state: "attached" });
    assert.deepEqual(await player.evaluate((node) => [node.controls, node.playsInline, node.autoplay, node.getAttribute("src")]), [true, true, false, media(20, 1, uuid(2))]);
  });
  await t.test("body_text is used only when there are no usable blocks; nothing at all shows the empty state", async (t) => {
    const { page } = await open(t, { v2: (path) => ({ json: path.endsWith(uuid(2))
      ? detail({ id: uuid(2), content_blocks: [], body_text: "", layout_source: "empty", content_status: "missing" })
      : detail({ content_blocks: [], body_text: "正文第一行\n正文第二行", layout_source: "text" }) }) });
    await page.goto(`${base}/#/a/${ARTICLE}`);
    await prose(page).getByText("正文第二行").waitFor();
    assert.deepEqual(await prose(page).locator("p").evaluateAll((nodes) => nodes.map((node) => node.dataset.pid)), ["p1", "p2"]);
    await page.goto(`${base}/#/a/${uuid(2)}`);
    await prose(page).getByText("暂无可展示的正文").waitFor();
    assert.equal(await prose(page).getByRole("link", { name: "去公众号阅读原文" }).count(), 1);
  });
});

test("R5 media states: video reference, processing, unavailable and an expired picture that comes back on retry", async (t) => {
  let fails = true;
  let reads = 0;
  const blocks = [
    para("p1", "开头"),
    { type: "video", role: "player", media_id: uuid(110), availability: "reference_only", media_type: null, url: null },
    image(2, { availability: "pending", url: null, thumbnail_url: null }),
    image(3, { availability: "unavailable", url: null, thumbnail_url: null }),
    image(4),
  ];
  const { page } = await open(t, {
    v2: () => { reads += 1; return { json: detail({ content_blocks: blocks }) }; },
    file: (path) => (path.includes(uuid(104)) && fails ? { status: 404 } : { status: 200, body: PNG }),
  });
  await page.goto(`${base}/#/a/${ARTICLE}`);
  const notes = prose(page).locator(".media-note");
  await notes.filter({ hasText: "图片加载失败" }).waitFor();
  assert.match(await notes.nth(0).innerText(), /视频在公众号原文中/);
  assert.equal(await notes.nth(0).getByRole("link", { name: "去公众号观看" }).count(), 1);
  assert.match(await notes.nth(1).innerText(), /这张图处理中/);
  assert.match(await notes.nth(2).innerText(), /这张图暂不可用/);
  fails = false;
  await notes.filter({ hasText: "图片加载失败" }).getByRole("button", { name: "重试" }).click();
  await prose(page).locator(`.fig[data-media-id="${uuid(104)}"] img`).waitFor();
  assert.equal(reads, 1, "retrying one picture does not reload the article");
  await notes.filter({ hasText: "这张图暂不可用" }).getByRole("button", { name: "重试" }).click();
  await page.waitForFunction(() => document.querySelector("#page-article .prose"));
  await prose(page).getByText("开头").waitFor();
  assert.equal(reads, 2, "an unavailable item reloads the article to pick up new availability");

  await t.test("without a safe original link there is no jump button", async (t) => {
    const { page } = await open(t, { v2: () => ({ json: detail({ source_url: "javascript:alert(1)", content_blocks: [para("p1", "开头"), blocks[1]] }) }) });
    await page.goto(`${base}/#/a/${ARTICLE}`);
    await prose(page).locator(".media-note").waitFor();
    assert.equal(await prose(page).locator(".media-note button, .media-note a").count(), 0);
    assert.equal(await page.locator("#page-article a[href]").count(), 0);
    assert.match(await prose(page).locator(".media-note").innerText(), /原文链接暂缺/);
  });
});

test("WeChat labels the preview boundary without dropping the saved continuation", async (t) => {
  const { page } = await open(t, {
    v2: () => ({ json: detail({ content_status: "partial", source_preview: { visible_chars: 2, retained_chars: 5 },
      content_blocks: [para("p1", "前文"), image(1), para("p2", "已有文字。")] }) }),
  });
  await page.goto(`${base}/#/a/${ARTICLE}`);
  await prose(page).locator(".fig.loaded img").waitFor();
  assert.match(await page.locator("#page-article .read-facts").innerText(), /原文网页仅展示前 2 字，后文沿用已保存的文字/);
  assert.deepEqual(await shape(page), ["P", "FIGURE.fig", "P"]);
  assert.match(await prose(page).innerText(), /已有文字。/);
});

test("WeChat keeps reconstructed positions, labels inferences and does not repeat the cover", async (t) => {
  const { page } = await open(t, {
    v2: () => ({ json: detail({
      layout_source: "reconstructed", content_status: "partial",
      source_preview: { visible_chars: 2, retained_chars: 9, manifest_slots: 4, reconstructed_slots: 3, unplaced_slots: 0 },
      cover: { ...image(1), source: "original", repeated_in_body: true },
      content_blocks: [image(1), para("p1", "前文"), image(2), para("p2", "图源：摄影者", {style:"caption"}),
        image(3), para("p3", "后文"), image(2)],
    }) }),
  });
  await page.goto(`${base}/#/a/${ARTICLE}`);
  await prose(page).locator(".fig.loaded img").nth(3).waitFor();
  const facts = await page.locator("#page-article .read-facts").innerText();
  assert.match(facts, /3 处配图位置根据图注和版式推定/);
  assert.doesNotMatch(facts, /尚未定位/);
  assert.equal(await page.locator("#page-article .article .fig").count(), 4);
  assert.deepEqual(await shape(page), ["FIGURE.fig", "P", "FIGURE.fig", "P.caption", "FIGURE.fig", "P", "FIGURE.fig"]);
});

test("WeChat keeps a repeated texture behind its own paragraphs and respects image display widths", async (t) => {
  const url = "https://example.org/report";
  const blocks = [
    image(1, { purpose: "background", background_chars: 3 + url.length }),
    image(2, { width: 430, height: 430, purpose: "qr", display_width: 161 }),
    para("p1", "文 🌍 " + url), image(1, { purpose: "background", background_chars: 0 }), para("p2","图"),
    para("p3","下文"), image(3, { display_width: "12px", purpose: "background", background_chars: -1 }),
  ];
  const { page } = await open(t, { v2: () => ({ json: detail({content_blocks: blocks}) }) });
  await page.goto(`${base}/#/a/${ARTICLE}`);
  const panel = prose(page).locator(".texture-panel");
  await panel.locator("button img").waitFor();
  assert.equal(await panel.locator("[data-texture]").count(),2);
  assert.equal(await panel.locator("button img").evaluate((img) => img.clientWidth),161);
  assert.equal(await panel.locator("p").count(),2);
  assert.equal(await panel.locator("a").innerText(), "查看原文");
  assert.doesNotMatch(await panel.innerText(),/下文/);
  assert.equal(await prose(page).locator(".fig[data-texture]").count(),2);
  assert.equal(await panel.locator("[data-texture]").first().evaluate((fig) => fig.clientHeight === fig.parentElement.clientHeight), true);
});

test("WeChat keeps the video poster in place and retries only the interrupted body picture", async (t) => {
  let attempts = 0;
  const player = { type: "video", role: "player", media_id: uuid(110), availability: "reference_only",
    poster_media_id: uuid(103), poster_url: media(3), media_type: null, url: null };
  const blocks = [
    para("p1", "开头", { style: "heading", level: 5 }), image(1, { purpose: "background" }),
    para("credit", "图片来源：署名"), player,
    para("p2", "后文"), { ...player, media_id: uuid(111), poster_url: media(3, 2) },
  ];
  const { page, requests } = await open(t, {
    v2: () => ({ json: detail({ cover: cover(9, { source: "share" }), content_blocks: blocks, content_status: "partial" }) }),
    file: (path) => path === media(1) && ++attempts === 1 ? { status: 503 } : { status: 200, body: PNG },
  });
  await page.goto(`${base}/#/a/${ARTICLE}`);
  await prose(page).locator(".fig.loaded img").waitFor();
  const poster = prose(page).locator(".video-preview img");
  await poster.scrollIntoViewIfNeeded();
  await poster.evaluate((img) => img.decode());
  assert.equal(await poster.getAttribute("src"), media(3));
  assert.deepEqual(await shape(page), ["H6", "FIGURE.fig", "P.caption", "FIGURE.video-preview", "P", "DIV.media-note"]);
  assert.equal(await prose(page).locator(".source-background img").count(), 1);
  assert.equal(attempts, 2);
  assert.equal(requests.filter((path) => path === `/v2/contents/${ARTICLE}`).length, 1);
  assert.equal(requests.includes(media(3, 2)), false);
  assert.equal(requests.includes(media(9)), false, "a share picture belongs in the feed");
});

test("R6 permission, missing content and missing versions are explained; only a deployment without v2 falls back to v1", async (t) => {
  await t.test("content not found or not visible", async (t) => {
    const { page, requests } = await open(t, { v2: () => ({ status: 404, json: { code: "not_found", detail: "Content not found" } }) });
    await page.goto(`${base}/#/a/${ARTICLE}`);
    await page.getByText("这篇内容不存在或无权查看").waitFor();
    assert.equal(requests.filter((path) => path.startsWith("/v1/contents/")).length, 0, "no v1 fallback for a real 404");
  });
  await t.test("expired credentials", async (t) => {
    const { page } = await open(t, { v2: () => ({ status: 401, json: { code: "unauthorized" } }) });
    await page.goto(`${base}/#/a/${ARTICLE}`);
    await page.getByText("访问凭据已失效，请刷新页面后重试").waitFor();
  });
  await t.test("a fixed version that no longer exists offers the current one", async (t) => {
    const { page, requests } = await open(t, { v2: (path) => (path.endsWith("/versions/2")
      ? { status: 404, json: { code: "not_found", detail: "Content not found" } }
      : { json: detail({ version: 3, content_blocks: [para("p1", "当前版本正文")] }) }) });
    await page.goto(`${base}/#/a/${ARTICLE}/v/2`);
    await page.getByText("这个版本不存在").waitFor();
    await page.getByRole("button", { name: "查看当前版本" }).click();
    await prose(page).getByText("当前版本正文").waitFor();
    assert.deepEqual(requests.filter((path) => path.startsWith("/v2/")), [`/v2/contents/${ARTICLE}/versions/2`, `/v2/contents/${ARTICLE}`]);
  });
  await t.test("an old deployment without the v2 route reads v1", async (t) => {
    const { page } = await open(t, {
      v2: () => ({ status: 404, json: { code: "not_found", detail: "Not Found" } }),
      v1: () => ({ json: { id: ARTICLE, version: 1, platform: "wechat", title: "旧接口文章", source_url: "https://mp.weixin.qq.com/s/old", paragraphs: [{ text: "旧接口正文" }], images: [] } }),
    });
    await page.goto(`${base}/#/a/${ARTICLE}`);
    await prose(page).getByText("旧接口正文").waitFor();
    assert.equal(await page.locator(".source-line a").getAttribute("href"), "https://mp.weixin.qq.com/s/old");
  });
});

test("R8 original links open the exact platform post and clear when another version has no URL", async (t) => {
  const cases = [
    ["x", "https://x.com/finance/status/1234567890123456789"],
    ["wechat", "http://mp.weixin.qq.com/s?__biz=abc%3D&mid=10&idx=1&sn=xyz#rd"],
    ["douyin", "https://www.douyin.com/video/7654321098765432109"],
    ["xiaohongshu", "https://www.xiaohongshu.com/explore/0123456789abcdef01234567"],
  ];
  for (const [platform, source_url] of cases) {
    await t.test(platform, async (t) => {
      const target = source_url.replace(/^http:/, "https:");
      const item = detail({ platform, source_url, version: 3, reading_minutes: 2,
        content_blocks: platform === "xiaohongshu" ? [image(1, { url: media(1, 3) })] : [para("p1", "阅读正文")] });
      const { page, requests } = await open(t, {
        list: () => ({ items: [item], next_cursor: null }),
        v2: (path) => ({ json: path.endsWith("/versions/2")
          ? detail({ platform, version: 2, source_url: null, body_text: "旧版没有原文链接" }) : item }),
      });
      await page.context().route(/^https:/, (route) => route.fulfill({ contentType: "text/plain", body: "Original" }));
      await page.goto(base);
      const feedLink = page.locator("#feed a.source-link");
      await feedLink.waitFor();
      assert.equal(await feedLink.getAttribute("href"), target);
      assert.equal(await page.locator("#feed button a").count(), 0);
      assert.equal(requests.length, 1, "the list contains the original link without loading any detail");
      async function checkTarget(link) {
        const popup = page.waitForEvent("popup");
        await link.click();
        const opened = await popup;
        await opened.waitForLoadState("domcontentloaded");
        assert.equal(opened.url(), target);
        assert.equal(await opened.locator("body").innerText(), "Original");
        assert.equal(await opened.evaluate(() => window.opener), null);
        await opened.close();
      }
      await checkTarget(feedLink);
      await page.locator("#feed .item").click();
      const top = page.locator("#page-article .byline a, #page-article .note-meta a");
      await top.waitFor();
      assert.equal(await page.locator("#page-article").getByText("预计阅读 2 分钟", { exact: true }).count(), 1);
      for (const link of [top, page.locator(".source-line a"), page.locator(".fab-bar a")]) {
        assert.equal(await link.getAttribute("href"), target);
        assert.equal(await link.getAttribute("target"), "_blank");
        assert.equal(await link.getAttribute("rel"), "noopener noreferrer");
      }
      await checkTarget(top);
      await page.goto(`${base}/#/a/${ARTICLE}/v/2`);
      await prose(page).getByText("旧版没有原文链接").waitFor();
      assert.equal(await page.locator("#page-article a[href]").count(), 0, "never reuse the current version's source");
      assert.equal(await page.locator(".fab-bar [aria-label='暂无原文链接']").isDisabled(), true);
    });
  }
});

test("R8a X 的长网址在正文显示为查看原文，标题和预览不露截断地址，平台入口仍指向原帖", async (t) => {
  const sentence = "这是一条带站外报道链接的消息，正文和网址在同一段。";
  const url = "https://news.example.org/articles/" + encodeURIComponent("一段很长的中文新闻标题") + "?from=x&ref=a%2Bb#story";
  const body = sentence + " " + url;
  const source = "https://x.com/news/status/123";
  const item = detail({ platform: "x", title: body.slice(0, 100), body_preview: body.slice(0, 120),
    source_url: source, body_text: body, content_blocks: [para("p1", body)] });
  const { page } = await open(t, { list: () => ({ items: [item] }), v2: () => ({ json: item }) },
    { viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true });
  await page.context().route("https://news.example.org/**", route => route.fulfill({ body: "Original", contentType: "text/plain" }));
  await page.goto(base);
  const card = page.locator("#feed .item");
  assert.equal(await card.locator("h3").innerText(), sentence);
  assert.doesNotMatch(await card.innerText(), /https?:|%[A-F0-9]{2}/);
  await card.click();
  const link = prose(page).getByRole("link", { name: "查看原文", exact: true });
  await link.waitFor();
  assert.equal(await page.locator("#page-article h1").innerText(), sentence);
  assert.equal(await prose(page).locator('[data-pid="p1"]').textContent(), sentence + " 查看原文");
  assert.equal(await link.getAttribute("href"), url);
  assert.equal(await link.getAttribute("rel"), "noopener noreferrer");
  for (const selector of [".byline a", ".source-line a", ".fab-bar a"]) {
    assert.equal(await page.locator("#page-article " + selector).getAttribute("href"), source);
  }
  for (const width of [375, 1280]) {
    await page.setViewportSize({ width, height: 812 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.ok((await link.boundingBox()).width < 130);
  }
  const popup = page.waitForEvent("popup");
  await link.focus();
  await page.keyboard.press("Enter");
  const opened = await popup;
  await opened.waitForLoadState("domcontentloaded");
  assert.equal(opened.url(), url);
  assert.equal(await opened.evaluate(() => window.opener), null);
  await opened.close();
});

test("R8d 所有平台的标题和预览都清理网址，正文保留括号和完整目标", async (t) => {
  const link = "https://example.org/paper?lang=zh&v=2#intro";
  const body = `项目主页（${link}），这里有介绍。`;
  const items = ["wechat", "x", "douyin", "xiaohongshu"].map((platform, i) => detail({
    id: uuid(i + 1), platform, title: "新项目 (" + link + ")", body_preview: body + " " + link.slice(0, 25),
    body_text: body, content_blocks: [para("p1", body)],
  }));
  const { page } = await open(t, { list: () => ({ items }), v2: () => ({ json: items[0] }) });
  await page.goto(base);
  const cards = page.locator("#feed .item");
  await cards.nth(3).waitFor();
  assert.deepEqual(await cards.locator("h3").allTextContents(), items.map(() => "新项目"));
  assert.deepEqual(await cards.locator(".item-text p").allTextContents(), items.map(() => "项目主页，这里有介绍。"));
  await cards.first().click();
  const p = prose(page).locator("p");
  assert.equal(await p.textContent(), "项目主页（查看原文），这里有介绍。");
  assert.equal(await p.locator("a").getAttribute("href"), link);
  assert.equal(await page.locator("#page-article h1").innerText(), "新项目");
});

test("R8b 正文网址保留标点、命名链接和跨段选区，网址前后的私人划线和同事笔记不移位", async (t) => {
  const url = "https://news.example.org/report?q=1%202#part";
  const prefix = "📊详见：";
  const suffix = "，后续数据见附表。";
  const body = prefix + url + suffix;
  const start = Array.from(prefix).length;
  const end = start + url.length;
  const blocks = [
    para("p1", body, { marks: [{ start: end + 1, end: end + 5, bold: true }, { start: end + 6, end: end + 8, href: "https://example.org/table" }] }),
    para("p2", url, { marks: [{ start: 0, end: url.length, href: url }] }),
    para("p3", "结尾"),
    para("p4", "javascript:alert(1) https://name@example.org/ https://[invalid"),
  ];
  const { page } = await open(t, { v2: () => ({ json: detail({ content_blocks: blocks }) }) });
  await page.goto(`${base}/#/a/${ARTICLE}`);
  const root = prose(page);
  await root.waitFor();
  assert.deepEqual(await root.locator("a").allTextContents(), ["查看原文", "附表", "查看原文"]);
  assert.equal(await root.locator("p").first().textContent(), prefix + "查看原文" + suffix);
  const result = await root.evaluate(async (root, { blocks, start, end }) => {
    const { capture, paint } = await import("/mobile/selection.mjs");
    const source = new Map(blocks.map(p => [p.id, p.text]));
    const [first,, third] = root.querySelectorAll("p");
    const select = (a, i, b, j) => {
      const s = getSelection();
      s.setBaseAndExtent(a, i, b, j);
      const ranges = capture(root, source);
      s.removeAllRanges();
      return ranges.map(r => [r.paragraph_id, r.start, r.end, r.selected_text]);
    };
    const span = select(first.firstChild, 2, third.firstChild, 1);
    const label = first.querySelector("a").firstChild;
    const inside = select(label, 1, label, 3);
    const mark = (id, start, end, peer = false) => ({ id, public: peer, status: "resolved", color: "yellow",
      ranges: [{ paragraph_id: "p1", start, end }] });
    const marks = [mark("before", 0, 1), mark("across", start + 3, end + 3, true), mark("after", end + 1, end + 5)];
    paint(root, source, marks);
    paint(root, source, marks);
    const ink = key => [...first.querySelectorAll(key)].map(s => s.textContent).join("");
    const own = ink('[data-marks="before"]') + ink('[data-marks="after"]');
    const peer = ink("[data-public]");
    const after = select(first.querySelector("strong"), 0, first.querySelector("strong"), first.querySelector("strong").childNodes.length);
    paint(root, source, []);
    return { span, inside, own, peer, after, text: first.textContent, href: first.querySelector("a").href };
  }, { blocks, start, end });
  assert.deepEqual(result.span, [["p1", 1, Array.from(body).length, body.slice(2)], ["p2", 0, url.length, url], ["p3", 0, 1, "结"]]);
  assert.deepEqual(result.inside, [["p1", start, end, url]]);
  assert.equal(result.own, "📊后续数据");
  assert.equal(result.peer, "查看原文，后续");
  assert.deepEqual(result.after, [["p1", end + 1, end + 5, "后续数据"]]);
  assert.equal(result.text, prefix + "查看原文" + suffix);
  assert.equal(result.href, url);
});

test("R8c 旧版纯文本的首段去重和历史划线展开均保留完整链接", async (t) => {
  const heading = "这篇旧版文章的标题取自正文第一句。";
  const url = "https://example.org/" + "x".repeat(105);
  const body = heading + " " + url;
  const item = detail({ platform: "x", title: body.slice(0, 100), body_text: body, source_url: null });
  const { page } = await open(t, { v2: () => ({ json: item }) });
  await page.addInitScript(() => {
    globalThis.privateReader = { toolbar() {}, prepare() {}, open() {} };
  });
  await page.goto(`${base}/#/a/${ARTICLE}`);
  const p = prose(page).locator('[data-pid="p1"]');
  assert.equal(await p.innerText(), "查看原文");
  assert.equal(await p.locator("a").getAttribute("href"), url);
  assert.equal(await page.locator(".fab-bar [aria-label='暂无原文链接']").isDisabled(), true);
  const selected = await p.evaluate(async (p, body) => {
    const { capture, paint } = await import("/mobile/selection.mjs");
    const blocks = new Map([["p1", body]]);
    const root = p.closest(".prose");
    const selection = getSelection();
    selection.selectAllChildren(p);
    const [segment] = capture(root, blocks);
    selection.removeAllRanges();
    paint(root, blocks, [{ id: "history", status: "resolved", color: "pink", ranges: [{ paragraph_id: "p1", start: 0, end: 2 }] }]);
    return segment;
  }, body);
  assert.deepEqual(selected, { paragraph_id: "p1", selected_text: url, start: heading.length + 1, end: body.length });
  assert.equal(await p.locator(".k-ink").innerText(), "这篇");
  assert.equal(await p.textContent(), heading + " 查看原文");
  assert.equal(await p.locator("a").getAttribute("href"), url);
});

test("R7 phone and desktop widths in light and dark themes keep the page inside the viewport", async (t) => {
  const blocks = [para("p1", "正文段落"), image(1), ...["甲", "乙", "丙"].map((text, index) => para(`p${index + 2}`, text, { style: "table_cell", table: 1, row: 1, column: index + 1, header: true }))];
  for (const [label, device] of [["phone", devices["iPhone 13"]], ["desktop", { viewport: { width: 1280, height: 900 } }]]) {
    for (const theme of ["light", "dark"]) {
      await t.test(`${label} ${theme}`, async (t) => {
        const { page } = await open(t, { v2: () => ({ json: detail({ content_blocks: blocks, cover: cover(9) }) }) }, device, theme);
        await page.goto(`${base}/#/a/${ARTICLE}`);
        await prose(page).locator("table").waitFor();
        const layout = await page.evaluate(() => ({
          theme: document.documentElement.dataset.theme,
          fits: document.documentElement.scrollWidth <= innerWidth,
          frame: Math.round(document.querySelector("#app").getBoundingClientRect().width),
          text: getComputedStyle(document.querySelector(".prose p")).color,
          paper: getComputedStyle(document.querySelector(".reader")).backgroundColor,
        }));
        assert.equal(layout.theme, theme);
        assert.ok(layout.fits, "no horizontal overflow");
        assert.equal(layout.frame, label === "desktop" ? 720 : 390, "desktop widens the reading column");
        assert.notEqual(layout.text, layout.paper);
      });
    }
  }
});
