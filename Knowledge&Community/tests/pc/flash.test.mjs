// 实时快讯管理：模型规则，以及经 PC 服务代理到模拟中台的完整流程（隔离环境，不连真实中台、不影响正式采集）。
import assert from "node:assert/strict";
import test from "node:test";
import {
  PLATFORMS, FLASH, LIVE, flashStatus, flashActions, flashOptionErrors, flashOptionsDiff, backfillError, flashStatsOf, hourly, flashRunOf, failureRetryable, percent, ms,
  flashOptionsFor, flashModeText, eqnChannels, officialLatency, liveAdded, flashReason, flashStage, platformOf,
} from "../../web/pc/model.mjs";
import { createPcServer } from "../../scripts/serve-pc.mjs";
import { errorText } from "../../web/pc/ui.mjs";
import { createFlashMock } from "./flash-mock.mjs";

const base = { enabled: true, manageable: true, options: { collector_enabled: true, recovery_seconds: 3600 }, desired: "running", state: "running", health: "running" };
const avail = (s) => Object.fromEntries(flashActions(s).map((a) => [a.action, a.enabled]));

test("七个平台统一登记，三路快讯不进文章平台范围", () => {
  assert.deepEqual(PLATFORMS.map((p) => p.id), ["wechat", "xiaohongshu", "douyin", "x", "cls", "jin10", "eqn"]);
  assert.deepEqual(PLATFORMS.map((p) => p.name), ["公众号", "小红书", "抖音", "X", "财联社电报", "金十数据", "方程式新闻"]);
  assert.deepEqual(FLASH.map((p) => p.id), ["cls", "jin10", "eqn"]);
  const eqn = platformOf("eqn");
  assert.deepEqual({ kind: eqn.kind, desc: eqn.desc, flash: eqn.flash, rest: eqn.rest, icon: eqn.icon }, { kind: "快讯", desc: "加密货币行情异动", flash: true, rest: true, icon: "/assets/platform-eqn.svg" });
  assert.deepEqual(LIVE.map((p) => p.id), ["wechat", "xiaohongshu", "douyin", "x"]);
});

test("运行状态区分平台开关、采集器开关、期望、实际与健康", () => {
  assert.equal(flashStatus(base).tone, "ok");
  assert.equal(flashStatus({ ...base, enabled: false }).text, "平台关闭");
  assert.equal(flashStatus({ ...base, options: { collector_enabled: false } }).text, "采集器关闭");
  assert.equal(flashStatus({ ...base, health: "heartbeat_timeout" }).tone, "bad");
  assert.equal(flashStatus({ ...base, state: "blocked", last_error: "challenge" }).detail, "来源要求人工验证");
  assert.equal(flashStatus({ ...base, state: "retrying" }).tone, "busy");
  assert.equal(flashStatus({ ...base, desired: "paused" }).text, "运行中，正在切换到暂停");
  assert.equal(flashStatus({ ...base, desired: "paused", state: "paused", health: "paused" }).text, "已暂停");
  assert.equal(flashStatus(null).tone, "bad");
});

test("可用操作按 manageable、双开关与 desired 决定", () => {
  assert.deepEqual(avail(base), { start: false, pause: true, resume: false, restart: true, stop: true, sync: true });
  assert.deepEqual(avail({ ...base, desired: "paused", state: "paused" }), { start: false, pause: false, resume: true, restart: true, stop: true, sync: true });
  assert.deepEqual(avail({ ...base, desired: "stopped", state: "stopped" }), { start: true, pause: false, resume: false, restart: false, stop: false, sync: true });
  assert.ok(Object.values(avail({ ...base, manageable: false })).every((v) => v === false));
  assert.ok(Object.values(avail({ ...base, enabled: false })).every((v) => v === false));
  assert.equal(flashActions({ ...base, manageable: false })[0].why, "没有管理权限");
});

test("采集参数：范围、跨字段规则，只提交改动项", () => {
  assert.deepEqual(flashOptionErrors({ poll_ms: 100, retry_seconds: 30, max_backoff_seconds: 900, raw_days: 7, retention_days: 365 }), {});
  assert.equal(flashOptionErrors({ poll_ms: 20 }).poll_ms, "范围 50–2000");
  assert.equal(flashOptionErrors({ poll_ms: 75.5 }).poll_ms, "请输入整数");
  assert.equal(flashOptionErrors({ retry_seconds: 1000, max_backoff_seconds: 900 }).retry_seconds, "不能大于退避上限");
  assert.equal(flashOptionErrors({ raw_days: 30, retention_days: 7 }).raw_days, "不能长于业务记录保留");
  assert.deepEqual(flashOptionsDiff({ poll_ms: 75, mode: "public_dom", heartbeat_seconds: 5 }, { poll_ms: 150, heartbeat_seconds: 5 }), { poll_ms: 150 });
  assert.equal("mode" in flashOptionsDiff({ mode: "public_dom" }, { mode: "x" }), false);
});

test("区间补采：带时区、起点早于终点、不晚于现在、不超过 recovery_seconds", () => {
  const now = Date.parse("2026-12-14T08:00:00Z");
  assert.equal(backfillError({ start: "2026-12-14T07:30:00Z", end: "2026-12-14T07:50:00Z", now, recovery: 3600 }), null);
  assert.match(backfillError({ start: "2026-12-14T07:50:00Z", end: "2026-12-14T07:30:00Z", now }), /早于/);
  assert.match(backfillError({ start: "2026-12-14T07:50:00Z", end: "2026-12-14T08:10:00Z", now }), /晚于现在/);
  assert.match(backfillError({ start: "2026-12-14T05:00:00Z", end: "2026-12-14T07:00:00Z", now, recovery: 3600 }), /跨度/);
  assert.match(backfillError({ start: "", end: "2026-12-14T07:00:00Z", now }), /填写/);
});

test("统计：字符串毫秒转数字，缺样本保持空；逐小时补 0；任务与异常整理", () => {
  const s = flashStatsOf({ platforms: [{ platform: "cls", added: 103, important: 6, important_ratio: 0.058, avg_ms: "137.0", max_ms: "388.395000", p95_ms: 284.3, avg_official_ms: null,
    hours: [{ bucket: "2026-12-14T07:00:00Z", added: 29 }] }] }, "cls");
  assert.equal(s.max_ms, 388.395);
  assert.equal(s.avg_official_ms, null);
  assert.equal(flashStatsOf({ platforms: [] }, "cls"), null);
  const bars = hourly(s, { hours: 3, now: Date.parse("2026-12-14T07:20:00Z") });
  assert.deepEqual(bars.map((b) => b.added), [0, 0, 29]);
  assert.equal(percent(0.058), "5.8%");
  assert.equal(ms(null), "—");
  assert.equal(ms(284.3), "284 毫秒");
  const r = flashRunOf({ id: "a", trigger: "backfill", status: "failed", elapsed_ms: "1200.5" });
  assert.equal(r.elapsed, 1200.5); assert.equal(r.done, true); assert.equal(r.triggerText, "区间补采");
  assert.equal(failureRetryable({ retryable: true, status: "open" }), true);
  assert.equal(failureRetryable({ retryable: true, status: "retrying" }), false);
  assert.equal(failureRetryable({ retryable: false, status: "open" }), false);
});

// ── 隔离环境：PC 服务 → 模拟中台 ──
async function withMock(options, run) {
  const mock = createFlashMock({ settleMs: 50, ...options });
  await new Promise((r) => mock.server.listen(0, "127.0.0.1", r));
  const pc = createPcServer({ upstream: `http://127.0.0.1:${mock.server.address().port}` });
  await new Promise((r) => pc.listen(0, "127.0.0.1", r));
  const origin = `http://127.0.0.1:${pc.address().port}`;
  const call = async (method, path, body) => {
    const res = await fetch(origin + path, { method, headers: body ? { "Content-Type": "application/json", Origin: origin } : { Origin: origin }, body: body ? JSON.stringify(body) : undefined });
    return { status: res.status, body: await res.json() };
  };
  call.origin = origin;
  try { await run(call, mock); } finally {
    // 连同空闲的 keep-alive 连接一起关掉，避免下一个用例复用到已关闭端口的旧连接。
    pc.closeAllConnections(); mock.server.closeAllConnections();
    await new Promise((r) => pc.close(r)); await new Promise((r) => mock.server.close(r));
  }
}
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

test("隔离环境：暂停、恢复、重启、停止、启动，202 只是受理，实际状态随后变化", async () => {
  await withMock({}, async (call) => {
    const cmd = (action) => call("POST", "/v1/collectors/cls/commands", { action });
    let r = await cmd("pause");
    assert.equal(r.status, 202); assert.equal(r.body.desired, "paused"); assert.equal(r.body.state, "running", "受理时还没执行");
    await wait(80);
    assert.equal((await call("GET", "/v1/collectors/cls/settings")).body.state, "paused");
    assert.equal((await call("GET", "/v1/collectors/jin10/settings")).body.state, "running", "金十不受影响");
    assert.equal((await cmd("resume")).status, 202);
    await wait(80);
    const g = (await call("GET", "/v1/collectors/cls/settings")).body.generation;
    r = await cmd("restart");
    assert.equal(r.body.generation, g + 1); assert.equal(r.body.state, "connecting");
    await wait(80);
    assert.equal((await cmd("stop")).body.desired, "stopped");
    await wait(80);
    const after = (await call("GET", "/v1/collectors/cls/settings")).body;
    assert.equal(after.state, "stopped");
    assert.deepEqual(Object.fromEntries(flashActions(after).map((a) => [a.action, a.enabled])).start, true);
    assert.equal((await cmd("start")).body.desired, "running");
    assert.equal((await cmd("resume")).status, 409, "不是暂停时恢复返回冲突");
  });
});

test("隔离环境：开关与参数保存只传改动项，非法参数 422，关闭开关后操作冲突", async () => {
  await withMock({}, async (call, mock) => {
    let r = await call("PUT", "/v1/collectors/jin10/settings", { enabled: true, options: { poll_ms: 150 } });
    assert.equal(r.status, 200); assert.equal(r.body.options.poll_ms, 150); assert.equal(r.body.options.heartbeat_seconds, 5);
    assert.deepEqual(mock.log.at(-1).body, { enabled: true, options: { poll_ms: 150 } });
    assert.equal((await call("PUT", "/v1/collectors/jin10/settings", { enabled: true, options: { poll_ms: 10 } })).status, 422);
    assert.equal((await call("PUT", "/v1/collectors/jin10/settings", { options: {} })).status, 422, "enabled 必填");
    assert.equal((await call("PUT", "/v1/collectors/jin10/settings", { enabled: true, options: { collector_type: "weixinmp_v1" } })).status, 422);
    r = await call("PUT", "/v1/collectors/jin10/settings", { enabled: true, options: { collector_enabled: false } });
    await wait(80);
    const s = (await call("GET", "/v1/collectors/jin10/settings")).body;
    assert.equal(flashStatus(s).text, "采集器关闭");
    assert.equal((await call("POST", "/v1/collectors/jin10/commands", { action: "pause" })).status, 409);
    assert.equal((await call("GET", "/v1/collectors/cls/settings")).body.state, "running", "财联社不受影响");
  });
});

test("隔离环境：同步与补采按 operation_id 幂等，参数变化 409，越界 422；按任务 ID 跟踪结果", async () => {
  await withMock({}, async (call) => {
    const op = crypto.randomUUID();
    const now = Date.now();
    const range = { start_time: new Date(now - 1800000).toISOString(), end_time: new Date(now - 60000).toISOString() };
    const first = await call("POST", "/v1/collectors/cls/commands", { action: "backfill", operation_id: op, ...range });
    assert.equal(first.status, 202); assert.equal(first.body.status, "running");
    const again = await call("POST", "/v1/collectors/cls/commands", { action: "backfill", operation_id: op, ...range });
    assert.equal(again.body.id, first.body.id, "重试同一请求返回原任务");
    const changed = await call("POST", "/v1/collectors/cls/commands", { action: "backfill", operation_id: op, ...range, end_time: new Date(now - 30000).toISOString() });
    assert.equal(changed.status, 409);
    const tooLong = await call("POST", "/v1/collectors/cls/commands", { action: "backfill", operation_id: crypto.randomUUID(), start_time: new Date(now - 7200000).toISOString(), end_time: new Date(now - 60000).toISOString() });
    assert.equal(tooLong.status, 422);
    assert.equal((await call("POST", "/v1/collectors/cls/commands", { action: "sync" })).status, 422, "sync 必须带 operation_id");
    const sync = await call("POST", "/v1/collectors/cls/commands", { action: "sync", operation_id: crypto.randomUUID() });
    assert.equal(sync.status, 202);
    await wait(80);
    const jobs = await call("GET", "/v1/collection-jobs?platform=cls&limit=50");
    const runs = jobs.body.items.map(flashRunOf);
    assert.equal(runs.find((r) => r.id === sync.body.id).status, "succeeded");
    assert.equal(runs.find((r) => r.id === first.body.id).status, "failed", "区间两端无法覆盖时标失败");
    const paged = await call("GET", "/v1/collection-jobs?platform=cls&limit=1");
    assert.ok(paged.body.next_cursor);
    const next = await call("GET", `/v1/collection-jobs?platform=cls&limit=1&cursor=${paged.body.next_cursor}`);
    assert.notEqual(next.body.items[0].id, paged.body.items[0].id);
  });
});

test("隔离环境：异常重试只对可重试的开放，关闭只结单；按 offset 翻页", async () => {
  await withMock({}, async (call) => {
    const list = (await call("GET", "/v1/collection-failures?platform=cls&unresolved_only=true&limit=50&offset=0")).body;
    const yes = list.find(failureRetryable), no = list.find((f) => !failureRetryable(f));
    assert.equal((await call("POST", "/v1/collectors/cls/commands", { action: "retry", failure_id: no.id })).status, 409);
    assert.equal((await call("POST", "/v1/collectors/cls/commands", { action: "retry", failure_id: yes.id })).status, 202);
    assert.equal((await call("POST", "/v1/collectors/cls/commands", { action: "close", failure_id: no.id })).status, 202);
    const after = (await call("GET", "/v1/collection-failures?platform=cls&unresolved_only=true&limit=50&offset=0")).body;
    assert.equal(after.some((f) => f.id === no.id), false);
    assert.equal(after.find((f) => f.id === yes.id).status, "retrying");
    assert.equal((await call("GET", "/v1/collection-failures?platform=cls&unresolved_only=false&limit=1&offset=1")).body.length, 1);
  });
});

test("隔离环境：没有管理权限时只读，写操作 403", async () => {
  await withMock({ manageable: false }, async (call) => {
    const s = (await call("GET", "/v1/collectors/cls/settings")).body;
    assert.equal(s.manageable, false);
    assert.ok(flashActions(s).every((a) => !a.enabled));
    assert.equal((await call("POST", "/v1/collectors/cls/commands", { action: "pause" })).status, 403);
    assert.equal((await call("PUT", "/v1/collectors/cls/settings", { enabled: false })).status, 403);
  });
});

test("PC 代理：跨源写入拒绝，快讯命令不接受文章平台，快讯正文接口不转发", async () => {
  await withMock({}, async (call) => {
    const foreign = await fetch(call.origin + "/v1/collectors/cls/commands", { method: "POST", headers: { "Content-Type": "application/json", Origin: "http://evil.example" }, body: JSON.stringify({ action: "stop" }) });
    assert.equal(foreign.status, 403);
    const plain = await fetch(call.origin + "/v1/collectors/cls/commands", { method: "POST", headers: { "Content-Type": "text/plain", Origin: call.origin }, body: JSON.stringify({ action: "stop" }) });
    assert.equal(plain.status, 415);
    assert.equal((await call("GET", "/v1/collectors/cls/settings")).body.desired, "running", "被拒的请求没有到达中台");
    const pcRes = await call("GET", "/v1/flash-news?platform=cls");
    assert.equal(pcRes.status, 404);
    assert.equal((await call("POST", "/v1/collectors/wechat/commands", { action: "start" })).status, 404);
  });
});

// ── 方程式新闻（eqn）：public_rest，三路频道 ──
const eqnLive = { platform: "eqn", enabled: true, manageable: true, desired: "running", state: "running", health: "running",
  options: { collector_enabled: true, mode: "public_rest", poll_seconds: 10, timeout_seconds: 8, heartbeat_seconds: 5, max_retries: 5, retry_seconds: 30,
    max_backoff_seconds: 900, recovery_seconds: 3600, batch_size: 100, page_size: 50, raw_days: 7, retention_days: 365, delay_alert_ms: 5000 } };
const channel = (over = {}) => ({ name: "价格异动", category: "价格异动", health: "running", recovering: false, gap: null, checks: 231, failures: 0, latest_id: "22810",
  responses: 4, last_error: null, http_status: 304, initialized: true, not_modified: 227, published_at: "2026-12-15T06:59:11.920000Z",
  last_check_at: "2026-12-15T07:33:09.868739+00:00", next_retry_at: null, last_stored_at: "2026-12-15T06:59:16.085636+00:00", last_success_at: "2026-12-15T07:33:09.868739+00:00", ...over });

test("方程式新闻参数：只展示、只提交 public_rest 适用的项，轮询间隔 5–60 秒默认 10", () => {
  const keys = flashOptionsFor("eqn").map((o) => o.key);
  assert.deepEqual(keys, ["poll_seconds", "heartbeat_seconds", "timeout_seconds", "max_retries", "retry_seconds", "max_backoff_seconds", "recovery_seconds",
    "batch_size", "page_size", "delay_alert_ms", "raw_days", "retention_days"]);
  for (const banned of ["poll_ms", "connect_seconds", "jin10_categories", "category_interval_seconds", "collector_type", "mode"]) assert.ok(!keys.includes(banned), banned);
  const poll = flashOptionsFor("eqn")[0];
  assert.deepEqual({ min: poll.min, max: poll.max, def: poll.def, unit: poll.unit, label: poll.label }, { min: 5, max: 60, def: 10, unit: "秒", label: "轮询间隔" });
  assert.equal(flashOptionsFor("eqn").find((o) => o.key === "timeout_seconds").label, "请求超时");
  // 两路页面快讯照旧：没有轮询间隔，仍有本机队列等待与连接超时。
  for (const p of ["cls", "jin10"]) {
    const own = flashOptionsFor(p).map((o) => o.key);
    assert.ok(!own.includes("poll_seconds") && own.includes("poll_ms") && own.includes("connect_seconds"), p);
    assert.equal(flashOptionsFor(p).find((o) => o.key === "timeout_seconds").label, "页面超时");
  }
  assert.deepEqual(flashOptionErrors({ ...eqnLive.options }, "eqn"), {});
  assert.equal(flashOptionErrors({ poll_seconds: 4 }, "eqn").poll_seconds, "范围 5–60");
  assert.equal(flashOptionErrors({ poll_seconds: 61 }, "eqn").poll_seconds, "范围 5–60");
  assert.equal(flashOptionErrors({ poll_seconds: 7.5 }, "eqn").poll_seconds, "请输入整数");
  assert.equal(flashOptionErrors({ poll_ms: 20 }, "eqn").poll_ms, undefined, "不适用的参数不校验也不提交");
  // 只提交改动项：页面类参数即使出现在草稿里也不提交。
  assert.deepEqual(flashOptionsDiff(eqnLive.options, { ...eqnLive.options, poll_seconds: 15, poll_ms: 200, connect_seconds: 5, collector_type: "x", mode: "public_dom" }, "eqn"), { poll_seconds: 15 });
  assert.deepEqual(flashOptionsDiff(eqnLive.options, { ...eqnLive.options }, "eqn"), {});
  assert.deepEqual(flashOptionsDiff({ poll_ms: 100 }, { poll_ms: 100, poll_seconds: 20 }, "cls"), {}, "财联社不提交轮询间隔");
  assert.equal(flashModeText("public_rest"), "公开 REST 接口轮询");
  assert.equal(flashModeText("public_dom"), "公开页面观察");
});

test("方程式新闻三路频道：304 与空结果是正常检查；degraded 列出原因；不按最新一条的时间判断", () => {
  const s = { ...eqnLive, checkpoint: { since: "2026-12-14T07:24:11Z", limited_until: null, channels: {
    pricechange: channel(),
    oi: channel({ name: "OI价格异动", category: "OI异动", health: "degraded", failures: 4, last_error: "eqn_http_503", http_status: 503, next_retry_at: "2026-12-15T07:34:00Z" }),
    major: channel({ name: "加密重大行情", category: "重大行情", health: "degraded", gap: { from: "22788", reason: "eqn_anchor_missing" }, recovering: true,
      published_at: "2026-12-14T22:33:45.864000Z" }),
  } } };
  const [price, oi, major] = eqnChannels(s);
  assert.deepEqual([price.key, oi.key, major.key], ["pricechange", "oi", "major"]);
  assert.deepEqual([price.label, oi.label, major.label], ["价格异动", "OI 异动", "重大行情"]);
  assert.deepEqual({ text: price.text, tone: price.tone, checks: price.checks, notModified: price.notModified, httpStatus: price.httpStatus }, { text: "正常", tone: "ok", checks: 231, notModified: 227, httpStatus: 304 });
  assert.deepEqual(oi.why, ["连续失败 4 次"]);
  assert.equal(oi.nextRetry, "2026-12-15T07:34:00Z");
  assert.deepEqual(major.why, ["有缺口待补"]);
  assert.deepEqual(major.gap, { from: "22788", reason: "eqn_anchor_missing" });
  assert.equal(major.recovering, true);
  assert.equal(major.tone, "bad");
  // 重大行情最新一条在 9 小时前，但只要检查成功就算正常：不按最新一条判断。
  const quiet = eqnChannels({ ...s, checkpoint: { ...s.checkpoint, channels: { ...s.checkpoint.channels, major: channel({ name: "加密重大行情", category: "重大行情", published_at: "2026-12-14T22:33:45.864000Z" }) } } })[2];
  assert.deepEqual({ text: quiet.text, why: quiet.why }, { text: "正常", why: [] });
  // degraded 且没有失败与缺口：超过 60 秒没有成功检查。
  assert.deepEqual(eqnChannels({ checkpoint: { channels: { pricechange: channel({ health: "degraded" }) } } })[0].why, ["超过 60 秒没有成功检查"]);
  assert.equal(eqnChannels({ checkpoint: { channels: { oi: channel({ health: "connecting", last_success_at: null }) } } })[1].text, "等待首次成功检查");
  assert.equal(eqnChannels({ checkpoint: {} }).length, 0);
  assert.equal(eqnChannels({ checkpoint: { channels: {} } })[0].text, "读不到");
  // 平台汇总状态。
  const status = flashStatus({ ...s, health: "degraded" });
  assert.equal(status.text, "部分频道异常");
  assert.equal(status.tone, "bad");
  assert.equal(status.detail, "OI 异动连续失败 4 次；重大行情有缺口待补");
  const limited = flashStatus({ ...eqnLive, health: "rate_limited", checkpoint: { limited_until: "2026-12-15T07:40:00Z", channels: {} } });
  assert.equal(limited.text, "上游限流");
  assert.equal(limited.tone, "busy");
  assert.match(limited.detail, /429.*暂停请求/);
  assert.equal(flashStatus({ ...s, health: "heartbeat_timeout" }).text, "心跳超时", "心跳超时优先");
  assert.equal(flashStatus(eqnLive).detail, "三路频道按轮询间隔检查，关闭运营台不影响");
  assert.equal(flashStatus({ ...eqnLive, desired: "paused", state: "paused", health: "paused" }).detail, "暂停中，已停止轮询，进程待命");
  assert.equal(flashStatus({ ...eqnLive, state: "connecting", health: "connecting" }).detail, "正在进行首次检查");
  assert.equal(flashStatus({ ...eqnLive, state: "retrying", health: "retrying", last_error: "eqn_transport" }).detail, "连不上方程式新闻接口（网络错误）");
  // 启停可用性与两路页面快讯同一套规则。
  assert.deepEqual(avail(eqnLive), { start: false, pause: true, resume: false, restart: true, stop: true, sync: true });
  assert.ok(Object.values(avail({ ...eqnLive, manageable: false })).every((v) => v === false));
});

test("方程式新闻原因与阶段、统计：实时延迟只看实时样本，没有样本说「暂无实时样本」而不是 0 毫秒", () => {
  assert.equal(flashReason("eqn_transport"), "连不上方程式新闻接口（网络错误）");
  assert.equal(flashReason("eqn_http_429"), "上游限制访问频率（429）");
  assert.equal(flashReason("eqn_http_502"), "方程式新闻接口返回 502");
  assert.equal(flashReason("eqn_anchor_missing"), "找不到断点对应的异动，缺口无法核实");
  assert.equal(flashReason("eqn_brand_new"), "eqn_brand_new", "未知代码原样显示");
  assert.deepEqual(["eqn_pricechange", "eqn_oi", "eqn_major"].map(flashStage), ["价格异动频道", "OI 异动频道", "重大行情频道"]);
  const raw = { platforms: [{ platform: "eqn", added: 97, important: 0, updates: 0, withdrawn: 0, compensated: 96, measured: 97, p95_ms: 186.99, p50_ms: 186.99,
    max_ms: "186.990000", avg_delivery_ms: "3646730.69", live_official_samples: 1, avg_official_ms: "4187.9300000000000000", duplicates: 282, rejected: 0,
    p95_dom_ingest_ms: null, failures: 7, unresolved: 0, hours: [] }] };
  const s = flashStatsOf(raw, "eqn");
  assert.equal(s.live_official_samples, 1);
  assert.equal(s.avg_official_ms, 4187.93);
  assert.equal(s.p95_dom_ingest_ms, null);
  assert.deepEqual(officialLatency(s), { value: 4187.93, text: "4188 毫秒", samples: 1 });
  assert.equal(liveAdded(s), 1);
  assert.deepEqual(officialLatency({ ...s, live_official_samples: 0, avg_official_ms: null }), { value: null, text: "暂无实时样本", samples: 0 });
  assert.equal(officialLatency({ ...s, live_official_samples: 0, avg_official_ms: 0 }).text, "暂无实时样本", "没有样本时不显示 0 毫秒");
  // 2026-12-15 线上：异动 22824 上游发布 08:22:57.486Z，本机 08:22:56.617Z 已入库，样本为负；平均为负时不显示负数。
  assert.deepEqual(officialLatency({ ...s, live_official_samples: 1, avg_official_ms: -869.04 }), { value: -869.04, text: "约 0 毫秒", samples: 1, skew: true });
  assert.equal(officialLatency({ ...s, live_official_samples: 2, avg_official_ms: 1690.072 }).text, "1690 毫秒");
  assert.equal(liveAdded({ added: 3, compensated: 5 }), 0);
  assert.equal(liveAdded({ added: null }), null);
});

test("隔离环境：方程式新闻参数只收 public_rest 适用项，开关保持原值；不影响两路页面快讯", async () => {
  await withMock({}, async (call, mock) => {
    const s = (await call("GET", "/v1/collectors/eqn/settings")).body;
    assert.equal(s.options.mode, "public_rest");
    assert.deepEqual(Object.keys(s.options).filter((k) => ["poll_ms", "connect_seconds", "jin10_categories", "category_interval_seconds"].includes(k)), []);
    const changed = flashOptionsDiff(s.options, { ...s.options, poll_seconds: 15 }, "eqn");
    const r = await call("PUT", "/v1/collectors/eqn/settings", { enabled: s.enabled, options: changed });
    assert.equal(r.status, 200);
    assert.deepEqual(mock.log.at(-1).body, { enabled: true, options: { poll_seconds: 15 } }, "只提交改动项，带上当前开关");
    assert.equal(r.body.options.poll_seconds, 15);
    assert.equal(r.body.options.timeout_seconds, 8, "其他参数保持原值");
    for (const options of [{ poll_ms: 200 }, { connect_seconds: 5 }, { jin10_categories: ["美股"] }, { category_interval_seconds: 300 }, { collector_type: "weixinmp_v1" }, { poll_seconds: 4 }, { poll_seconds: 61 }]) {
      assert.equal((await call("PUT", "/v1/collectors/eqn/settings", { enabled: true, options })).status, 422, JSON.stringify(options));
    }
    assert.equal((await call("PUT", "/v1/collectors/cls/settings", { enabled: true, options: { poll_seconds: 10 } })).status, 422, "财联社不接受轮询间隔");
    assert.equal((await call("GET", "/v1/collectors/cls/settings")).body.options.poll_ms, 100, "财联社参数不变");
    assert.equal((await call("GET", "/v1/collectors/jin10/settings")).body.options.mode, "public_dom");
  });
});

test("隔离环境：方程式新闻启停、同步、补采、异常处理独立运行，其他两路不受影响", async () => {
  await withMock({}, async (call) => {
    const cmd = (body) => call("POST", "/v1/collectors/eqn/commands", body);
    let r = await cmd({ action: "pause" });
    assert.equal(r.status, 202); assert.equal(r.body.desired, "paused"); assert.equal(r.body.state, "running", "受理时还没执行");
    await wait(80);
    const paused = (await call("GET", "/v1/collectors/eqn/settings")).body;
    assert.equal(paused.state, "paused");
    assert.ok(eqnChannels(paused).every((c) => c.health === "paused"), "不期望运行时三路频道取进程状态");
    for (const p of ["cls", "jin10"]) assert.equal((await call("GET", `/v1/collectors/${p}/settings`)).body.state, "running", `${p} 不受影响`);
    assert.equal((await cmd({ action: "resume" })).status, 202);
    await wait(80);
    const g = (await call("GET", "/v1/collectors/eqn/settings")).body.generation;
    r = await cmd({ action: "restart" });
    assert.equal(r.body.generation, g + 1);
    await wait(80);
    assert.equal((await cmd({ action: "stop" })).body.desired, "stopped");
    await wait(80);
    assert.equal((await call("GET", "/v1/collectors/eqn/settings")).body.state, "stopped");
    assert.equal((await cmd({ action: "start" })).body.desired, "running");
    await wait(80);
    // 同步与补采：operation_id 必填且幂等；补采带时区、跨度不超过 recovery_seconds。
    assert.equal((await cmd({ action: "sync" })).status, 422);
    const op = crypto.randomUUID();
    const now = Date.now();
    const range = { start_time: new Date(now - 1800000).toISOString(), end_time: new Date(now - 60000).toISOString() };
    const first = await cmd({ action: "backfill", operation_id: op, ...range });
    assert.equal(first.status, 202);
    assert.equal((await cmd({ action: "backfill", operation_id: op, ...range })).body.id, first.body.id, "重试同一请求复用同一个 operation_id");
    assert.equal((await cmd({ action: "backfill", operation_id: crypto.randomUUID(), start_time: "2026-12-15T07:00:00", end_time: "2026-12-15T07:20:00" })).status, 422, "需要带时区");
    assert.equal((await cmd({ action: "backfill", operation_id: crypto.randomUUID(), start_time: new Date(now - 7200000).toISOString(), end_time: new Date(now - 60000).toISOString() })).status, 422);
    const sync = await cmd({ action: "sync", operation_id: crypto.randomUUID() });
    assert.equal(sync.status, 202);
    await wait(80);
    const jobs = (await call("GET", "/v1/collection-jobs?platform=eqn&limit=50")).body.items.map(flashRunOf);
    assert.equal(jobs.find((j) => j.id === sync.body.id).status, "succeeded");
    assert.equal(jobs.find((j) => j.trigger === "stream").compensated, 96);
    assert.equal(jobs.find((j) => j.trigger === "stream").triggerText, "常驻轮询", "方程式新闻是轮询，不叫常驻连接");
    assert.equal(flashRunOf({ platform: "cls", trigger: "stream" }).triggerText, "常驻连接");
    assert.equal((await call("GET", "/v1/collection-jobs?platform=cls&limit=50")).body.items.some((j) => j.id === sync.body.id), false, "任务只记在方程式新闻名下");
    // 异常：可重试的重试，不可重试的只能关闭；failure_id 必须属于本平台。
    const open = (await call("GET", "/v1/collection-failures?platform=eqn&unresolved_only=true&limit=50&offset=0")).body;
    assert.ok(open.every((f) => f.platform === "eqn" && (f.stage.startsWith("eqn_") || f.stage === "backfill")));
    const yes = open.find((f) => failureRetryable(f) && f.stage.startsWith("eqn_")), no = open.find((f) => !failureRetryable(f));
    assert.equal((await cmd({ action: "retry", failure_id: no.id })).status, 409);
    assert.equal((await cmd({ action: "retry", failure_id: yes.id })).status, 202);
    assert.equal((await cmd({ action: "close", failure_id: no.id })).status, 202);
    const clsFailure = (await call("GET", "/v1/collection-failures?platform=cls&unresolved_only=true&limit=50&offset=0")).body[0];
    assert.equal((await cmd({ action: "retry", failure_id: clsFailure.id })).status, 404, "不能处理别的平台的异常");
    const all = (await call("GET", "/v1/collection-failures?platform=eqn&unresolved_only=false&limit=50&offset=0")).body;
    assert.equal(all.find((f) => f.id === no.id).status, "closed");
    assert.equal(all.find((f) => f.id === yes.id).status, "retrying");
  });
});

test("隔离环境：方程式新闻三路频道健康、统计与总览监控", async () => {
  await withMock({ eqnScenario: "degraded" }, async (call, mock) => {
    const s = (await call("GET", "/v1/collectors/eqn/settings")).body;
    assert.equal(s.health, "degraded");
    assert.equal(flashStatus(s).text, "部分频道异常");
    assert.deepEqual(eqnChannels(s).map((c) => [c.key, c.text]), [["pricechange", "正常"], ["oi", "异常"], ["major", "异常"]]);
    assert.deepEqual(eqnChannels(s)[1].why, ["连续失败 4 次"]);
    assert.equal(eqnChannels(s)[2].recovering, true);
    mock.scenario("rate_limited");
    const limited = (await call("GET", "/v1/collectors/eqn/settings")).body;
    assert.equal(limited.health, "rate_limited");
    assert.equal(flashStatus(limited).text, "上游限流");
    assert.ok(eqnChannels(limited).every((c) => c.text === "上游限流" && c.lastError === "eqn_http_429"));
    mock.scenario("healthy");
    assert.equal(flashStatus((await call("GET", "/v1/collectors/eqn/settings")).body).text, "运行中");
    const stats = flashStatsOf((await call("GET", "/v1/flash-news/stats?platform=eqn")).body, "eqn");
    assert.equal(stats.important, 0);
    assert.equal(stats.p95_dom_ingest_ms, null);
    assert.equal(officialLatency(stats).samples, 2);
    assert.equal(liveAdded(stats), 2);
    mock.eqnStats.live = 0;
    assert.equal(officialLatency(flashStatsOf((await call("GET", "/v1/flash-news/stats?platform=eqn")).body, "eqn")).text, "暂无实时样本");
    const all = (await call("GET", "/v1/flash-news/stats")).body;
    assert.deepEqual(all.platforms.map((p) => p.platform), ["cls", "jin10", "eqn"]);
    const monitoring = (await call("GET", "/v1/monitoring")).body;
    assert.deepEqual(monitoring.flash.map((f) => f.platform), ["cls", "jin10", "eqn"]);
  });
});

test("PC 代理：方程式新闻命令经同源校验转发，批次与快讯正文接口不转发", async () => {
  await withMock({}, async (call) => {
    const foreign = await fetch(call.origin + "/v1/collectors/eqn/commands", { method: "POST", headers: { "Content-Type": "application/json", Origin: "http://evil.example" }, body: JSON.stringify({ action: "stop" }) });
    assert.equal(foreign.status, 403);
    assert.equal((await call("GET", "/v1/collectors/eqn/settings")).body.desired, "running", "被拒的请求没有到达中台");
    assert.equal((await call("POST", "/v1/collectors/eqn/batches", {})).status, 404);
    assert.equal((await call("GET", "/v1/flash-news?platform=eqn")).status, 404);
    assert.equal((await call("GET", "/v1/flash-news/changes?platform=eqn&after=1")).status, 404);
    assert.equal((await call("GET", "/v1/collection-jobs?platform=eqn&limit=1")).status, 200);
  });
});

test("旧版运营台服务没放行的接口：提示重启服务，不说成没有权限；中台自己的 404 照旧", async () => {
  await withMock({}, async (call) => {
    // 运营台服务白名单之外的路径由它自己回 404，不带中台的请求 ID（2026-12-15 旧进程对 eqn 设置就是这样回的）。
    const res = await fetch(call.origin + "/v1/flash-news?platform=eqn", { headers: { Origin: call.origin } });
    assert.equal(res.status, 404);
    assert.equal(res.headers.get("x-request-id"), null);
    assert.deepEqual(await res.json(), { code: "not_found" });
  });
  assert.equal(errorText({ status: 404, code: "not_found", requestId: null }), "运营台服务还是旧版本，没放行这个接口：重启 scripts/serve-pc.mjs 后再试");
  assert.equal(errorText({ status: 404, code: "not_found", requestId: "62787363-41c6-433f-9fb0-19f81411024b" }), "找不到，或你没有权限查看", "中台的 404 带请求 ID");
  assert.equal(errorText({ status: 404, requestId: null }), "找不到，或你没有权限查看");
  assert.equal(flashStatus({ error: { status: 404 } }).short, "读不到", "侧栏徽标用短文字");
});
