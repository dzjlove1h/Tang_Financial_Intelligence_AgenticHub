// 实时快讯管理：模型规则，以及经 PC 服务代理到模拟中台的完整流程（隔离环境，不连真实中台、不影响正式采集）。
import assert from "node:assert/strict";
import test from "node:test";
import {
  PLATFORMS, FLASH, LIVE, flashStatus, flashActions, flashOptionErrors, flashOptionsDiff, backfillError, flashStatsOf, hourly, flashRunOf, failureRetryable, percent, ms,
} from "../../web/pc/model.mjs";
import { createPcServer } from "../../scripts/serve-pc.mjs";
import { createFlashMock } from "./flash-mock.mjs";

const base = { enabled: true, manageable: true, options: { collector_enabled: true, recovery_seconds: 3600 }, desired: "running", state: "running", health: "running" };
const avail = (s) => Object.fromEntries(flashActions(s).map((a) => [a.action, a.enabled]));

test("六个平台统一登记，两路快讯不进文章平台范围", () => {
  assert.deepEqual(PLATFORMS.map((p) => p.id), ["wechat", "xiaohongshu", "douyin", "x", "cls", "jin10"]);
  assert.deepEqual(FLASH.map((p) => p.id), ["cls", "jin10"]);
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
