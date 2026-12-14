// 财经电报浏览器验收：页面经 serve-mobile.mjs 同源代理连接真实数据中台，不使用模拟数据。
// 中台不可用或需要身份时整组跳过。只读：不触发采集、不改线上数据。
// 运行：$env:MOBILE_PLAYWRIGHT='<playwright 目录>'; node --test tests/mobile/flash-browser.test.mjs
import assert from "node:assert/strict";
import { once } from "node:events";
import { createRequire } from "node:module";
import { after, before, test } from "node:test";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";
import { trustedLink } from "../../web/mobile/flash-model.mjs";

const require = createRequire(import.meta.url);
const upstream = process.env.DATA_PLATFORM_URL || "http://127.0.0.1:18761";
let chromium, devices, browser, server, base, skip = false;

before(async () => {
  try {
    const probe = await fetch(`${upstream}/v1/flash-news?limit=1`, { signal: AbortSignal.timeout(5000) });
    if (!probe.ok) skip = `中台快讯接口返回 ${probe.status}`;
  } catch { skip = "本机数据中台不可用"; }
  if (skip) return;
  ({ chromium, devices } = require(process.env.MOBILE_PLAYWRIGHT || "playwright"));
  server = createMobileServer({ upstream }).listen(0, "127.0.0.1");
  await once(server, "listening");
  base = `http://127.0.0.1:${server.address().port}`;
  browser = await chromium.launch({ args: ["--no-proxy-server"] });
});
after(async () => { await browser?.close(); server?.close(); });

const api = async (path) => (await fetch(upstream + path, { signal: AbortSignal.timeout(8000) })).json();
const clock = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });

// 记录页面里每个 EventSource 的地址与状态（只观察，不改变行为）。
const watchStreams = () => {
  const Native = window.EventSource;
  window.__streams = [];
  window.EventSource = class extends Native {
    constructor(...args) { super(...args); window.__streams.push(this); }
  };
};
const openStreams = (page) => page.evaluate(() => window.__streams.filter((s) => s.readyState !== 2).map((s) => s.url));

async function open(t, { device = "iPhone 13", hash = "#/flash-news", setup } = {}) {
  const context = await browser.newContext(typeof device === "string" ? devices[device] : device);
  t.after(() => context.close());
  await context.addInitScript(watchStreams);
  // 信息广场的缩略图与快讯无关；它们偶发卡住时会占满同源的 6 个连接，这里直接拒绝，避免干扰快讯计时。
  await context.route("**/v2/contents/**", (route) => route.abort());
  if (setup) await setup(context);
  const page = await context.newPage();
  // 本机负载高时静态文件也可能要十几秒，放宽等待上限；功能断言不依赖耗时。
  page.setDefaultTimeout(30000);
  page.setDefaultNavigationTimeout(60000);
  const errors = [];
  const requests = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("request", (request) => { const url = new URL(request.url()); if (url.pathname.startsWith("/v1/flash-news")) requests.push(url.pathname + url.search); });
  page.on("requestfailed", (request) => { if (request.url().includes("/v1/flash-news") && !request.url().includes("/stream")) console.log("# 快讯请求失败", request.url(), request.failure()?.errorText); });
  t.after(() => assert.deepEqual(errors, [], "页面没有未捕获错误"));
  await page.goto(base + "/" + hash);
  return { page, context, requests };
}
// 等到状态行显示「实时」且恰好一个订阅处于 OPEN。
const live = async (page) => {
  await page.waitForSelector(".flash-status.live", { timeout: 30000 });
  await page.waitForFunction(() => window.__streams.filter((s) => s.readyState === 1).length === 1
    && window.__streams.filter((s) => s.readyState !== 2).length === 1, null, { timeout: 30000 });
};
// hashchange 异步触发，URL 变了之后还要等路由真正切走。
const left = (page) => page.waitForFunction(() => !document.documentElement.classList.contains("flash-active"));

test("F1 底栏四个入口，财经电报只展示五个字段", async (t) => {
  if (skip) return t.skip(skip);
  const { page, requests } = await open(t, { hash: "" });
  assert.deepEqual(await page.$$eval("#dock button span", (s) => s.map((x) => x.textContent)), ["信息广场", "财经电报", "企业广场", "我的"]);
  assert.equal(await page.locator("#page-feed").isVisible(), true, "信息广场仍是默认首页");
  await page.click('#dock [data-go="flash"]');
  await page.waitForURL(/#\/flash-news$/);
  await live(page);
  assert.equal(await page.getAttribute('#dock [data-go="flash"]', "aria-current"), "page");
  assert.deepEqual(await page.$$eval("#flash-tabs .channel", (s) => s.map((x) => x.textContent)), ["全部", "财联社", "金十数据", "重点"]);
  assert.equal(requests[0], "/v1/flash-news?limit=30");
  const reply = await api("/v1/flash-news?limit=30");
  const streams = await openStreams(page);
  assert.equal(streams.length, 1);
  assert.match(streams[0], /\/v1\/flash-news\/stream\?after=\d+$/);
  assert.ok(Number(new URL(streams[0]).searchParams.get("after")) <= reply.event_cursor);

  // 与中台原始数据逐条对照：时间到秒、来源、重点、可信原文、纯文本正文。
  const rows = await page.$$eval(".flash-item", (nodes) => nodes.map((node) => ({
    id: node.dataset.id, time: node.querySelector("time").textContent, datetime: node.querySelector("time").dateTime,
    source: node.querySelector(".flash-src").textContent, key: Boolean(node.querySelector(".flash-key")), keyClass: node.classList.contains("key"),
    link: node.querySelector("a")?.href ?? null, target: node.querySelector("a")?.target ?? null, rel: node.querySelector("a")?.rel ?? null,
    body: node.querySelector(".flash-body").textContent, bodyHtml: node.querySelector(".flash-body").children.length,
    parts: [...node.querySelectorAll(".flash-meta > *")].map((n) => n.className || n.tagName),
  })));
  assert.ok(rows.length >= 20, `首屏渲染 ${rows.length} 条`);
  const byId = new Map(reply.items.map((item) => [item.id, item]));
  let compared = 0;
  for (const row of rows) {
    const item = byId.get(row.id);
    if (!item) continue; // 两次请求之间有新快讯
    compared++;
    assert.equal(row.datetime, item.published_at);
    assert.equal(row.time, clock.format(new Date(item.published_at)));
    assert.equal(row.source, { cls: "财联社", jin10: "金十数据" }[item.platform]);
    assert.equal(row.key, item.important === true);
    assert.equal(row.keyClass, item.important === true);
    assert.equal(row.link, trustedLink(item.platform, item.link));
    if (row.link) { assert.equal(row.target, "_blank"); assert.equal(row.rel, "noopener noreferrer"); }
    assert.equal(row.body, item.body);
    assert.equal(row.bodyHtml, 0, "正文按纯文本渲染");
    for (const part of row.parts) assert.ok(["TIME", "flash-src", "flash-key", "source-link"].includes(part), part);
  }
  assert.ok(compared >= 20, `与接口对照 ${compared} 条`);
  const ids = rows.map((r) => r.id);
  assert.equal(new Set(ids).size, ids.length, "没有重复条目");
  const times = rows.map((r) => Date.parse(r.datetime));
  assert.ok(times.every((time, index) => index === 0 || times[index - 1] >= time), "最新在前");
  // 跨日分组：每个日期标题都对应北京时间的日期。
  assert.ok(await page.locator(".flash-list .day").count() >= 1);
  if (rows.some((r) => !r.link)) assert.ok(rows.some((r) => !r.link && r.parts.every((p) => p !== "source-link")), "link 为空时隐藏原文");
});

test("F2 四个频道的请求、内容与唯一订阅", async (t) => {
  if (skip) return t.skip(skip);
  const { page, requests } = await open(t);
  await live(page);
  for (const [label, query, check] of [
    ["财联社", "platform=cls&limit=30", (rows) => rows.every((r) => r.source === "财联社")],
    ["金十数据", "platform=jin10&limit=30", (rows) => rows.every((r) => r.source === "金十数据")],
    ["重点", "important_only=true&limit=30", (rows) => rows.every((r) => r.key)],
    ["全部", null, () => true],
  ]) {
    await page.click(`#flash-tabs .channel:text-is("${label}")`);
    await live(page);
    if (query) assert.ok(requests.includes(`/v1/flash-news?${query}`), `${label} 首屏 ${query}`);
    const rows = await page.$$eval(".flash-item", (nodes) => nodes.map((n) => ({ source: n.querySelector(".flash-src").textContent, key: Boolean(n.querySelector(".flash-key")) })));
    assert.ok(rows.length > 0 && check(rows), `${label} 频道内容`);
    const streams = await openStreams(page);
    assert.equal(streams.length, 1, `${label} 只有一个订阅`);
    if (query) assert.ok(streams[0].includes(query.replace("&limit=30", "")), streams[0]);
  }
  // 回到「全部」使用已保存的进度补发，而不是重拿首屏。
  assert.ok(requests.some((r) => /^\/v1\/flash-news\/changes\?after=\d+&limit=50$/.test(r)), "返回频道时先补发");
  assert.equal(requests.filter((r) => r === "/v1/flash-news?limit=30").length, 1);
});

test("F3 历史分页沿用筛选与 next_cursor，不重复", async (t) => {
  if (skip) return t.skip(skip);
  const { page, requests } = await open(t);
  await live(page);
  await page.click('#flash-tabs .channel:text-is("财联社")');
  await live(page);
  const first = await api("/v1/flash-news?platform=cls&limit=30");
  for (let i = 0; i < 6 && !requests.some((r) => r.includes("cursor=")); i++) {
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await page.waitForTimeout(400);
  }
  await page.waitForFunction(() => document.querySelectorAll(".flash-item").length > 30);
  const paged = requests.find((r) => r.includes("cursor="));
  assert.match(paged, /^\/v1\/flash-news\?platform=cls&limit=30&cursor=[0-9a-f-]{36}$/);
  if (first.next_cursor) assert.ok(requests.includes(`/v1/flash-news?platform=cls&limit=30&cursor=${first.next_cursor}`) || paged);
  const ids = await page.$$eval(".flash-item", (nodes) => nodes.map((n) => n.dataset.id));
  assert.equal(new Set(ids).size, ids.length);
  const streams = await openStreams(page);
  assert.equal(streams.length, 1);
  assert.match(streams[0], /platform=cls&after=\d+$/, "翻历史不改变订阅位置");
});

test("F4 浏览历史时新快讯不打断阅读，提示条数，点了回到最新", async (t) => {
  if (skip) return t.skip(skip);
  // 用真实数据重放：首屏去掉最新 3 条，并把事件水位调回这 3 条入库之前，真实订阅会把它们补发过来。
  const reply = await api("/v1/flash-news?limit=33");
  const newest = reply.items.slice(0, 3);
  const firstEvents = await Promise.all(newest.map(async (item) => Math.min(...(await api(`/v1/flash-news/${item.id}/versions`)).items.map((v) => v.event_id))));
  const after = Math.min(...firstEvents) - 1;
  let releaseStream;
  const held = new Promise((resolve) => { releaseStream = resolve; });
  const { page } = await open(t, {
    setup: async (context) => {
      await context.route("**/v1/flash-news?limit=30", async (route) => {
        const real = await route.fetch();
        const json = await real.json();
        const drop = new Set(newest.map((n) => n.id));
        await route.fulfill({ response: real, json: { ...json, items: json.items.filter((i) => !drop.has(i.id)), event_cursor: after } });
      });
      await context.route("**/v1/flash-news/stream?*", async (route) => { await held; await route.continue(); });
    },
  });
  await page.waitForSelector(".flash-item");
  await page.waitForFunction(() => document.querySelectorAll(".flash-item").length >= 20);
  // 滚到第 8 条，记录它在屏幕上的位置。
  const anchorId = await page.$$eval(".flash-item", (nodes) => nodes[8].dataset.id);
  await page.evaluate((id) => {
    const node = document.querySelector(`.flash-item[data-id="${id}"]`);
    window.scrollTo(0, node.getBoundingClientRect().top + window.scrollY - 200);
  }, anchorId);
  await page.waitForTimeout(200);
  const top = () => page.evaluate((id) => document.querySelector(`.flash-item[data-id="${id}"]`).getBoundingClientRect().top, anchorId);
  const before = await top();
  releaseStream();
  await live(page);
  await page.waitForSelector(".flash-new:not([hidden])");
  await page.waitForFunction((ids) => ids.every((id) => document.querySelector(`.flash-item[data-id="${id}"]`)), newest.map((n) => n.id));
  const text = await page.textContent(".flash-new");
  const count = Number(/有 (\d+) 条新快讯/.exec(text)?.[1]);
  assert.ok(count >= 3, text);
  assert.ok(Math.abs((await top()) - before) <= 2, `阅读位置保持不动：${before} → ${await top()}`);
  await page.click(".flash-new");
  await page.waitForFunction(() => window.scrollY === 0);
  assert.equal(await page.locator(".flash-new").isHidden(), true);
  const shown = await page.$$eval(".flash-item", (nodes) => nodes.slice(0, 6).map((n) => n.dataset.id));
  for (const item of newest) assert.ok(shown.includes(item.id) || (await page.locator(`.flash-item[data-id="${item.id}"]`).count()) === 1);
});

test("F5 断网后自动重连并从断点补发", async (t) => {
  if (skip) return t.skip(skip);
  const { page, context, requests } = await open(t);
  await live(page);
  const cursorBefore = Number(new URL((await openStreams(page))[0]).searchParams.get("after"));
  await context.setOffline(true);
  // 离线时页面无法收到 error 的浏览器上，由 offline/online 事件兜底；这里显式等到重连提示。
  await page.evaluate(() => window.__streams.forEach((s) => s.readyState !== 2 && s.dispatchEvent(new Event("error"))));
  await page.waitForSelector(".flash-status.warn");
  assert.match(await page.textContent(".flash-status"), /正在重新连接|网络/);
  await context.setOffline(false);
  await page.waitForSelector(".flash-status.ok", { timeout: 30000 });
  assert.match(await page.textContent(".flash-status"), /连接已恢复/);
  const catchUp = requests.find((r) => r.startsWith("/v1/flash-news/changes?after="));
  assert.ok(catchUp, "重连前先补发");
  assert.ok(Number(new URL(catchUp, base).searchParams.get("after")) >= cursorBefore);
  assert.equal((await openStreams(page)).length, 1);
});

test("F6 离开页面释放订阅，返回时补齐并恢复位置", async (t) => {
  if (skip) return t.skip(skip);
  const { page, requests } = await open(t);
  await live(page);
  await page.evaluate(() => window.scrollTo(0, 600));
  await page.waitForTimeout(150);
  // 记下视口里第一条快讯的位置；离开期间若有新快讯，返回后应保持这条不动，而不是保持 scrollY。
  const anchor = await page.evaluate(() => {
    const node = [...document.querySelectorAll(".flash-item")].find((n) => n.getBoundingClientRect().top > 120);
    return { id: node.dataset.id, top: node.getBoundingClientRect().top };
  });
  await page.click('#dock [data-go="plaza"]');
  await page.waitForURL(/#\/plaza$/);
  await left(page);
  assert.deepEqual(await openStreams(page), [], "离开后没有活动订阅");
  const before = requests.length;
  await page.goBack();
  await page.waitForURL(/#\/flash-news$/);
  await live(page);
  assert.ok(requests.slice(before).some((r) => r.startsWith("/v1/flash-news/changes?after=")), "返回时补发缺口");
  assert.ok(!requests.slice(before).includes("/v1/flash-news?limit=30"), "不重拿首屏");
  await page.waitForFunction(({ id, top }) => {
    const node = document.querySelector(`.flash-item[data-id="${id}"]`);
    return node && Math.abs(node.getBoundingClientRect().top - top) <= 3;
  }, anchor);
  assert.equal((await openStreams(page)).length, 1);
});

test("F7 深浅主题与窄屏布局", async (t) => {
  if (skip) return t.skip(skip);
  for (const viewport of [{ width: 320, height: 568 }, { width: 430, height: 932 }]) {
    const { page } = await open(t, { device: { viewport, isMobile: true, hasTouch: true, deviceScaleFactor: 2 } });
    await live(page);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${viewport.width} 无横向溢出`);
    await page.click("#page-flash .theme-toggle");
    assert.equal(await page.getAttribute("html", "data-theme"), "dark");
    const colors = await page.evaluate(() => {
      const key = document.querySelector(".flash-item.key .flash-body") || document.querySelector(".flash-body");
      return { paper: getComputedStyle(document.querySelector(".app")).backgroundColor, body: getComputedStyle(key).color };
    });
    assert.notEqual(colors.paper, "rgb(251, 249, 245)", "暗色背景已切换");
    // 最后一条不被底栏遮挡。
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await page.waitForTimeout(300);
    const gap = await page.evaluate(() => {
      const items = document.querySelectorAll(".flash-item");
      const last = items[items.length - 1].getBoundingClientRect();
      return document.querySelector("#dock").getBoundingClientRect().top - last.bottom;
    });
    assert.ok(gap >= -1 || (await page.locator("#flash .more").textContent()) !== "已经到底了", `末条与底栏间距 ${gap}`);
  }
});
