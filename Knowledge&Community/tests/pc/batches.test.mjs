// 采集总览「一键采集」：全关注采集批次（Data_Platform/docs/008「全关注采集批次」）。
// 1. 代理白名单只放行发起批次和按批次 ID 查进度的具体路径和参数，令牌只在服务端加；
// 2. 批次进度、结果、失败明细与跳过原因的整理（样本取自真实中台返回的字段）；
// 3. 浏览器连真实中台：每个平台行只有一个按钮，进度和结果在状态列，确认框写明账号数，关着的平台跳过并说明；只点取消，不触发采集。
import assert from "node:assert/strict";
import test, { before, after } from "node:test";
import { once } from "node:events";
import { createRequire } from "node:module";
import { createPcServer, matchRoute } from "../../scripts/serve-pc.mjs";
import {
  BATCH_PLATFORMS, batchView, batchCounts, batchResult, showBatch, batchPlan, batchFailuresOf, batchErrorText, batchWorkerState, skipText, sourceOf, reasonText,
} from "../../web/pc/model.mjs";

const BID = "8d21fc89-885c-47af-8a51-10af4efda508";
const SID = "c287829c-515d-4c61-ac0a-85c6e4969afc";
const JID = "5a7303eb-6fcb-4b25-a000-9bcdc0320dd6";
const u = (path) => new URL(path, "http://127.0.0.1");

test("白名单：四个文章平台的批次接口和按批次 ID 的进度，其余一律拒绝", () => {
  for (const pf of ["wechat", "xiaohongshu", "douyin", "x"]) assert.equal(matchRoute("POST", u(`/v1/collectors/${pf}/batches`)), "ok");
  assert.equal(matchRoute("POST", u("/v1/collectors/cls/batches")), null);
  assert.equal(matchRoute("POST", u("/v1/collectors/jin10/batches")), null);
  assert.equal(matchRoute("POST", u("/v1/collectors/weibo/batches")), null);
  assert.equal(matchRoute("GET", u("/v1/collectors/x/batches")), "method");
  assert.equal(matchRoute("POST", u("/v1/collectors/x/batches?force=1")), "query");
  assert.equal(matchRoute("GET", u("/v1/collection-batches?platform=xiaohongshu&limit=1")), "ok");
  assert.equal(matchRoute("GET", u("/v1/collection-batches?offset=1")), "query");
  assert.equal(matchRoute("POST", u("/v1/collection-batches")), "method");
  assert.equal(matchRoute("GET", u(`/v1/collection-batches/${BID}`)), "ok");
  assert.equal(matchRoute("DELETE", u(`/v1/collection-batches/${BID}`)), "method");
  assert.equal(matchRoute("GET", u("/v1/collection-batches/not-a-uuid")), null);
  // 页面不再提供批次重试，重试接口不转发。
  assert.equal(matchRoute("POST", u(`/v1/collection-batches/${BID}/retry`)), null);
  assert.equal(matchRoute("POST", u(`/v1/collection-batches/${BID}/cancel`)), null);
  assert.equal(matchRoute("POST", u(`/v1/collection-batches/${BID}/retry/extra`)), null);
  // 失败明细按批次查：只给这两个列表接口加了 batch_id。
  assert.equal(matchRoute("GET", u(`/v1/collection-jobs?batch_id=${BID}&status=failed&limit=200`)), "ok");
  assert.equal(matchRoute("GET", u(`/v1/collection-failures?batch_id=${BID}&unresolved_only=true&limit=200&offset=0`)), "ok");
  assert.equal(matchRoute("GET", u(`/v1/sources?batch_id=${BID}`)), "query");
});

async function withServer(options, run) {
  const calls = [];
  const fetcher = async (url, init) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify({ batch_id: BID }), { status: 202, headers: { "content-type": "application/json" } });
  };
  const server = createPcServer({ upstream: "http://127.0.0.1:18761", fetcher, ...options });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  try { await run(base, calls); } finally { await new Promise((resolve) => server.close(resolve)); }
}

test("代理：发起批次只接受同源 JSON，令牌由服务端加，请求体原样转发", async () => {
  await withServer({ token: "member-token" }, async (base, calls) => {
    const body = JSON.stringify({ operation_id: "d0234066-0e86-4427-b17f-b8f48b95a41c" });
    const post = (path, init = {}) => fetch(`${base}${path}`, { method: "POST", ...init, headers: { "Content-Type": "application/json", Origin: base, ...init.headers } });
    assert.equal((await post("/v1/collectors/xiaohongshu/batches", { body, headers: { Origin: "http://evil.test" } })).status, 403);
    assert.equal((await post("/v1/collectors/xiaohongshu/batches", { body, headers: { "Content-Type": "text/plain" } })).status, 415);
    assert.equal(calls.length, 0);
    const res = await post("/v1/collectors/xiaohongshu/batches", { body, headers: { Authorization: "Bearer from-page" } });
    assert.equal(res.status, 202);
    assert.equal(calls[0].url, "http://127.0.0.1:18761/v1/collectors/xiaohongshu/batches");
    assert.equal(calls[0].init.headers.Authorization, "Bearer member-token");
    assert.equal(calls[0].init.body.toString(), body);
    assert.equal((await post(`/v1/collection-batches/${BID}/retry`)).status, 404);
    assert.equal(calls.length, 1);
  });
});

// 2026-12-14 真实中台返回的公众号批次（GET /v1/collection-batches/{id}）。
const REAL = {
  batch_id: BID, platform: "wechat", operation_id: "1b14df15-37d7-45ba-9280-e98c8a4cbe28", collector_type: "weixinmp_v1",
  created_at: "2026-12-14T09:33:43.059488Z", enabled: false, worker_online: true, total: 55, skipped: 0, queued: 0, retrying: 0,
  running: 0, succeeded: 55, failed: 0, stored: 20, unchanged: 35, pending: 0, next_ready_at: null, elapsed_ms: 18128743,
  finished_at: "2026-12-14T14:35:51.802795Z", status: "succeeded", skipped_sources: [],
};

test("批次进度：结束的批次给成功（新内容/无变化），进行中的给排队、运行、成功、失败条数", () => {
  const done = batchView(REAL);
  assert.equal(done.active, false);
  assert.equal(done.text, "全部成功");
  assert.equal(done.ratio, 1);
  assert.equal(batchResult(done), "55 个账号全部成功：新内容 20，无变化 35");
  assert.deepEqual(batchCounts(done), ["成功 55（新内容 20，无变化 35）", "失败 0"]);

  const live = batchView({ ...REAL, status: "running", total: 5, pending: 3, queued: 2, running: 1, succeeded: 1, stored: 1, unchanged: 0, failed: 1, skipped: 0, finished_at: null });
  assert.equal(live.active, true);
  assert.equal(live.text, "采集中");
  assert.equal(live.done, 2);
  assert.equal(batchResult(live), "2/5 个账号已结束");
  assert.deepEqual(batchCounts(live), ["排队 2", "运行 1", "成功 1（新内容 1，无变化 0）", "失败 1"]);

  const partial = batchView({ ...REAL, status: "partial", total: 3, succeeded: 1, stored: 0, unchanged: 1, failed: 1, skipped: 1, skipped_sources: [{ source_id: SID, reason: "source_paused" }] });
  assert.equal(partial.text, "部分失败");
  assert.equal(partial.tone, "bad");
  assert.deepEqual(partial.skippedSources, [{ sourceId: SID, reason: "source_paused" }]);
  assert.equal(batchView({ ...REAL, status: "partial", total: 2, succeeded: 1, failed: 0, skipped: 1 }).text, "部分跳过");
  assert.equal(batchResult(batchView({ ...REAL, status: "empty", total: 0, succeeded: 0 })), "这个平台没有关注账号");
  assert.equal(batchView({ ...REAL, status: "worker_offline", pending: 1, queued: 1 }).text, "一键采集程序离线");
  assert.equal(batchView({ ...REAL, status: "paused", pending: 1, queued: 1 }).tone, "off");
  assert.equal(batchView({ ...REAL, status: "retrying", pending: 1, retrying: 1 }).text, "等待重试");
  assert.equal(batchView(null), null);
  assert.equal(batchView({ items: [] }), null);
});

test("刷新后恢复：进行中的一直显示，结束的显示 24 小时", () => {
  const done = batchView(REAL);
  assert.equal(showBatch(done, Date.parse("2026-12-15T08:00:00Z")), true);
  assert.equal(showBatch(done, Date.parse("2026-12-15T15:00:00Z")), false);
  assert.equal(showBatch(batchView({ ...REAL, pending: 1, queued: 1, status: "queued" }), Date.parse("2027-01-01T00:00:00Z")), true);
  assert.equal(showBatch(null), false);
});

test("发起前的计划：只数关注中的账号，开关关着、读不到开关、没有关注或已有批次在跑时跳过并说明", () => {
  const raw = (id, platform, extra = {}) => ({ id, platform, display_name: id, business_status: "active", scope: "organization", subscribed: true, ...extra });
  const sources = [raw("a", "xiaohongshu"), raw("b", "xiaohongshu", { business_status: "paused" }), raw("c", "xiaohongshu", { subscribed: false }), raw("d", "x")].map(sourceOf);
  sources[0].job = { status: "running" };
  assert.deepEqual(batchPlan({ id: "xiaohongshu", enabled: true }, sources), { platform: "xiaohongshu", followed: 2, inactive: 1, busy: 1, skip: null });
  assert.equal(batchPlan({ id: "wechat", enabled: false }, sources).skip, "平台开关关着");
  assert.equal(batchPlan({ id: "wechat", enabled: true, settingsError: new Error("x") }, sources).skip, "读不到平台开关");
  assert.equal(batchPlan({ id: "douyin", enabled: true }, sources).skip, "没有关注中的账号");
  assert.equal(batchPlan({ id: "x", enabled: true }, sources, { active: true }).skip, "已有一批正在进行");
  assert.equal(batchPlan({ id: "x", enabled: true }, sources, { active: false }).skip, null);
  assert.deepEqual(BATCH_PLATFORMS, ["wechat", "xiaohongshu", "douyin", "x"]);
});

test("失败明细：当前失败的任务配最近一次失败原因，仍在重试的也列出", () => {
  const jobs = [{ id: JID, source_id: SID, display_name: "外汇密探+", status: "failed", attempts: 3 }];
  const failures = [ // 按结束时间倒序
    { job_id: JID, attempt: 3, finished_at: "2026-12-14T10:15:06Z", errors: [{ stage: "discovery", reason: "weixinmp_search_timeout", retryable: true }], job_status: "failed", source_id: SID, display_name: "外汇密探+" },
    { job_id: JID, attempt: 2, finished_at: "2026-12-14T10:14:48Z", errors: [{ stage: "discovery", reason: "weixinmp_search_stale", retryable: true }], job_status: "failed", source_id: SID, display_name: "外汇密探+" },
    { job_id: "j2", attempt: 1, finished_at: "2026-12-14T10:10:00Z", errors: [{ stage: "detail", reason: "http_429", retryable: true }], job_status: "retrying", next_retry_at: "2026-12-14T10:20:00Z", source_id: "s2", display_name: "乙" },
    { job_id: "j3", attempt: 1, finished_at: "2026-12-14T10:00:00Z", errors: [{ stage: "detail", reason: "timeout", retryable: true }], job_status: "succeeded", source_id: "s3", display_name: "丙" },
  ];
  const rows = batchFailuresOf(jobs, failures);
  assert.equal(rows.length, 2);
  assert.deepEqual([rows[0].name, rows[0].reason, rows[0].stage, rows[0].attempts, rows[0].failedAttempts], ["外汇密探+", "weixinmp_search_timeout", "discovery", 3, 2]);
  assert.deepEqual([rows[1].name, rows[1].status, rows[1].nextRetryAt], ["乙", "retrying", "2026-12-14T10:20:00Z"]);
  assert.equal(batchFailuresOf([{ id: "j9", source_id: "s9", status: "failed", attempts: 1 }], [])[0].reason, null);
});

test("批次接口的错误码给出可操作的说明", () => {
  assert.match(batchErrorText({ status: 409, code: "platform_disabled" }), /平台开关关着/);
  assert.match(batchErrorText({ status: 503, code: "collection_worker_offline" }), /run_collection_batches/);
  assert.match(batchErrorText({ status: 409, code: "batch_in_progress" }), /已有一批/);
  assert.match(batchErrorText({ status: 404, code: "not_found" }), /重启 scripts\/serve-pc\.mjs/);
  assert.equal(batchErrorText({ status: 422, code: "whatever" }), null);
  assert.equal(skipText("admin_required"), "企业公共来源需要管理员发起");
  assert.equal(skipText("weixinmp_busy"), "本机微信正忙");
  // 2026-12-15 实测批次里的失败代码。
  assert.match(reasonText("login_required"), /登录/);
  assert.equal(reasonText("no_new_visible_cards"), "主页上没读到新作品");
  assert.match(reasonText("x_profile_format"), /格式/);
  assert.equal(reasonText("weixinmp_exit_1"), "公众号采集程序异常退出（1）");
  assert.equal(reasonText("weixinmp_profile_cache_stale"), "主页快照过期");
});

test("一键采集程序：按批次数据里的 worker_online 和发起被拒判断在不在，没发起过的平台算读不到", () => {
  const names = { wechat: "公众号", xiaohongshu: "小红书", douyin: "抖音", x: "X" };
  const seen = (entries) => new Map(Object.entries(entries).map(([pf, online]) => [pf, { online, at: 0 }]));
  assert.deepEqual(batchWorkerState(new Map(), names), { tone: "off", text: "读不到", note: "还没发起过一键采集，发起一次后才能知道它在不在", offline: [], unknown: BATCH_PLATFORMS });
  const up = batchWorkerState(seen({ wechat: true, xiaohongshu: true, douyin: true, x: true }), names);
  assert.equal(up.tone, "ok");
  assert.equal(up.note, "四个平台都可以发起");
  assert.equal(batchWorkerState(seen({ wechat: true, x: true }), names).note, "公众号、X 可以发起；小红书、抖音还没发起过，读不到");
  const down = batchWorkerState(seen({ wechat: false, xiaohongshu: false, douyin: false, x: false }), names);
  assert.deepEqual([down.tone, down.text, down.note], ["bad", "未运行", "点「一键采集」会被中台拒绝"]);
  const part = batchWorkerState(seen({ wechat: false, xiaohongshu: true, douyin: true, x: true }), names);
  assert.deepEqual([part.text, part.note, part.offline], ["部分离线", "公众号的一键采集会被中台拒绝", ["wechat"]]);
  // 批次数据里的 worker_online：缺省按在线，明确 false 才算离线
  assert.equal(batchView({ ...REAL, worker_online: false }).workerOnline, false);
  assert.equal(batchView({ ...REAL, worker_online: undefined }).workerOnline, true);
});

// ── 浏览器：真实中台，只读 ──
const UPSTREAM = process.env.DATA_PLATFORM_URL || "http://127.0.0.1:18761";
const WAIT = 180000;
const require = createRequire(import.meta.url);
let chromium = null;
try { ({ chromium } = require(process.env.MOBILE_PLAYWRIGHT || "playwright")); } catch { /* 没装 Playwright 时跳过浏览器部分 */ }
let browser, server, base, skip = null, facts = null;

before(async () => {
  if (!chromium) { skip = "没有找到 Playwright（设置 MOBILE_PLAYWRIGHT）"; return; }
  try {
    const read = async (path) => {
      const res = await fetch(`${UPSTREAM}${path}`, { signal: AbortSignal.timeout(60000) });
      if (!res.ok) throw new Error(`${path} ${res.status}`);
      return res.json();
    };
    const [sources, ...settings] = await Promise.all([read("/v1/sources?include_latest=true"), ...BATCH_PLATFORMS.map((pf) => read(`/v1/collectors/${pf}/settings`))]);
    const batches = await Promise.all(BATCH_PLATFORMS.map((pf) => read(`/v1/collection-batches?platform=${pf}&limit=1`)));
    facts = Object.fromEntries(BATCH_PLATFORMS.map((pf, i) => [pf, {
      enabled: settings[i].enabled === true,
      followed: sources.filter((s) => s.platform === pf && s.subscribed !== false).length,
      latest: batchView(batches[i].items?.[0]),
    }]));
  } catch (error) { skip = `连不上数据中台 ${UPSTREAM}：${error.message}`; return; }
  server = createPcServer({ upstream: UPSTREAM, token: process.env.PC_API_TOKEN?.trim() || undefined }).listen(0, "127.0.0.1");
  await once(server, "listening");
  base = `http://127.0.0.1:${server.address().port}`;
  browser = await chromium.launch({ args: ["--no-proxy-server"] });
});
after(async () => { await browser?.close(); server?.close(); });

async function open(t) {
  const context = await browser.newContext({ viewport: { width: 1600, height: 1000 } });
  t.after(() => context.close());
  const page = await context.newPage();
  page.setDefaultTimeout(WAIT);
  const writes = [];
  page.on("request", (r) => { if (r.method() !== "GET" && new URL(r.url()).pathname.startsWith("/v1/")) writes.push(`${r.method()} ${r.url()}`); });
  // 本机 CPU 常满载，总览偶尔整页读超时；读不到时点「重新加载」再等一轮。
  for (let round = 0; round < 3; round++) {
    await page.goto(`${base}/#/overview`, { timeout: WAIT });
    const shown = await page.waitForSelector(".t-platforms, .empty.error", { timeout: WAIT });
    if (await shown.evaluate((n) => n.matches(".t-platforms"))) return { page, writes };
  }
  throw new Error("总览三次都没读到中台数据");
}

test("真实中台：每个平台行只有一个按钮，进度和结果在状态列，确认框写明账号数，关着的平台跳过并说明；只点取消，不发起采集", { timeout: 900000 }, async (t) => {
  if (skip) return t.skip(skip);
  const { page, writes } = await open(t);
  for (const pf of BATCH_PLATFORMS) {
    const f = facts[pf];
    const btn = page.locator(`[data-collect="${pf}"]`);
    assert.equal(await btn.count(), 1, `${pf} 应有自己的一键采集按钮`);
    const disabled = await btn.isDisabled();
    if (!f.enabled) {
      assert.ok(disabled, `${pf} 平台开关关着时按钮应不可点`);
      assert.equal(await btn.getAttribute("title"), "平台开关关着");
    } else if (f.latest?.active) {
      assert.match(await btn.textContent(), /采集中/);
    } else if (f.followed) {
      assert.ok(!disabled, `${pf} 应可以一键采集`);
    }
    // 同一行只有这一个按钮，没有单独的进度面板。
    assert.equal(await page.locator(`tr:has([data-collect="${pf}"]) button.btn`).count(), 1, `${pf} 这一行应只有一个按钮`);
    // 刷新后从中台恢复：最近一批进行中或 24 小时内结束的，在这一行的状态列显示进度或结果。
    const status = page.locator(`[data-batch-status="${pf}"]`);
    if (f.latest && showBatch(f.latest)) {
      assert.match(await status.textContent(), f.latest.active ? /采集中 \d+\/\d+/ : /一键采集 /);
      if (f.latest.failed) {
        // 失败原因在右侧详情栏
        await status.locator(`[data-batch-open="${pf}"]`).click();
        const side = page.locator(`.inspector [data-batch-inspector="${pf}"]`);
        await side.waitFor();
        await page.waitForFunction((id) => !document.querySelector(`[data-batch-inspector="${id}"]`)?.textContent.includes("正在从中台读取"), pf, { timeout: WAIT });
        assert.match(await side.textContent(), /失败的账号|失败和重试中的账号/);
      }
    }
  }

  // 单个平台：确认框写明本平台的关注账号数，取消后不发请求。
  const one = BATCH_PLATFORMS.find((pf) => facts[pf].enabled && facts[pf].followed && !facts[pf].latest?.active);
  if (one) {
    await page.locator(`[data-collect="${one}"]`).click();
    const dialog = page.locator("#dialog[open]");
    await dialog.waitFor();
    assert.match(await dialog.textContent(), new RegExp(`${facts[one].followed} 个关注账号`));
    assert.match(await dialog.textContent(), /每个账号只取最新一条/);
    await dialog.locator('button[value="cancel"]').click();
    await page.locator("#dialog[open]").waitFor({ state: "detached" }).catch(() => {});
  }

  // 全部平台：关着的平台在确认框里写明跳过原因。
  const all = page.locator("[data-collect-all]");
  const runnable = BATCH_PLATFORMS.filter((pf) => facts[pf].enabled && facts[pf].followed && !facts[pf].latest?.active);
  if (runnable.length) {
    const off = BATCH_PLATFORMS.filter((pf) => !facts[pf].enabled);
    if (off.length) assert.match(await all.getAttribute("title"), /会跳过/);
    await all.click();
    const dialog = page.locator("#dialog[open]");
    await dialog.waitFor();
    const text = await dialog.textContent();
    const total = runnable.reduce((n, pf) => n + facts[pf].followed, 0);
    assert.match(text, new RegExp(`共 ${total} 个关注账号`));
    if (off.includes("wechat")) assert.match(text, /公众号跳过：平台开关关着/);
    assert.match(await dialog.locator('button[value="ok"]').textContent(), new RegExp(`发起 ${runnable.length} 个平台`));
    await dialog.locator('button[value="cancel"]').click();
  } else {
    assert.ok(await all.isDisabled());
  }
  assert.equal(await page.locator(".batch-row").count(), 0);
  // 总览下方两个采集程序分开写：一键采集程序一行（在不在以中台批次数据为准），定时采集程序按平台。
  const heads = await page.locator(".workers .section-head h2").allTextContents();
  assert.deepEqual(heads, ["一键采集程序", "定时采集程序"]);
  const known = BATCH_PLATFORMS.filter((pf) => facts[pf].latest);
  const expect = !known.length ? "读不到" : known.every((pf) => facts[pf].latest.workerOnline) ? "运行中" : known.some((pf) => facts[pf].latest.workerOnline) ? "部分离线" : "未运行";
  assert.equal(await page.locator("[data-batch-worker] .state").textContent(), expect);
  await page.locator("[data-workers] .worker-row, [data-workers] .hint").first().waitFor();
  assert.deepEqual(writes, [], "只读检查不应发出写请求");
});
