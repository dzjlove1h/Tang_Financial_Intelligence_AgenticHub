// PC 快讯管理页的浏览器验收：方程式新闻（eqn，#/sources?platform=eqn）。
// 1. 隔离环境（tests/pc/flash-mock.mjs）：三路频道健康的三种场景；参数只列 public_rest 适用项、只提交改动项；
//    启停、同步、补采、异常重试与关闭只作用于方程式新闻。所有写操作只发往本进程里的模拟中台。
// 2. 真实中台（默认 http://127.0.0.1:18761）：只读。页面上的状态、三路频道、参数与统计和中台返回一致；
//    浏览器层拦截一切非 GET 请求，即使误点也到不了线上采集；确认框只点取消。
// 运行：$env:MOBILE_PLAYWRIGHT='<playwright 目录>'; node --test tests/pc/flash-browser.test.mjs
// 截图：设置 PC_SHOTS=<目录>（例如 .local/eqn）时保存浅色、深色整页图。
import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { createPcServer } from "../../scripts/serve-pc.mjs";
import { createFlashMock } from "./flash-mock.mjs";
import { eqnChannels, flashOptionsFor, flashStatsOf, flashStatus, officialLatency } from "../../web/pc/model.mjs";

const UPSTREAM = process.env.DATA_PLATFORM_URL || "http://127.0.0.1:18761";
const SHOTS = process.env.PC_SHOTS || null;
const WAIT = 120000;
const REST_KEYS = flashOptionsFor("eqn").map((o) => o.key);
const DOM_ONLY = ["poll_ms", "connect_seconds", "jin10_categories", "category_interval_seconds", "collector_type"];
const require = createRequire(import.meta.url);
let chromium = null;
try { ({ chromium } = require(process.env.MOBILE_PLAYWRIGHT || "playwright")); } catch { /* 没装 Playwright 时跳过 */ }
let browser, skip = null, real = null, realSkip = null;

before(async () => {
  if (!chromium) { skip = "没有找到 Playwright（设置 MOBILE_PLAYWRIGHT）"; return; }
  browser = await chromium.launch({ args: ["--no-proxy-server"] });
  try {
    const res = await fetch(`${UPSTREAM}/v1/collectors/eqn/settings`, { signal: AbortSignal.timeout(30000) });
    if (!res.ok) throw new Error(String(res.status));
    const server = createPcServer({ upstream: UPSTREAM, token: process.env.PC_API_TOKEN?.trim() || undefined }).listen(0, "127.0.0.1");
    await once(server, "listening");
    real = { server, base: `http://127.0.0.1:${server.address().port}` };
  } catch (error) { realSkip = `连不上数据中台 ${UPSTREAM}：${error.message}`; }
});
after(async () => { await browser?.close(); real?.server.close(); });

// 每个用例一套独立的模拟中台 + PC 服务，互不影响。
async function isolated(t, options = {}) {
  const mock = createFlashMock({ settleMs: 300, ...options });
  mock.server.listen(0, "127.0.0.1");
  await once(mock.server, "listening");
  const pc = createPcServer({ upstream: `http://127.0.0.1:${mock.server.address().port}` }).listen(0, "127.0.0.1");
  await once(pc, "listening");
  t.after(async () => {
    pc.closeAllConnections(); mock.server.closeAllConnections();
    await new Promise((r) => pc.close(r)); await new Promise((r) => mock.server.close(r));
  });
  return { mock, base: `http://127.0.0.1:${pc.address().port}` };
}

// 打开方程式新闻管理页，等各区块加载完。guard=true 时浏览器层拦截一切非 GET 请求。
async function openFlash(t, base, { theme = "light", width = 1440, height = 900, guard = false } = {}) {
  const context = await browser.newContext({ viewport: { width, height }, colorScheme: theme });
  t.after(() => context.close());
  const page = await context.newPage();
  page.setDefaultTimeout(WAIT);
  const writes = [], errors = [], seen = { settings: [], stats: [] };
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (r) => { if (!["GET", "HEAD"].includes(r.method())) writes.push(`${r.method()} ${new URL(r.url()).pathname}`); });
  if (guard) await page.route("**/*", (route) => (["GET", "HEAD"].includes(route.request().method()) ? route.continue() : route.abort("blockedbyclient")));
  page.on("response", async (r) => {
    const u = new URL(r.url());
    if (r.request().method() !== "GET" || !r.ok()) return;
    if (u.pathname === "/v1/collectors/eqn/settings") seen.settings.push(await r.json().catch(() => null));
    if (u.pathname === "/v1/flash-news/stats" && u.searchParams.get("platform") === "eqn" && !u.searchParams.has("start_time")) seen.stats.push(await r.json().catch(() => null));
  });
  await page.goto(`${base}/?theme=${theme}#/sources?platform=eqn`, { timeout: WAIT });
  await page.waitForSelector('[data-block="status"] .flash-status');
  await page.waitForSelector('[data-block="stats"] .flash-tiles, [data-block="stats"] .empty');
  await page.waitForSelector('[data-block="runs"] .section-head');
  await page.waitForSelector('[data-block="failures"] table, [data-block="failures"] .callout');
  await page.waitForSelector('[data-config] input[name="poll_seconds"]');
  return { page, writes, errors, seen };
}
const text = async (page, selector) => ((await page.locator(selector).first().textContent()) ?? "").trim();
const texts = async (locator) => (await locator.allTextContents()).map((s) => s.trim());
async function confirm(page, expect, button = "ok") {
  const dialog = page.locator("#dialog[open]");
  await dialog.waitFor();
  const body = await dialog.textContent();
  for (const re of expect) assert.match(body, re);
  await dialog.locator(`button[value="${button}"]`).click();
  await page.locator("#dialog[open]").waitFor({ state: "detached" }).catch(() => {});
  return body;
}
const statusIs = (page, want, timeout = 30000) => page.waitForFunction((w) => document.querySelector(".flash-now .tag")?.textContent === w, want, { timeout });
// 页面不出现横向溢出：管理页、三路卡片与右侧参数栏。
async function noOverflow(page) {
  return page.evaluate(() => [".flash-page", ".eqn-channels", ".eqn-channel", ".inspector", ".flash-tiles"].flatMap((s) => [...document.querySelectorAll(s)])
    .filter((n) => n.scrollWidth > n.clientWidth + 1).map((n) => n.className));
}
async function shoot(page, name, { full = true } = {}) {
  if (!SHOTS) return;
  await mkdir(SHOTS, { recursive: true });
  const size = page.viewportSize();
  if (full) {
    const h = await page.evaluate(() => Math.max(document.querySelector(".flash-page")?.scrollHeight ?? 0, document.querySelector(".inspector")?.scrollHeight ?? 0));
    await page.setViewportSize({ width: size.width, height: Math.min(Math.max(size.height, h + 4), 4000) });
    await page.waitForTimeout(250);
  }
  await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  if (full) await page.setViewportSize(size);
}

test("隔离环境·三路正常：七个平台可切换，只列方程式新闻适用的参数与指标，任务与异常按三路频道说明", { timeout: 300000 }, async (t) => {
  if (skip) return t.skip(skip);
  const { base } = await isolated(t);
  const { page, writes, errors } = await openFlash(t, base);
  assert.deepEqual(await texts(page.locator("#pf option")), ["公众号", "小红书", "抖音", "X", "财联社电报", "金十数据", "方程式新闻"]);
  assert.equal(await page.locator("#pf").inputValue(), "eqn");
  assert.equal(await text(page, ".flash-page h1"), "方程式新闻");
  assert.match(await text(page, ".flash-page .head .sub"), /加密货币行情异动.*三路公开接口.*财经电报 › 加密货币/);
  assert.equal(await page.locator('.rail a.nav[href="#/sources?platform=eqn"]').count(), 1, "左侧平台导航有方程式新闻");

  // 运行状态：接口轮询的说法，没有「连接时间」「断点」。
  assert.equal(await text(page, ".flash-now .tag"), "运行中");
  assert.equal(await text(page, ".flash-now p"), "三路频道按轮询间隔检查，关闭运营台不影响");
  assert.deepEqual(await texts(page.locator('[data-block="status"] > dl.flash-facts dt')),
    ["期望", "实际", "健康", "最近心跳", "最近接收", "开始轮询", "进程启动", "已运行", "下次重试", "连续失败", "最近错误", "基线起点", "限流至", "代数"]);
  assert.match(await text(page, '[data-block="status"] > p.hint'), /304 或空结果也是一次正常检查.*不按最新一条的发布时间判断/);

  // 三路频道：顺序、名称、上游原名、健康与全部字段；时间精确到秒。
  const cards = page.locator(".eqn-channel");
  assert.equal(await cards.count(), 3);
  assert.deepEqual(await cards.evaluateAll((n) => n.map((c) => c.dataset.channel)), ["pricechange", "oi", "major"]);
  assert.deepEqual(await texts(cards.locator("header b")), ["价格异动", "OI 异动", "重大行情"]);
  assert.deepEqual(await texts(cards.locator("header .tag")), ["正常", "正常", "正常"]);
  assert.deepEqual(await texts(cards.locator("header small")), ["上游「价格异动」", "上游「OI价格异动」", "上游「加密重大行情」"]);
  for (let i = 0; i < 3; i++) {
    const card = cards.nth(i);
    assert.deepEqual(await texts(card.locator("dt")), ["最近检查", "最近成功", "最新发布", "最近入库", "检查", "连续失败", "最近错误", "下次重试", "补缺口"]);
    const dd = await texts(card.locator("dd"));
    assert.match(dd[0], /^今天 \d{2}:\d{2}:\d{2}304 无变化$/);
    assert.match(dd[2], /\d{2}:\d{2}:\d{2}编号 \d+$/);
    assert.match(dd[4], /^388 次304 无变化 383 次$/);
    assert.deepEqual([dd[5], dd[6], dd[7], dd[8]], ["0", "无", "—", "无"]);
  }

  // 参数：只有 public_rest 适用的项，轮询间隔在最前，没有页面类参数。
  assert.deepEqual(await page.locator("[data-config] input").evaluateAll((n) => n.map((i) => i.name)), REST_KEYS);
  for (const k of DOM_ONLY) assert.equal(await page.locator(`[data-config] [name="${k}"]`).count(), 0, k);
  assert.match(await text(page, ".insp-head .sub"), /方程式新闻 · 模式 公开 REST 接口轮询/);
  assert.match(await text(page, ".flash-opt"), /^轮询间隔5–60 秒/);
  const restart = await texts(page.locator(".inspector .callout code"));
  assert.ok(restart.includes("DP_FLASH_ORG_ID") && !restart.includes("DP_FLASH_BROWSER"), restart.join(","));

  // 统计：新增拆实时与补采，实时延迟只看实时样本；没有重点和页面观察指标。
  assert.deepEqual(await texts(page.locator(".flash-tile > span")), ["新增", "实时延迟", "更正", "入库耗时 P95", "重复", "失败"]);
  assert.match(await text(page, ".flash-tile:nth-child(1) small"), /^实时 \d+ · 补采 \d+$/);
  assert.equal(await text(page, ".flash-tile:nth-child(2) b"), "3811 毫秒");
  assert.equal(await text(page, ".flash-tile:nth-child(2) small"), "官方发布至入库，实时样本 2 个");
  const stats = await text(page, '[data-block="stats"]');
  assert.match(stats, /重点上游不提供/);
  assert.doesNotMatch(stats, /页面至入库|占新增/);

  // 同步与补采、任务记录、异常：按三路接口说明，阶段写成频道名。
  assert.equal(await text(page, "[data-sync]"), "同步三路频道");
  assert.match(await text(page, '[data-block="runs"] .note'), /^常驻轮询、手动同步和区间补采/);
  assert.match(await text(page, ".flash-runs tbody tr td"), /^常驻轮询/);
  const rows = page.locator(".flash-failures tbody tr");
  assert.deepEqual((await texts(rows.locator("td:nth-child(2)"))).sort(), ["OI 异动频道", "重大行情频道"].sort());
  const oi = rows.filter({ hasText: "OI 异动频道" }), major = rows.filter({ hasText: "重大行情频道" });
  assert.match(await oi.textContent(), /方程式新闻接口返回 503/);
  assert.equal(await oi.locator("[data-retry]").count(), 1, "可重试的给重试");
  assert.match(await major.textContent(), /找不到断点对应的异动，缺口无法核实/);
  assert.equal(await major.locator("[data-retry]").count(), 0, "不可重试的只能关闭");
  assert.equal(await major.locator("[data-close]").count(), 1);

  assert.deepEqual(await noOverflow(page), []);
  assert.deepEqual(writes, [], "只读打开不发写请求");
  assert.deepEqual(errors, []);
  await shoot(page, "pc-eqn-mock-healthy-light");
  // 深色主题与常见宽度：三路卡片不溢出；窗格宽时三列并排，窄时纵向排列。
  for (const [width, theme, cols] of [[1920, "dark", 3], [1440, "dark", 3], [1280, "light", 1], [1024, "light", 1]]) {
    const { page: p } = await openFlash(t, base, { width, theme });
    assert.deepEqual(await noOverflow(p), [], `${width} ${theme}`);
    const columns = await p.locator(".eqn-channels").evaluate((n) => getComputedStyle(n).gridTemplateColumns.split(" ").length);
    assert.equal(columns, cols, `${width}px 时三路卡片 ${cols} 列`);
    if (width === 1440) await shoot(p, "pc-eqn-mock-healthy-dark");
  }
});

test("隔离环境·部分频道异常与上游限流：平台汇总写明哪一路、为什么，限流显示到何时", { timeout: 300000 }, async (t) => {
  if (skip) return t.skip(skip);
  const { mock, base } = await isolated(t, { eqnScenario: "degraded" });
  const { page, errors } = await openFlash(t, base);
  assert.equal(await text(page, ".flash-now .tag"), "部分频道异常");
  assert.equal(await page.locator(".flash-now .tag.bad").count(), 1);
  assert.equal(await text(page, ".flash-now p"), "OI 异动连续失败 4 次；重大行情有缺口待补");
  const facts = await texts(page.locator('[data-block="status"] > dl.flash-facts dd'));
  assert.equal(facts[2], "部分频道异常");
  const card = (key) => page.locator(`.eqn-channel[data-channel="${key}"]`);
  assert.equal(await text(page, '.eqn-channel[data-channel="pricechange"] header .tag'), "正常");
  assert.equal(await card("pricechange").locator(".why").count(), 0);
  assert.equal(await card("oi").locator("header .tag").textContent(), "异常");
  assert.equal(await card("oi").locator(".why").textContent(), "连续失败 4 次");
  const oi = await card("oi").textContent();
  assert.match(oi, /HTTP 503/);
  assert.match(oi, /连续失败4/);
  assert.match(oi, /最近错误方程式新闻接口返回 503eqn_http_503/);
  assert.match(oi, /下次重试今天 \d{2}:\d{2}:\d{2}/);
  assert.equal(await card("major").locator(".why").textContent(), "有缺口待补");
  assert.match(await card("major").textContent(), /补缺口正在补缺口/);
  // 左侧导航：徽标用短文字不折行，完整状态在 title。
  const nav = page.locator('.rail a.nav[href="#/sources?platform=eqn"]');
  assert.equal(await nav.locator(".count").textContent(), "频道异常");
  assert.equal(await nav.getAttribute("title"), "方程式新闻：部分频道异常");
  assert.ok(await nav.evaluate((n) => n.getBoundingClientRect().height <= 40), "导航项保持一行");
  await shoot(page, "pc-eqn-mock-degraded", { full: false });

  mock.scenario("rate_limited");
  await page.locator("[data-refresh]").click();
  await statusIs(page, "上游限流");
  assert.match(await text(page, ".flash-now p"), /^上游返回 429，今天 \d{2}:\d{2} 前暂停请求，到点自动恢复$/);
  const limited = await texts(page.locator('[data-block="status"] > dl.flash-facts dd'));
  assert.equal(limited[2], "上游限流");
  assert.match(limited.at(-2), /^今天 \d{2}:\d{2}$/, "限流至");
  assert.deepEqual(await texts(page.locator(".eqn-channel header .tag")), ["上游限流", "上游限流", "上游限流"]);
  for (const key of ["pricechange", "oi", "major"]) assert.match(await card(key).textContent(), /上游限制访问频率（429）eqn_http_429/);
  // 三张卡片的字段起点对齐，不因状态文字长短错位。
  const tops = await page.locator(".eqn-channel dl.facts").evaluateAll((ns) => ns.map((n) => Math.round(n.getBoundingClientRect().top)));
  assert.equal(new Set(tops).size, 1, tops.join(","));
  await shoot(page, "pc-eqn-mock-rate-limited", { full: false });

  mock.scenario("healthy");
  await page.locator("[data-refresh]").click();
  await statusIs(page, "运行中");
  assert.deepEqual(await texts(page.locator(".eqn-channel header .tag")), ["正常", "正常", "正常"]);
  assert.deepEqual(errors, []);
});

test("隔离环境·参数：轮询间隔越界即提示且不能保存；保存只提交改动项并带上当前开关；其他两路参数不变", { timeout: 300000 }, async (t) => {
  if (skip) return t.skip(skip);
  const { mock, base } = await isolated(t);
  const { page, errors } = await openFlash(t, base);
  const poll = page.locator('[data-config] input[name="poll_seconds"]');
  const save = page.locator("[data-save]");
  assert.equal(await poll.inputValue(), "10");
  assert.ok(await save.isDisabled());
  for (const bad of ["4", "61"]) {
    await poll.fill(bad);
    assert.equal(await text(page, '[data-err="poll_seconds"]'), "范围 5–60");
    assert.equal(await poll.getAttribute("aria-invalid"), "true");
    assert.ok(await save.isDisabled());
    assert.equal(await text(page, "[data-save-note]"), "有参数不在允许范围内");
  }
  await poll.fill("15");
  assert.equal(await text(page, '[data-err="poll_seconds"]'), "");
  assert.equal(await text(page, "[data-save-note]"), "改了 1 项，保存时只提交这些");
  await save.click();
  await confirm(page, [/保存方程式新闻采集参数/, /轮询间隔：10 → 15 秒/, /轮询间隔从下一轮检查开始/]);
  await page.waitForFunction(() => document.querySelector('[data-config] input[name="poll_seconds"]')?.value === "15" && document.querySelector("[data-save-note]")?.textContent === "未改动");
  assert.deepEqual(mock.log.filter((l) => l.method === "PUT"), [{ p: "eqn", method: "PUT", body: { enabled: true, options: { poll_seconds: 15 } } }]);
  assert.equal(mock.flash.eqn.options.timeout_seconds, 8, "其他参数保持原值");
  assert.equal(mock.flash.cls.options.poll_ms, 100, "财联社参数不变");
  assert.equal(mock.flash.jin10.options.poll_ms, 100, "金十参数不变");
  // 撤销改动：回到中台的实际值，不发请求。
  await poll.fill("20");
  await page.locator("[data-reset]").click();
  assert.equal(await page.locator('[data-config] input[name="poll_seconds"]').inputValue(), "15");
  assert.equal(mock.log.filter((l) => l.method === "PUT").length, 1);
  assert.deepEqual(errors, []);
});

test("隔离环境·启停、同步、补采与异常处理：确认框写明只作用于方程式新闻；202 后跟踪实际状态；其他两路不受影响", { timeout: 300000 }, async (t) => {
  if (skip) return t.skip(skip);
  const { mock, base } = await isolated(t);
  const { page, errors } = await openFlash(t, base);
  const posts = () => mock.log.filter((l) => l.method === "POST");

  await page.locator('[data-cmd="pause"]').click();
  await confirm(page, [/暂停方程式新闻/, /停止轮询/, /只作用于方程式新闻，其他平台不受影响/]);
  await statusIs(page, "已暂停");
  assert.equal(await text(page, ".flash-now p"), "暂停中，已停止轮询，进程待命");
  assert.deepEqual(await texts(page.locator(".eqn-channel header .tag")), ["已暂停", "已暂停", "已暂停"], "不期望运行时三路频道取进程状态");
  assert.ok(await page.locator('[data-cmd="resume"]').isEnabled());
  await page.locator('[data-cmd="resume"]').click();
  await confirm(page, [/恢复方程式新闻/, /三路频道各自的断点/]);
  await statusIs(page, "运行中");
  // 取消不发请求。
  await page.locator('[data-cmd="stop"]').click();
  await confirm(page, [/停止方程式新闻/, /只作用于方程式新闻/], "cancel");
  assert.deepEqual(posts().map((l) => [l.p, l.body.action]), [["eqn", "pause"], ["eqn", "resume"]]);
  assert.equal(mock.flash.cls.state, "running");
  assert.equal(mock.flash.jin10.state, "running");

  // 同步三路频道：新的 operation_id，按任务 ID 跟踪到成功。
  await page.locator("[data-sync]").click();
  await confirm(page, [/方程式新闻同步三路频道/, /按三路接口分页核对/, /只作用于方程式新闻/]);
  await page.waitForFunction(() => /同步三路频道：成功/.test(document.querySelector('[data-block="recover"] [data-last]')?.textContent ?? ""), null, { timeout: 60000 });
  const sync = posts().filter((l) => l.body.action === "sync");
  assert.equal(sync.length, 1);
  assert.match(sync[0].body.operation_id, /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);

  // 区间补采：超过 recovery_seconds 只提示不提交；合规区间带时区提交。
  const form = page.locator("[data-backfill]");
  const local = (ms) => new Date(ms - new Date(ms).getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const end = Math.floor(Date.now() / 60000) * 60000 - 60000;
  await form.locator('[name="start"]').fill(local(end - 2 * 3600000));
  await form.locator('[name="end"]').fill(local(end));
  await form.locator("button").click();
  assert.match(await text(page, "[data-range-error]"), /跨度不能超过单次补采上限 1 小时/);
  assert.equal(posts().filter((l) => l.body.action === "backfill").length, 0);
  await form.locator('[name="start"]').fill(local(end - 1800000));
  await form.locator("button").click();
  await confirm(page, [/方程式新闻区间补采/, /按三路接口分页核对/]);
  // 模拟中台的补采按设计以 failed 结束（区间无法完全核实，同时记一条异常）：页面如实显示失败，并说明缺口在异常里。
  await page.waitForFunction(() => /区间补采：失败/.test(document.querySelector('[data-block="recover"] [data-last]')?.textContent ?? ""), null, { timeout: 60000 });
  assert.match(await text(page, '[data-block="recover"] [data-last]'), /新增 1，.*即使补入了一部分也会标失败，缺口见下方异常/);
  await page.waitForFunction(() => [...document.querySelectorAll(".flash-failures tbody tr")].some((r) => r.textContent.includes("无法核实整个补采区间")));
  const backfill = posts().filter((l) => l.body.action === "backfill");
  assert.equal(backfill.length, 1);
  assert.match(backfill[0].body.start_time, /Z$/);
  assert.equal(Date.parse(backfill[0].body.end_time) - Date.parse(backfill[0].body.start_time), 1800000);
  assert.notEqual(backfill[0].body.operation_id, sync[0].body.operation_id);

  // 异常：可重试的重试，不可重试的确认后关闭；failure_id 原样提交。
  const rows = page.locator(".flash-failures tbody tr");
  const retryId = await rows.filter({ hasText: "OI 异动频道" }).locator("[data-retry]").getAttribute("data-retry");
  await rows.filter({ hasText: "OI 异动频道" }).locator("[data-retry]").click();
  await confirm(page, [/重试方程式新闻异常/, /方程式新闻接口返回 503/]);
  await page.waitForFunction((id) => !document.querySelector(`[data-retry="${id}"]`), retryId);
  const closeId = await rows.filter({ hasText: "重大行情频道" }).locator("[data-close]").getAttribute("data-close");
  await rows.filter({ hasText: "重大行情频道" }).locator("[data-close]").click();
  await confirm(page, [/关闭方程式新闻异常/, /不代表数据已经补齐/]);
  await page.waitForFunction((id) => !document.querySelector(`[data-close="${id}"]`), closeId);
  assert.deepEqual(posts().filter((l) => ["retry", "close"].includes(l.body.action)).map((l) => [l.p, l.body.action, l.body.failure_id]),
    [["eqn", "retry", retryId], ["eqn", "close", closeId]]);
  assert.ok(posts().every((l) => l.p === "eqn"), "所有命令都只发给方程式新闻");
  assert.deepEqual(errors, []);
});

// ── 真实中台：只读 ──
// 页面每 10 秒静默重读设置；比对时取页面最近一次读到的数据，不一致就等下一轮再比，最多三轮。
async function settle(page, check) {
  let last;
  for (let round = 0; round < 3; round++) {
    try { await check(); return; } catch (error) { last = error; await page.waitForTimeout(11000); }
  }
  throw last;
}

test("真实中台·只读：方程式新闻管理页的状态、三路频道、参数与统计和中台返回一致；不发出任何写请求", { timeout: 600000 }, async (t) => {
  if (skip) return t.skip(skip);
  if (realSkip) return t.skip(realSkip);
  const { page, writes, errors, seen } = await openFlash(t, real.base, { guard: true });
  await settle(page, async () => {
    const s = seen.settings.at(-1);
    assert.ok(s, "页面读到了中台设置");
    assert.equal(s.options?.mode, "public_rest");
    assert.equal(await text(page, ".flash-now .tag"), flashStatus(s).text);
    const want = eqnChannels(s);
    assert.equal(want.length, 3, "中台设置里有三路频道");
    const cards = page.locator(".eqn-channel");
    assert.deepEqual(await texts(cards.locator("header b")), ["价格异动", "OI 异动", "重大行情"]);
    assert.deepEqual(await texts(cards.locator("header .tag")), want.map((c) => c.text));
    assert.deepEqual(await texts(cards.locator("header small")), want.map((c) => `上游「${c.native}」`));
    for (let i = 0; i < 3; i++) {
      const dd = await texts(cards.nth(i).locator("dd"));
      assert.match(dd[4], new RegExp(`^${want[i].checks.toLocaleString("zh-CN")} 次`));
      assert.equal(dd[5], want[i].failures.toLocaleString("zh-CN"));
    }
  });
  const s = seen.settings.at(-1);
  // 参数：只有 public_rest 适用的项，值与中台一致。
  assert.deepEqual(await page.locator("[data-config] input").evaluateAll((n) => n.map((i) => i.name)), REST_KEYS);
  for (const o of flashOptionsFor("eqn")) assert.equal(await page.locator(`[data-config] [name="${o.key}"]`).inputValue(), String(s.options[o.key] ?? o.def), o.key);
  for (const k of DOM_ONLY) assert.equal(await page.locator(`[data-config] [name="${k}"]`).count(), 0, k);
  // 统计：与页面读到的今天统计一致；实时延迟只看实时样本。
  const raw = seen.stats.at(-1);
  assert.ok(raw, "页面读到了统计");
  const stats = flashStatsOf(raw, "eqn");
  assert.equal(await text(page, ".flash-tile:nth-child(1) b"), stats.added.toLocaleString("zh-CN"));
  assert.equal(await text(page, ".flash-tile:nth-child(2) b"), officialLatency(stats).text);
  assert.doesNotMatch(await text(page, '[data-block="stats"]'), /页面至入库/);
  // 任务记录与异常都只读方程式新闻自己的。
  const jobs = await (await fetch(`${UPSTREAM}/v1/collection-jobs?platform=eqn&limit=50`)).json();
  if (jobs.items?.some((j) => j.trigger === "stream")) assert.match(await text(page, '[data-block="runs"]'), /常驻轮询/);
  // 启停确认框只点取消。
  await page.locator('[data-cmd="pause"]').click();
  await confirm(page, [/暂停方程式新闻/, /只作用于方程式新闻，其他平台不受影响/], "cancel");
  assert.deepEqual(writes, [], "真实中台只读，没有任何写请求");
  assert.deepEqual(await noOverflow(page), []);
  assert.deepEqual(errors, []);
  await shoot(page, "pc-eqn-real-light");
  const dark = await openFlash(t, real.base, { theme: "dark", guard: true });
  await shoot(dark.page, "pc-eqn-real-dark");
  assert.deepEqual(dark.writes, []);
  t.diagnostic(`真实中台：${flashStatus(s).text}；三路 ${eqnChannels(s).map((c) => `${c.label}${c.text}（检查 ${c.checks} 次，304 ${c.notModified} 次）`).join("、")}；`
    + `今天新增 ${stats.added}，补采 ${stats.compensated}，实时延迟 ${officialLatency(stats).text}`);
});

test("真实中台·只读：总览里方程式新闻是第七个平台、实时快讯第三路，重点显示「不提供」", { timeout: 900000 }, async (t) => {
  if (skip) return t.skip(skip);
  if (realSkip) return t.skip(realSkip);
  const context = await browser.newContext({ viewport: { width: 1600, height: 1000 } });
  t.after(() => context.close());
  const page = await context.newPage();
  page.setDefaultTimeout(180000);
  const writes = [];
  await page.route("**/*", (route) => (["GET", "HEAD"].includes(route.request().method()) ? route.continue() : (writes.push(route.request().url()), route.abort("blockedbyclient"))));
  // 本机 CPU 常满载，总览偶尔整页读超时；读不到时重开再等一轮。
  let ok = false;
  for (let round = 0; round < 3 && !ok; round++) {
    await page.goto(`${real.base}/#/overview`, { timeout: 180000 });
    const shown = await page.waitForSelector(".t-platforms, .empty.error", { timeout: 180000 });
    ok = await shown.evaluate((n) => n.matches(".t-platforms"));
  }
  assert.ok(ok, "总览三次都没读到中台数据");
  const row = page.locator(".t-platforms tbody tr").filter({ hasText: "方程式新闻" });
  assert.equal(await row.count(), 1);
  assert.match(await row.textContent(), /加密货币行情异动/);
  await page.waitForSelector(".t-flash tbody tr");
  const flash = page.locator(".t-flash tbody tr");
  assert.deepEqual((await texts(flash.locator("td.main"))), ["财联社电报", "金十数据", "方程式新闻"]);
  assert.equal(await flash.nth(2).getAttribute("data-go"), "#/sources?platform=eqn");
  assert.equal((await texts(flash.nth(2).locator("td")))[3], "不提供");
  assert.deepEqual(writes, []);
  if (SHOTS) { await mkdir(SHOTS, { recursive: true }); await page.locator(".flash-ov").screenshot({ path: join(SHOTS, "pc-eqn-real-overview.png") }); }
});

test("旧版运营台服务：方程式新闻设置被拒时提示重启服务而不是没有权限；矮窗口里侧栏七个平台都在，Tang-Bot 不盖住列表", { timeout: 300000 }, async (t) => {
  if (skip) return t.skip(skip);
  const { base } = await isolated(t);
  const context = await browser.newContext({ viewport: { width: 1440, height: 737 } });
  t.after(() => context.close());
  const page = await context.newPage();
  page.setDefaultTimeout(WAIT);
  // 模拟启动后没重启的旧进程：它的白名单没有 eqn，自己回 404 {"code":"not_found"}，不带中台请求 ID。
  let stale = true;
  await page.route("**/v1/collectors/eqn/settings", (route) => (stale
    ? route.fulfill({ status: 404, contentType: "application/json; charset=utf-8", body: '{"code":"not_found"}' })
    : route.continue()));
  await page.goto(`${base}/#/sources?platform=eqn`);
  await page.waitForSelector('[data-block="status"] .empty.error');
  const restart = "运营台服务还是旧版本，没放行这个接口：重启 scripts/serve-pc.mjs 后再试";
  assert.equal(await text(page, '[data-block="status"] .empty b'), restart);
  assert.equal(await text(page, '.inspector .empty b'), restart);
  assert.doesNotMatch(await text(page, ".flash-page"), /没有权限/);
  await page.waitForFunction(() => document.querySelector('.rail a[href="#/sources?platform=eqn"] .count'));
  const nav = page.locator('.rail a[href="#/sources?platform=eqn"]');
  assert.equal(await nav.locator(".count").textContent(), "读不到");
  assert.equal(await nav.getAttribute("title"), "方程式新闻：读不到状态");
  // 侧栏：七个平台都在滚动区可见范围内，固定在底部的 Tang-Bot 在滚动区之外，不和任何一项重叠。
  const rail = await page.evaluate(() => {
    const r = (n) => n.getBoundingClientRect();
    const scroll = r(document.querySelector(".rail-scroll")), pin = r(document.querySelector(".rail-pin"));
    const items = [...document.querySelectorAll('.rail-scroll a[href^="#/sources?platform="]')].map((n) => ({ name: n.querySelector(".nav-label").textContent, top: r(n).top, bottom: r(n).bottom, badge: n.querySelector(".count") ? r(n.querySelector(".count")).height : 0 }));
    return { items, scrollBottom: scroll.bottom, pinTop: pin.top, pinInScroll: Boolean(document.querySelector(".rail-scroll .rail-pin")) };
  });
  assert.deepEqual(rail.items.map((i) => i.name), ["公众号", "小红书", "抖音", "X", "财联社电报", "金十数据", "方程式新闻"]);
  assert.equal(rail.pinInScroll, false, "Tang-Bot 不在滚动区里");
  assert.ok(rail.pinTop >= rail.scrollBottom - 0.5, "Tang-Bot 在滚动区下方");
  for (const i of rail.items) assert.ok(i.bottom <= rail.scrollBottom + 0.5, `${i.name} 在 737 高的窗口里不用滚动就能看到`);
  assert.ok(rail.items.every((i) => i.badge <= 24), "徽标不折行");
  // 重启后（白名单放行）点重新加载即恢复。
  stale = false;
  await page.locator('[data-block="status"] [data-act="reload"]').click();
  await page.waitForSelector(".eqn-channel");
  assert.equal(await text(page, ".flash-now .tag"), "运行中");
  await shoot(page, "pc-eqn-stale-recovered", { full: false });
});
