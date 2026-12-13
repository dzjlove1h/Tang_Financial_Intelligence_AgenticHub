// 小红书图集阅读的浏览器用例：用固定样例覆盖真实数据里不易稳定出现的情况
// （单图、未归档图、加载失败、版本记忆、混合视频等）。真实帖子的逐项验收见 xhs-live.mjs。
import assert from "node:assert/strict";
import { once } from "node:events";
import { createRequire } from "node:module";
import { after, before, test } from "node:test";
import { crc32, deflateSync } from "node:zlib";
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

// 生成指定尺寸的纯色 PNG，让舞台比例和 contain 排版按真实像素计算。
function png(width, height) {
  const chunk = (type, data) => {
    const body = Buffer.concat([Buffer.from(type), data]);
    const size = Buffer.alloc(4);
    size.writeUInt32BE(data.length);
    const sum = Buffer.alloc(4);
    sum.writeUInt32BE(crc32(body));
    return Buffer.concat([size, body, sum]);
  };
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header[8] = 8;
  header[9] = 2;
  const row = Buffer.alloc(1 + width * 3, 0xdd);
  row[0] = 0;
  const raw = Buffer.concat(Array.from({ length: height }, () => row));
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", header), chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
}
const TALL = png(60, 100);  // 3:5，与真实小红书 1080×1800 同比例

const uuid = (number) => `00000000-0000-4000-8000-${String(number).padStart(12, "0")}`;
const NOTE = uuid(1);
const media = (n, version = 1, id = NOTE) => `/v2/contents/${id}/versions/${version}/media/${uuid(100 + n)}`;
const shot = (n, extra = {}, version = 1) => ({ type: "image", role: "image", media_id: uuid(100 + n), availability: "ready", media_type: "image/png",
  url: media(n, version), thumbnail_url: `${media(n, version)}?variant=thumbnail`, width: null, height: null, alt: null, ...extra });
const para = (id, text) => ({ type: "paragraph", id, text, style: "body", marks: [] });

function note(count, fields = {}, version = 1) {
  const blocks = Array.from({ length: count }, (_, index) => shot(index + 1, {}, version));
  return { id: NOTE, version, platform: "xiaohongshu", title: "图集验收笔记", author_name: "验收作者",
    published_at: null, published_precision: null, display_time: "2026-12-09T08:55:36Z", source_url: "https://www.xiaohongshu.com/explore/abc",
    body_text: "", layout_source: "grouped", cover: count ? { ...shot(1, {}, version), source: "gallery", repeated_in_body: true } : null,
    body_chars: 0, reading_minutes: 0, image_count: count, video_count: 0, ready_media_count: count, content_status: "ready", content_blocks: blocks, ...fields };
}

/** 打开页面并接管接口：detail(path) 返回详情；file(path) 返回媒体 { status, body }；mediaRequests 记录原图请求。 */
async function open(t, { detail, file } = {}, device = devices["Pixel 7"]) {
  const context = await browser.newContext(device);
  t.after(() => context.close());
  const mediaRequests = [];
  await context.route(/\/v[12]\/contents/, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname + url.search;
    if (url.pathname === "/v1/contents") return route.fulfill({ json: { items: [], next_cursor: null } });
    if (url.pathname.includes("/media/")) {
      if (!url.search) mediaRequests.push(url.pathname);
      const answer = file ? await file(path) : { status: 200, body: TALL };
      return route.fulfill({ status: answer.status, body: answer.body ?? "", contentType: "image/png" });
    }
    const answer = detail ? await detail(path) : { status: 404, json: { code: "not_found", detail: "Content not found" } };
    return route.fulfill({ status: answer.status ?? 200, json: answer.json });
  });
  await context.route("**/bridge/**", (route) => route.fulfill({ status: 503, json: { code: "deepseek_not_configured" } }));
  const page = await context.newPage();
  page.setDefaultTimeout(6500);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  t.after(() => assert.deepEqual(errors, [], "no uncaught page errors"));
  return { page, context, mediaRequests };
}

const state = (page) => page.evaluate(() => {
  const viewport = document.querySelector(".g-viewport")?.getBoundingClientRect();
  const slides = [...document.querySelectorAll(".g-slide")];
  return {
    count: document.querySelector(".g-count")?.textContent ?? null,
    visible: viewport ? slides.findIndex((slide) => Math.abs(slide.getBoundingClientRect().left - viewport.left) < 1) : -1,
    dot: [...document.querySelectorAll(".g-dots i")].findIndex((dot) => dot.classList.contains("on")),
    viewer: document.querySelector("#viewer").open,
    viewerCount: document.querySelector(".v-count")?.textContent ?? "",
  };
});
const settle = (page) => page.waitForFunction(() => {
  const viewport = document.querySelector(".g-viewport").getBoundingClientRect();
  return !document.querySelector(".g-track").getAnimations().length
    && [...document.querySelectorAll(".g-slide")].some((slide) => Math.abs(slide.getBoundingClientRect().left - viewport.left) < 0.5);
});
async function swipe(page, cdp, from, to) {
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: from[0], y: from[1] }] });
  for (let step = 1; step <= 8; step++) {
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: from[0] + ((to[0] - from[0]) * step) / 8, y: from[1] + ((to[1] - from[1]) * step) / 8 }] });
    await page.waitForTimeout(16);
  }
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
}
const loaded = (page) => page.locator(".g-slide[data-state=loaded]").first().waitFor();

test("G1 a picture-only note opens as a gallery: no repeated cover, no missing-text notice, neighbours preloaded, dots capped at 7", async (t) => {
  const { page, mediaRequests } = await open(t, { detail: () => ({ json: note(20) }) });
  await page.goto(`${base}/#/a/${NOTE}`);
  await loaded(page);
  await page.waitForFunction(() => document.querySelectorAll(".g-slide[data-state=loaded]").length === 2);
  assert.ok(await page.evaluate(() => document.querySelector("#page-article").classList.contains("xhs-note")));
  assert.equal(await page.locator("#page-article .fig, #page-article .prose img").count(), 0, "pictures are not stacked or repeated as a cover");
  assert.doesNotMatch(await page.locator("#page-article .article").innerText(), /暂无/);
  assert.deepEqual(await state(page), { count: "1/20", visible: 0, dot: 0, viewer: false, viewerCount: "" });
  assert.deepEqual([...mediaRequests].sort(), [media(1), media(2)], "only the current picture and its neighbour load first");
  const shown = await page.evaluate(() => [...document.querySelectorAll(".g-dots i")].filter((dot) => Number(dot.style.getPropertyValue("--s")) > 0).length);
  assert.equal(shown, 7);
  // 宽高为空时按首张实际像素定舞台比例：3:5，图片 contain 不裁剪。
  const geometry = await page.evaluate(() => {
    const stage = document.querySelector(".g-stage").getBoundingClientRect();
    const image = document.querySelector(".g-slide .g-img");
    return { ratio: document.querySelector(".g-stage").style.getPropertyValue("--g-ratio"), width: stage.width, frame: document.querySelector(".app").clientWidth,
      fit: getComputedStyle(image).objectFit, natural: [image.naturalWidth, image.naturalHeight] };
  });
  assert.equal(geometry.ratio, "1.667");
  assert.equal(geometry.width, geometry.frame, "the stage spans the reading column");
  assert.equal(geometry.fit, "contain");
  assert.deepEqual(geometry.natural, [60, 100]);
  assert.equal(await page.locator(".topbar .who").innerText().then((text) => text.replace(/\s+/g, " ")), "验 验收作者 红");
  assert.equal(await page.locator(".note-meta time").count(), 1);
  assert.equal(await page.locator(".ai-entry").count(), 1);
});

test("G2 desktop: arrows, mouse drag, arrow keys and trackpad page without autoplay; edges disable the arrows", async (t) => {
  const { page } = await open(t, { detail: () => ({ json: note(4) }) }, { viewport: { width: 1280, height: 900 } });
  await page.goto(`${base}/#/a/${NOTE}`);
  await loaded(page);
  assert.equal(await page.locator(".g-prev").isDisabled(), true);
  assert.equal(await page.locator(".g-next").isVisible(), true);
  await page.locator(".g-next").click();
  await settle(page);
  assert.equal((await state(page)).count, "2/4");
  await page.waitForTimeout(1200);
  assert.equal((await state(page)).count, "2/4", "no autoplay");
  const box = await page.locator(".g-viewport").boundingBox();
  const y = box.y + box.height / 2;
  await page.mouse.move(box.x + box.width * 0.7, y);
  await page.mouse.down();
  for (let step = 1; step <= 10; step++) await page.mouse.move(box.x + box.width * (0.7 - 0.04 * step), y, { steps: 2 });
  await page.mouse.up();
  await settle(page);
  assert.deepEqual(await state(page), { count: "3/4", visible: 2, dot: 2, viewer: false, viewerCount: "" }, "a mouse drag pages without opening the viewer");
  await page.keyboard.press("ArrowRight");
  await settle(page);
  assert.equal((await state(page)).count, "4/4");
  assert.equal(await page.locator(".g-next").isDisabled(), true, "the next arrow is gone on the last picture");
  await page.keyboard.press("ArrowRight");
  await page.waitForTimeout(200);
  assert.equal((await state(page)).count, "4/4", "no wrap-around");
  await page.mouse.move(box.x + box.width / 2, y);
  await page.mouse.wheel(-120, 0);
  await settle(page);
  assert.equal((await state(page)).count, "3/4", "a horizontal trackpad swipe pages once");
  await page.keyboard.press("ArrowLeft");
  await settle(page);
  assert.equal((await state(page)).count, "2/4");
});

test("G3 touch: swipes follow the finger, vertical swipes scroll the page, a tap opens the viewer and closing returns to its picture", async (t) => {
  const { page, context } = await open(t, { detail: () => ({ json: note(6, { body_text: "第一段描述。\n第二段描述。", body_chars: 12,
    content_blocks: [para("p1", "第一段描述。"), para("p2", "第二段描述。"), ...note(6).content_blocks] }) }) });
  await page.goto(`${base}/#/a/${NOTE}`);
  await loaded(page);
  const cdp = await context.newCDPSession(page);
  const box = await page.locator(".g-viewport").boundingBox();
  const y = box.y + box.height / 2;
  const left = [box.x + box.width * 0.8, y];
  const right = [box.x + box.width * 0.2, y];
  await swipe(page, cdp, left, right);
  await settle(page);
  await swipe(page, cdp, left, right);
  await settle(page);
  assert.deepEqual(await state(page), { count: "3/6", visible: 2, dot: 2, viewer: false, viewerCount: "" });
  await swipe(page, cdp, right, left);
  await settle(page);
  assert.equal((await state(page)).count, "2/6");
  await swipe(page, cdp, [box.x + box.width / 2, y + 140], [box.x + box.width / 2, y - 140]);
  await page.waitForTimeout(400);
  assert.ok(await page.evaluate(() => scrollY) > 100, "a vertical swipe scrolls the article");
  assert.equal((await state(page)).count, "2/6", "and does not page");
  assert.deepEqual(await page.locator(".note-info .prose p").allInnerTexts(), ["第一段描述。", "第二段描述。"], "the description sits under the pictures");
  await page.evaluate(() => scrollTo(0, 0));
  await page.locator(".g-viewport").tap();
  await page.locator("#viewer[open]").waitFor();
  assert.equal((await state(page)).viewerCount, "2 / 6");
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await page.locator(".v-close").click();
  await page.waitForFunction(() => document.querySelector(".g-count").textContent === "4/6").catch(() => {});
  assert.deepEqual(await state(page), { count: "4/6", visible: 3, dot: 3, viewer: false, viewerCount: "4 / 6" });
  await page.locator(".g-viewport").tap();
  await page.locator("#viewer[open]").waitFor();
  await page.keyboard.press("ArrowLeft");
  await page.goBack();
  // dialog 的 close 事件异步派发，等图集按查看器停留的那张同步完成。
  await page.waitForFunction(() => !document.querySelector("#viewer").open && document.querySelector(".g-count").textContent === "3/6").catch(() => {});
  assert.equal((await state(page)).count, "3/6", "the back key closes the viewer on the picture it showed");
  assert.equal(await page.evaluate(() => location.hash), `#/a/${NOTE}`);
});

test("G4 a single picture hides the counter, dots and arrows and still opens the viewer", async (t) => {
  const { page } = await open(t, { detail: () => ({ json: note(1) }) }, { viewport: { width: 1280, height: 900 } });
  await page.goto(`${base}/#/a/${NOTE}`);
  await loaded(page);
  assert.equal(await page.locator(".g-count, .g-dots, .g-nav").count(), 0);
  await page.locator(".g-viewport").click();
  await page.locator("#viewer[open]").waitFor();
  assert.equal(await page.locator(".v-count").innerText(), "");
  assert.equal(await page.locator(".v-next").isVisible(), false);
});

test("G5 unarchived and failed pictures keep their place; a failed one retries alone while paging continues", async (t) => {
  let fail = true;
  const blocks = [shot(1), shot(2, { availability: "reference_only", url: null, thumbnail_url: null }), shot(3), shot(4)];
  const { page } = await open(t, {
    detail: () => ({ json: note(4, { content_blocks: blocks, ready_media_count: 3, content_status: "partial" }) }),
    file: (path) => (path === media(3) && fail ? { status: 503 } : { status: 200, body: TALL }),
  }, { viewport: { width: 1280, height: 900 } });
  await page.goto(`${base}/#/a/${NOTE}`);
  await loaded(page);
  await page.keyboard.press("ArrowRight");
  await settle(page);
  assert.equal((await state(page)).count, "2/4", "the unarchived picture keeps its position in the count");
  assert.match(await page.locator(".g-slide").nth(1).innerText(), /这张图未归档到中台[\s\S]*去小红书查看/);
  await page.locator(".g-viewport").click({ position: { x: 20, y: 20 } });
  await page.waitForTimeout(200);
  assert.equal((await state(page)).viewer, false, "an unarchived slot does not open the viewer");
  await page.keyboard.press("ArrowRight");
  await settle(page);
  await page.locator(".g-slide").nth(2).getByText("这张图没有加载出来").waitFor();
  await page.keyboard.press("ArrowRight");
  await settle(page);
  assert.equal((await state(page)).count, "4/4", "a failed picture does not block paging");
  await page.keyboard.press("ArrowLeft");
  await settle(page);
  fail = false;
  await page.locator(".g-slide").nth(2).getByRole("button", { name: "重试" }).click();
  await page.waitForFunction(() => document.querySelectorAll(".g-slide")[2].dataset.state === "loaded");
  assert.equal((await state(page)).count, "3/4", "retrying stays on the same picture");
  await page.locator(".g-viewport").click();
  await page.locator("#viewer[open]").waitFor();
  assert.equal(await page.locator(".v-count").innerText(), "2 / 3", "the viewer lists only readable pictures");
  await page.keyboard.press("Escape");
  await page.waitForTimeout(200);
  assert.equal((await state(page)).count, "3/4");
  assert.match(await page.locator(".note-meta").innerText(), /部分图片暂不可读/);
});

test("G6 the last picture is remembered per article and version", async (t) => {
  const { page } = await open(t, { detail: (path) => ({ json: path.endsWith("/versions/2") ? note(5, {}, 2) : note(5) }) }, { viewport: { width: 1280, height: 900 } });
  await page.goto(`${base}/#/a/${NOTE}`);
  await loaded(page);
  for (let step = 0; step < 3; step++) await page.keyboard.press("ArrowRight");
  await settle(page);
  await page.reload();
  await loaded(page);
  assert.equal((await state(page)).count, "4/5", "reopening returns to the picture last viewed");
  await page.goto(`${base}/#/a/${NOTE}/v/2`);
  await page.waitForFunction(() => document.querySelector(".source-line")?.textContent.includes("第 2 版"));
  await loaded(page);
  assert.equal((await state(page)).count, "1/5", "another version starts from the first picture");
  const keys = await page.evaluate(() => Object.keys(JSON.parse(localStorage.getItem("lingkuan.mobile.gallery.v1"))));
  assert.ok(keys.includes(`${NOTE}@1`));
});

test("G7 other layouts stay as they were: WeChat long read, an X post with a picture, a video-only note, and a note mixing pictures with a video", async (t) => {
  const wechat = { ...note(2), platform: "wechat", layout_source: "original", cover: null,
    content_blocks: [para("p1", "公众号第一段。"), shot(1, { width: 60, height: 100 }), para("p2", "公众号第二段。")] };
  const video = { type: "video", role: "player", media_id: uuid(150), availability: "reference_only", media_type: null, url: null, thumbnail_url: null, width: null, height: null, alt: null };
  const videoOnly = { ...note(0), content_blocks: [video], image_count: 0, video_count: 1 };
  const mixed = { ...note(2), content_blocks: [...note(2).content_blocks, video], video_count: 1 };
  let answer = wechat;
  const { page } = await open(t, { detail: () => ({ json: answer }) });
  await page.goto(`${base}/#/a/${NOTE}`);
  await page.locator(".prose .fig img").waitFor();
  assert.equal(await page.locator(".gallery").count(), 0);
  assert.deepEqual(await page.locator(".prose > *").evaluateAll((nodes) => nodes.map((node) => node.tagName + (node.className ? `.${node.className.split(" ")[0]}` : ""))), ["P", "FIGURE.fig", "P"]);
  // X 带图短帖：仍是正文在前、配图在文末，不进入图集。
  answer = { ...note(1), platform: "x", cover: null, body_text: "X 短帖正文。", body_chars: 6, content_blocks: [para("p1", "X 短帖正文。"), shot(1, { width: 60, height: 100 })] };
  await page.reload();
  await page.locator(".prose .fig img").waitFor();
  assert.equal(await page.locator(".gallery").count(), 0, "an X post with a picture is not a gallery");
  assert.equal(await page.evaluate(() => document.querySelector("#page-article").classList.contains("xhs-note")), false);
  assert.deepEqual(await page.locator(".prose > *").evaluateAll((nodes) => nodes.map((node) => node.tagName + (node.className ? `.${node.className.split(" ")[0]}` : ""))), ["P", "DIV.figures-head", "FIGURE.fig"]);
  answer = videoOnly;
  await page.reload();
  await page.locator(".media-note.hero").waitFor();
  assert.equal(await page.locator(".gallery").count(), 0, "a video note without pictures keeps the video-first layout");
  assert.equal(await page.evaluate(() => document.querySelector("#page-article").classList.contains("xhs-note")), false);
  answer = mixed;
  await page.reload();
  await loaded(page);
  assert.equal((await state(page)).count, "1/2");
  assert.match(await page.locator(".note-info .prose").innerText(), /视频 · 1[\s\S]*视频在小红书原文中/, "the video follows under the gallery");
});
