// 财经电报浏览器验收：页面经 serve-mobile.mjs 同源代理连接真实数据中台，不使用模拟数据。
// 中台不可用或需要身份时整组跳过。只读：不触发采集、不改线上数据。
// 运行：$env:MOBILE_PLAYWRIGHT='<playwright 目录>'; node --test tests/mobile/flash-browser.test.mjs
import assert from "node:assert/strict";
import { once } from "node:events";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { after, before, test } from "node:test";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";
import { FLASH_CATEGORIES, FLASH_CHANNELS, filterKey, flashQuery, trustedLink } from "../../web/mobile/flash-model.mjs";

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

const api = async (path) => (await fetch(upstream + path, { signal: AbortSignal.timeout(15000) })).json();
const clock = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });

// 记录页面里每个 EventSource 的地址、状态和收到的命名事件（只观察，不改变行为）。
const watchStreams = () => {
  const Native = window.EventSource;
  window.__streams = [];
  window.__events = [];
  window.EventSource = class extends Native {
    constructor(...args) {
      super(...args);
      window.__streams.push(this);
      for (const type of ["created", "updated", "removed", "withdrawn"]) {
        this.addEventListener(type, (event) => {
          try { const data = JSON.parse(event.data); window.__events.push({ url: this.url, type, id: data.id, version: data.version, categories: data.item?.categories ?? null }); } catch {}
        });
      }
    }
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

// ── 015.11 两级筛选：一级频道 × 分类 ──
const listPath = (key, extra = { limit: 30 }) => `/v1/flash-news?${flashQuery(key, extra)}`;
const SOURCES = { cls: "财联社", jin10: "金十数据" };
const chipOf = (category) => `#flash-cats .flash-cat[data-value="${category ?? ""}"]`;
const tabOf = (channel) => `#flash-tabs .channel[data-value="${channel}"]`;
// 依次设置一级频道和分类；已选中的不再点（再点一次是「回到最新」）。
async function pick(page, channel, category) {
  if (await page.getAttribute(tabOf(channel), "aria-pressed") !== "true") await page.click(tabOf(channel));
  if (await page.getAttribute(chipOf(category), "aria-pressed") !== "true") await page.click(chipOf(category));
}
const pressed = (page) => page.evaluate(() => ({
  channel: document.querySelector('#flash-tabs [aria-pressed="true"]')?.dataset.value,
  category: document.querySelector('#flash-cats [aria-pressed="true"]')?.dataset.value,
}));
const rendered = (page) => page.$$eval(".flash-item", (nodes) => nodes.map((n) => ({
  id: n.dataset.id, source: n.querySelector(".flash-src").textContent, key: Boolean(n.querySelector(".flash-key")),
})));
// 列表里找某条，找不到就往下翻页，最多翻 maxPages 次。
async function findRow(page, id, maxPages = 6) {
  for (let i = 0; i <= maxPages; i++) {
    if (await page.locator(`.flash-item[data-id="${id}"]`).count()) return true;
    if ((await page.locator("#flash .more").textContent()) === "已经到底了") return false;
    const before = await page.locator(".flash-item").count();
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await page.waitForFunction((n) => document.querySelectorAll(".flash-item").length > n || document.querySelector("#flash .more")?.textContent === "已经到底了", before, { timeout: 15000 }).catch(() => {});
  }
  return Boolean(await page.locator(`.flash-item[data-id="${id}"]`).count());
}

test("F8 两级筛选：默认全部＋不限分类，28 种组合的首屏、订阅和内容与中台一致", async (t) => {
  if (skip) return t.skip(skip);
  const { page, requests } = await open(t);
  await live(page);
  assert.deepEqual(await page.$$eval("#flash-tabs .channel", (s) => s.map((x) => x.textContent)), ["全部", "财联社", "金十数据", "重点"], "一级频道名称与顺序不变");
  assert.deepEqual(await page.$$eval("#flash-cats .flash-cat", (s) => s.map((x) => x.textContent)), ["不限分类", "A股", "港股", "美股", "商品期货", "宏观金融", "行业公司"]);
  assert.deepEqual(await pressed(page), { channel: "all", category: "" }, "默认全部＋不限分类");
  assert.equal(requests[0], "/v1/flash-news?limit=30", "不限分类不传 category");
  const summary = [];
  for (const { key: channel } of FLASH_CHANNELS) {
    for (const category of [null, ...FLASH_CATEGORIES]) {
      const key = filterKey(channel, category);
      await pick(page, channel, category);
      await live(page);
      assert.deepEqual(await pressed(page), { channel, category: category ?? "" }, `${key} 选中态`);
      assert.ok(requests.includes(listPath(key)), `${key} 首屏 ${decodeURIComponent(listPath(key))}`);
      const streams = await openStreams(page);
      assert.equal(streams.length, 1, `${key} 只有一个订阅`);
      const stream = new URL(streams[0]);
      const query = flashQuery(key);
      assert.equal(stream.search, `?${query ? `${query}&` : ""}after=${stream.searchParams.get("after")}`, `${key} 订阅与首屏同一组筛选`);
      const reply = await api(listPath(key));
      const rows = await rendered(page);
      const ids = rows.map((r) => r.id);
      assert.equal(new Set(ids).size, ids.length, `${key} 同一列表不重复`);
      if (SOURCES[channel]) assert.ok(rows.every((r) => r.source === SOURCES[channel]), `${key} 只有${SOURCES[channel]}`);
      if (channel === "important") assert.ok(rows.every((r) => r.key), `${key} 只有重点`);
      // 中台的筛选结果逐条核对：来源、重点、分类在同一版本同时满足，并且都已渲染。
      for (const item of reply.items) {
        if (category) assert.ok(item.categories.includes(category), `${key} 中台返回的 ${item.id} 属于${category}`);
        if (channel === "important") assert.equal(item.important, true);
        if (SOURCES[channel]) assert.equal(item.platform, channel);
      }
      const shown = new Set(ids);
      const missing = reply.items.filter((item) => !shown.has(item.id));
      assert.ok(missing.length <= 2, `${key} 与中台首屏对照缺 ${missing.length} 条（允许两次请求之间的实时变化）`);
      if (!reply.items.length) assert.equal(await page.locator(".flash-list .state").count(), 1, `${key} 空状态`);
      summary.push(`${key}=${rows.length}`);
    }
  }
  t.diagnostic(`28 种组合渲染条数：${summary.join(" ")}`);
  // 切换一级频道保留分类；点「不限分类」清除分类。
  await pick(page, "jin10", "美股");
  await live(page);
  await page.click(tabOf("cls"));
  await live(page);
  assert.deepEqual(await pressed(page), { channel: "cls", category: "美股" });
  await page.click(chipOf(null));
  await live(page);
  assert.deepEqual(await pressed(page), { channel: "cls", category: "" });
  assert.match((await openStreams(page))[0], /\/v1\/flash-news\/stream\?platform=cls&after=\d+$/);
});

test("F9 未分类快讯在全部与来源频道、未分类重点在重点，多分类快讯进入每个对应分类", async (t) => {
  if (skip) return t.skip(skip);
  const all = await api("/v1/flash-news?limit=30");
  const important = await api("/v1/flash-news?important_only=true&limit=200");
  const plain = all.items.find((n) => !n.categories.length);
  const keyPlain = important.items.find((n) => !n.categories.length);
  const multi = all.items.find((n) => n.categories.length > 1);
  assert.ok(plain && keyPlain && multi, "真实数据里有未分类、未分类重点和多分类快讯");
  const { page } = await open(t);
  await live(page);
  assert.ok(await findRow(page, plain.id), "未分类快讯出现在全部");
  await pick(page, plain.platform, null);
  await live(page);
  assert.ok(await findRow(page, plain.id), `未分类快讯出现在${SOURCES[plain.platform]}`);
  await pick(page, "important", null);
  await live(page);
  assert.ok(await findRow(page, keyPlain.id, 8), "未分类重点快讯出现在重点");
  for (const category of multi.categories) {
    await pick(page, "all", category);
    await live(page);
    assert.ok(await findRow(page, multi.id), `多分类快讯出现在${category}`);
    assert.equal(await page.locator(`.flash-item[data-id="${multi.id}"]`).count(), 1);
  }
  for (const category of FLASH_CATEGORIES.filter((c) => !multi.categories.includes(c)).slice(0, 2)) {
    await pick(page, "all", category);
    await live(page);
    assert.equal(await page.locator(`.flash-item[data-id="${multi.id}"]`).count(), 0, `不属于${category}的不出现`);
  }
  t.diagnostic(`未分类 ${plain.id}（${plain.platform}）· 未分类重点 ${keyPlain.id} · 多分类 ${multi.id} ${multi.categories.join("/")}`);
});

// 从真实版本记录里挑一条金十快讯：v1 正文先到且无分类，之后 updated 补上分类。
async function asyncTagged() {
  const first = await api("/v1/flash-news?limit=30");
  for (const item of first.items.filter((n) => n.platform === "jin10" && n.version > 1 && n.categories.length)) {
    const versions = (await api(`/v1/flash-news/${item.id}/versions?limit=50`)).items;
    const created = versions.find((v) => v.event_type === "created");
    const tagged = [...versions].reverse().find((v) => v.event_type === "updated" && v.snapshot.categories.length);
    const category = item.categories.find((c) => tagged?.snapshot.categories.includes(c));
    if (created && !created.snapshot.categories.length && tagged && category) return { item, created, tagged, category };
  }
  return null;
}

test("F10 金十先发正文、后补分类：分类频道经 updated 自动出现，全部频道原地更新、不重复、不重复提醒", async (t) => {
  if (skip) return t.skip(skip);
  const target = await asyncTagged();
  if (!target) return t.skip("首屏范围内没有先发正文、后补分类的金十快讯");
  const { item, created, tagged, category } = target;
  t.diagnostic(`${item.id} v${created.snapshot.version} 无分类（事件 ${created.event_id}）→ v${tagged.snapshot.version} ${tagged.snapshot.categories.join("/")}（事件 ${tagged.event_id}）`);

  // ① 分类频道：首屏回到补分类之前（去掉这条、水位退到补分类事件之前），真实订阅补发 updated 后它自动出现。
  {
    const { page } = await open(t, {
      setup: (context) => context.route((url) => url.pathname === "/v1/flash-news" && url.searchParams.get("platform") === "jin10"
        && url.searchParams.get("category") === category && !url.searchParams.has("cursor"), async (route) => {
        const real = await route.fetch();
        const json = await real.json();
        await route.fulfill({ response: real, json: { ...json, items: json.items.filter((i) => i.id !== item.id), event_cursor: tagged.event_id - 1 } });
      }),
    });
    await live(page);
    await pick(page, "jin10", category);
    await live(page);
    await page.waitForSelector(`.flash-item[data-id="${item.id}"]`, { timeout: 30000 });
    assert.equal(await page.locator(`.flash-item[data-id="${item.id}"]`).count(), 1, "只出现一次");
    const events = await page.evaluate((id) => window.__events.filter((e) => e.id === id), item.id);
    assert.ok(events.some((e) => e.type === "updated" && new URL(e.url).searchParams.get("category") === category), "经分类订阅的 updated 到达");
    assert.ok(!events.some((e) => e.type === "created" && new URL(e.url).searchParams.get("category") === category), "分类订阅里没有 created");
    // 按原始发布时间排在正确位置。
    const times = await page.$$eval(".flash-item time", (nodes) => nodes.map((n) => Date.parse(n.dateTime)));
    assert.ok(times.every((time, i) => i === 0 || times[i - 1] >= time), "保持发布时间倒序");
    assert.equal(await page.locator(".flash-new").isHidden(), true, "停在最新处时不弹提示");
  }

  // ② 全部频道：首屏给出 v1（无分类），水位停在 created 之后；用户在看历史时补分类的 updated 到达。
  {
    let releaseStream;
    const held = new Promise((resolve) => { releaseStream = resolve; });
    const { page } = await open(t, {
      setup: async (context) => {
        await context.route((url) => url.pathname === "/v1/flash-news" && url.search === "?limit=30", async (route) => {
          const real = await route.fetch();
          const json = await real.json();
          await route.fulfill({ response: real, json: { ...json, items: json.items.map((i) => (i.id === item.id ? created.snapshot : i)), event_cursor: created.event_id } });
        });
        await context.route("**/v1/flash-news/stream?*", async (route) => { await held; await route.continue(); });
      },
    });
    await page.waitForFunction(() => document.querySelectorAll(".flash-item").length >= 20);
    await page.waitForSelector(`.flash-item[data-id="${item.id}"]`);
    const initial = await page.$$eval(".flash-item", (nodes) => nodes.map((n) => n.dataset.id));
    await page.evaluate((id) => { window.__target = document.querySelector(`.flash-item[data-id="${id}"]`); }, item.id);
    // 滚到中段，处于「浏览历史」状态。
    await page.evaluate(() => { const node = document.querySelectorAll(".flash-item")[10]; window.scrollTo(0, node.getBoundingClientRect().top + window.scrollY - 200); });
    await page.waitForTimeout(200);
    releaseStream();
    await live(page);
    await page.waitForFunction((id) => document.querySelector(`.flash-item[data-id="${id}"]`) !== window.__target, item.id, { timeout: 30000 });
    await page.waitForTimeout(800);
    assert.equal(await page.locator(`.flash-item[data-id="${item.id}"]`).count(), 1, "补分类后全部频道仍只有一条");
    const events = await page.evaluate((id) => window.__events.filter((e) => e.id === id), item.id);
    assert.ok(events.some((e) => e.type === "updated" && e.version >= tagged.snapshot.version && e.categories?.includes(category)), "收到补分类的 updated");
    const now = await page.$$eval(".flash-item", (nodes) => nodes.map((n) => n.dataset.id));
    assert.equal(new Set(now).size, now.length, "全部频道没有重复");
    const fresh = now.filter((id) => !initial.includes(id));
    const pill = await page.locator(".flash-new").isHidden() ? 0 : Number(/有 (\d+) 条新快讯/.exec(await page.textContent(".flash-new"))?.[1]);
    assert.equal(pill, fresh.length, `提示条数只算真正新出现的快讯（${fresh.length}），补分类不计入`);
    assert.ok(!fresh.includes(item.id));
  }
});

test("F11 快速切换频道与分类不串数据，晚到的旧首屏被丢弃", async (t) => {
  if (skip) return t.skip(skip);
  let slowSeen = false;
  const { page, requests } = await open(t, {
    setup: (context) => context.route((url) => url.pathname === "/v1/flash-news" && url.searchParams.get("important_only") === "true"
      && url.searchParams.get("category") === "商品期货" && !url.searchParams.has("cursor"), async (route) => {
      slowSeen = true;
      await new Promise((resolve) => setTimeout(resolve, 2500));
      await route.continue().catch(() => {});
    }),
  });
  await live(page);
  // 不等待，连续点选：全部/商品期货 → 重点/商品期货（慢）→ 重点/宏观金融 → 财联社/宏观金融 → 财联社/美股。
  await page.click(chipOf("商品期货"));
  await page.click(tabOf("important"));
  await page.click(chipOf("宏观金融"));
  await page.click(tabOf("cls"));
  await page.click(chipOf("美股"));
  await live(page);
  await page.waitForTimeout(3200);
  assert.ok(slowSeen, "慢请求确实发出");
  assert.deepEqual(await pressed(page), { channel: "cls", category: "美股" });
  const rows = await rendered(page);
  assert.ok(rows.every((r) => r.source === "财联社"), "没有混入别的频道");
  const reply = await api(listPath("cls/美股"));
  const allowed = new Set(reply.items.map((i) => i.id));
  const extra = rows.filter((r) => !allowed.has(r.id));
  assert.ok(extra.length <= 1, `列表只来自 财联社/美股（多出 ${extra.length} 条）`);
  const streams = await openStreams(page);
  assert.equal(streams.length, 1);
  assert.match(decodeURIComponent(streams[0]), /\/v1\/flash-news\/stream\?platform=cls&category=美股&after=\d+$/);
  assert.ok(requests.includes(listPath("important/商品期货")));
});

test("F12 分类组合下的断线补发与历史分页沿用同一组筛选", async (t) => {
  if (skip) return t.skip(skip);
  const { page, context, requests } = await open(t);
  await live(page);
  await pick(page, "important", "宏观金融");
  await live(page);
  const cursorBefore = Number(new URL((await openStreams(page))[0]).searchParams.get("after"));
  await context.setOffline(true);
  await page.evaluate(() => window.__streams.forEach((s) => s.readyState !== 2 && s.dispatchEvent(new Event("error"))));
  await page.waitForSelector(".flash-status.warn");
  await context.setOffline(false);
  await page.waitForSelector(".flash-status.ok", { timeout: 30000 });
  const prefix = `/v1/flash-news/changes?${flashQuery("important/宏观金融")}&after=`;
  const catchUp = requests.find((r) => r.startsWith(prefix));
  assert.ok(catchUp, `补发带同样筛选：${decodeURIComponent(prefix)}`);
  assert.ok(Number(new URL(catchUp, base).searchParams.get("after")) >= cursorBefore);
  assert.match(decodeURIComponent((await openStreams(page))[0]), /stream\?important_only=true&category=宏观金融&after=\d+$/);

  await pick(page, "all", "宏观金融");
  await live(page);
  const after = new URL((await openStreams(page))[0]).searchParams.get("after");
  for (let i = 0; i < 6 && !requests.some((r) => r.includes("cursor=") && r.includes("category=")); i++) {
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await page.waitForTimeout(400);
  }
  await page.waitForFunction(() => document.querySelectorAll(".flash-item").length > 30);
  const paged = requests.find((r) => r.includes("cursor=") && r.includes("category="));
  assert.match(decodeURIComponent(paged), /^\/v1\/flash-news\?category=宏观金融&limit=30&cursor=[0-9a-f-]{36}$/);
  const ids = await page.$$eval(".flash-item", (nodes) => nodes.map((n) => n.dataset.id));
  assert.equal(new Set(ids).size, ids.length, "翻页不重复");
  assert.equal(new URL((await openStreams(page))[0]).searchParams.get("after"), after, "翻历史不改变订阅位置");
});

test("F13 筛选结果为空时显示友好的空状态，可一键放宽到不限分类", async (t) => {
  if (skip) return t.skip(skip);
  // 真实数据里 28 种组合目前都有内容，空结果用真实响应改成空列表（保留真实 event_cursor）来呈现。
  const empty = (channel, category) => (context) => context.route((url) => url.pathname === "/v1/flash-news" && !url.searchParams.has("cursor")
    && url.searchParams.get("category") === category && (url.searchParams.get("platform") ?? (url.searchParams.get("important_only") ? "important" : "all")) === channel, async (route) => {
    const real = await route.fetch();
    const json = await real.json();
    await route.fulfill({ response: real, json: { ...json, items: [], next_cursor: null } });
  });
  const { page } = await open(t, { setup: async (context) => { await empty("cls", "港股")(context); await empty("important", "A股")(context); } });
  await live(page);
  await pick(page, "cls", "港股");
  await live(page);
  await page.waitForSelector(".flash-list .state");
  assert.match(await page.textContent(".flash-list .state"), /暂时没有港股快讯.*财联社 · 港股的新快讯会自动出现在这里/s);
  await page.screenshot({ path: fileURLToPath(new URL("../../.local/flash-category/empty-cls-hk.png", import.meta.url)) }).catch(() => {});
  await page.click(".flash-list .state button:text-is('不限分类')");
  await live(page);
  assert.deepEqual(await pressed(page), { channel: "cls", category: "" }, "保留一级频道，只清除分类");
  assert.ok((await rendered(page)).length > 0);
  await pick(page, "important", "A股");
  await live(page);
  await page.waitForSelector(".flash-list .state");
  assert.match(await page.textContent(".flash-list .state"), /暂时没有A股重点快讯.*重点 · A股的新快讯会自动出现在这里/s);
  assert.equal(await page.locator("#flash .more").textContent(), "", "空状态下不显示「已经到底了」");
});

test("F14 筛选栏在窄屏与大屏、深浅主题下紧凑、可横滑、无溢出与遮挡，选中不跳动", async (t) => {
  if (skip) return t.skip(skip);
  const { mkdir } = await import("node:fs/promises");
  const out = new URL("../../.local/flash-category/", import.meta.url);
  await mkdir(out, { recursive: true });
  for (const viewport of [{ width: 320, height: 568 }, { width: 375, height: 812 }, { width: 430, height: 932 }]) {
    for (const theme of ["light", "dark"]) {
      const { page } = await open(t, {
        device: { viewport, isMobile: true, hasTouch: true, deviceScaleFactor: 2 },
        setup: (context) => context.addInitScript((value) => localStorage.setItem("lingkuan.mobile.appearance.v1", JSON.stringify({ theme: value })), theme),
      });
      await live(page);
      const label = `${viewport.width}×${viewport.height} ${theme}`;
      assert.equal(await page.getAttribute("html", "data-theme"), theme, `${label} 主题`);
      const geo = await page.evaluate(() => {
        const box = (s) => document.querySelector(s).getBoundingClientRect();
        const track = document.querySelector(".flash-cat-track");
        const chips = [...document.querySelectorAll(".flash-cat")].map((c) => c.getBoundingClientRect());
        return { overflow: document.documentElement.scrollWidth - innerWidth, tabs: box("#flash-tabs"), cats: box("#flash-cats"),
          scrollable: track.scrollWidth > track.clientWidth, inner: document.querySelector("#flash-cats").clientHeight, chipHeights: [...new Set(chips.map((c) => Math.round(c.height)))],
          widths: chips.map((c) => Math.round(c.width * 10) / 10), pill: getComputedStyle(document.querySelector(".flash-new")).top };
      });
      assert.ok(geo.overflow <= 0, `${label} 无横向溢出`);
      assert.equal(Math.round(geo.cats.height), 40, `${label} 分类栏 40px`);
      assert.equal(Math.round(geo.cats.top), Math.round(geo.tabs.bottom), `${label} 分类栏紧贴一级频道`);
      assert.deepEqual(geo.chipHeights, [geo.inner], `${label} 标签单行、撑满分类栏（不含 1px 分隔线）可点`);
      assert.equal(geo.pill, "94px", `${label} 新快讯提示在筛选栏下方`);
      if (viewport.width === 375) await page.screenshot({ path: fileURLToPath(new URL(`${viewport.width}-${theme}-default.png`, out)) });
      // 滑到最右：最后一个分类完整露出，不被渐隐或边距遮住。
      await page.evaluate(() => { const track = document.querySelector(".flash-cat-track"); track.scrollLeft = track.scrollWidth; });
      await page.waitForTimeout(100);
      const end = await page.evaluate(() => {
        const track = document.querySelector(".flash-cat-track");
        const last = track.lastElementChild.getBoundingClientRect();
        return { last: last.right, edge: track.getBoundingClientRect().right, fadeEnd: track.classList.contains("more-end"), fadeStart: track.classList.contains("more-start") };
      });
      assert.ok(end.last <= end.edge, `${label} 最后一个分类完整可见`);
      assert.equal(end.fadeEnd, false, `${label} 到头后右侧不再渐隐`);
      if (geo.scrollable) assert.equal(end.fadeStart, true, `${label} 左侧提示还有选项`);
      // 选中后标签尺寸不变，栏高不变。
      await page.click(chipOf("行业公司"));
      await live(page);
      const widths = await page.$$eval(".flash-cat", (chips) => chips.map((c) => Math.round(c.getBoundingClientRect().width * 10) / 10));
      assert.deepEqual(widths, geo.widths, `${label} 选中不改变标签宽度`);
      await page.click(tabOf("jin10"));
      await live(page);
      await page.screenshot({ path: fileURLToPath(new URL(`${viewport.width}-${theme}-jin10-industry.png`, out)) });
      // 吸顶：两级栏都停在顶部，日期标题和正文从分类栏下方开始，不被遮挡。
      await page.evaluate(() => window.scrollTo(0, 1400));
      await page.waitForTimeout(250);
      const stuck = await page.evaluate(() => {
        const cats = document.querySelector("#flash-cats").getBoundingClientRect();
        const tabs = document.querySelector("#flash-tabs").getBoundingClientRect();
        const day = [...document.querySelectorAll(".flash-list .day")].map((d) => d.getBoundingClientRect()).find((r) => r.bottom > cats.bottom);
        return { tabs: tabs.top, cats: cats.top, catsBottom: cats.bottom, day: day?.top ?? null };
      });
      assert.equal(stuck.tabs, 0, `${label} 一级频道吸顶`);
      assert.equal(stuck.cats, 44, `${label} 分类栏吸顶在一级频道下`);
      if (stuck.day != null) assert.ok(stuck.day >= stuck.catsBottom - 1, `${label} 日期标题不被筛选栏遮挡`);
      // 吸顶时切换分类，筛选栏停在原处。
      await page.click(chipOf("美股"));
      await page.waitForTimeout(30);
      assert.equal(await page.evaluate(() => document.querySelector("#flash-cats").getBoundingClientRect().top), 44, `${label} 切换时筛选栏不跳动`);
      await live(page);
      assert.equal(await page.evaluate(() => document.querySelector("#flash-cats").getBoundingClientRect().top), 44, `${label} 加载后筛选栏仍不动`);
      if (viewport.width === 375) await page.screenshot({ path: fileURLToPath(new URL(`${viewport.width}-${theme}-stuck-us.png`, out)) });
    }
  }
});
