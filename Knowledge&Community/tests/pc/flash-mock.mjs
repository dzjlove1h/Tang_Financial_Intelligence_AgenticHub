// 隔离验证用的模拟中台：按 Data_Platform/docs/008-财经快讯API.md「管理和监控」实现三路快讯（财联社、金十数据、方程式新闻）的
// 设置、命令、统计、任务和异常，以及总览需要的最少文章接口（返回空）。状态只在内存里，不连真实中台，不会中断正式采集。
// 方程式新闻按中台 management._eqn_status 的规则汇总三路频道健康，参数按 public_rest 校验（与 models.options_for 一致）。
//   node tests/pc/flash-mock.mjs          → http://127.0.0.1:18799（FLASH_MOCK_PORT 可改）
//   FLASH_MOCK_READONLY=1                 → manageable=false，写操作返回 403，用于验证权限拒绝
//   FLASH_MOCK_EQN=degraded|rate_limited  → 方程式新闻三路频道的异常场景，默认三路正常
import { createServer } from "node:http";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";

const RANGES = {
  poll_seconds: [5, 60], poll_ms: [50, 2000], connect_seconds: [3, 60], timeout_seconds: [5, 120], heartbeat_seconds: [2, 60], max_retries: [0, 20],
  retry_seconds: [10, 3600], max_backoff_seconds: [10, 86400], recovery_seconds: [60, 86400], batch_size: [1, 500], page_size: [1, 200],
  raw_days: [0, 3650], retention_days: [1, 3650], delay_alert_ms: [100, 3600000],
};
const DEFAULTS = { collector_enabled: true, mode: "public_dom", poll_ms: 100, connect_seconds: 10, timeout_seconds: 25, heartbeat_seconds: 5, max_retries: 5,
  retry_seconds: 30, max_backoff_seconds: 900, recovery_seconds: 3600, batch_size: 100, page_size: 50, raw_days: 7, retention_days: 365, delay_alert_ms: 5000 };
// 方程式新闻：public_rest，没有页面类参数；数值取线上实例（timeout_seconds=8）。
const EQN_DEFAULTS = { collector_enabled: true, mode: "public_rest", poll_seconds: 10, timeout_seconds: 8, heartbeat_seconds: 5, max_retries: 5,
  retry_seconds: 30, max_backoff_seconds: 900, recovery_seconds: 3600, batch_size: 100, page_size: 50, raw_days: 7, retention_days: 365, delay_alert_ms: 5000 };
// 中台 options_for：两种采集方式互不接受对方的参数。
const INCOMPATIBLE = { eqn: ["poll_ms", "jin10_categories", "category_interval_seconds", "connect_seconds"], cls: ["poll_seconds"], jin10: ["poll_seconds"] };
const PLATFORMS = ["cls", "jin10", "eqn"];
// 三路频道：键、上游名称、统一分类（eqn.py 的 EQN）。
const EQN = [["pricechange", "价格异动", "价格异动"], ["oi", "OI价格异动", "OI异动"], ["major", "加密重大行情", "重大行情"]];
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function createFlashMock({ manageable = true, settleMs = 800, now = () => Date.now(), eqnScenario = "healthy" } = {}) {
  const iso = (t = now()) => new Date(t).toISOString();
  const flash = {};
  const runs = { cls: [], jin10: [], eqn: [] };
  const failures = { cls: [], jin10: [], eqn: [] };
  const log = [];
  for (const p of PLATFORMS) {
    const rest = p === "eqn";
    flash[p] = { platform: p, kind: "flash", enabled: true, manageable, options: { ...(rest ? EQN_DEFAULTS : DEFAULTS) }, desired: "running", state: "running", health: "running",
      generation: 0, failures: 0, last_error: null, event_floor: 0, checkpoint: { message_key: "id:1", published_at: iso(now() - 60000) },
      restart_required: [...(rest ? [] : ["DP_FLASH_BROWSER"]), "DP_FLASH_CA_FILE", "DP_FLASH_LOG_LEVEL", "DP_FLASH_SPOOL", "DP_FLASH_ORG_ID", "PG*"],
      worker_started_at: iso(now() - 3600000), connected_at: iso(now() - 3590000),
      heartbeat_at: iso(), received_at: iso(now() - 30000), collected_at: iso(now() - 30000), next_retry_at: null, settleAt: 0 };
    runs[p].push(run(p, "stream", rest ? { status: "running", inserted: 97, duplicates: 277, compensated: 96 } : { status: "running", inserted: 42, updated: 3, duplicates: 7 }));
  }
  failures.cls.push(failure("cls", { stage: "ingest", reason: "invalid_entry", retryable: true, message_key: "id:2561001" }));
  failures.cls.push(failure("cls", { stage: "recovery", reason: "range_not_visible", retryable: false,
    range_start: iso(now() - 7200000), range_end: iso(now() - 5400000) }));
  failures.eqn.push(failure("eqn", { stage: "eqn_oi", reason: "eqn_http_503", retryable: true, message_key: null }));
  failures.eqn.push(failure("eqn", { stage: "eqn_major", reason: "eqn_anchor_missing", retryable: false, range_start: iso(now() - 5400000), range_end: iso(now() - 4800000) }));
  failures.eqn.push(failure("eqn", { stage: "eqn_pricechange", reason: "eqn_transport", retryable: true, status: "recovered", resolved_at: iso(now() - 3000000), occurred_at: iso(now() - 3100000) }));

  // 方程式新闻三路频道的原始断点（中台 checkpoint.channels 去掉 pending/recent 前的样子）。
  // okAgo：最近一次成功检查距现在多久；运行中时每次读取都按它刷新，模拟持续轮询（大多是 304）。
  const eqn = { since: iso(now() - 86400000), limited_until: null, channels: {} };
  for (const [key, , ] of EQN) {
    eqn.channels[key] = { okAgo: 3000, checks: 388, not_modified: 383, responses: 5, failures: 0, latest_id: String(22790 + EQN.findIndex(([k]) => k === key)),
      http_status: 304, initialized: true, published_at: iso(now() - 3600000), last_stored_at: iso(now() - 3500000), last_error: null, next_retry_at: null, gap: null, pending: null };
  }
  function scenario(name) {
    for (const c of Object.values(eqn.channels)) Object.assign(c, { okAgo: 3000, failures: 0, last_error: null, next_retry_at: null, gap: null, pending: null, http_status: 304 });
    eqn.limited_until = null;
    if (name === "degraded") {
      Object.assign(eqn.channels.oi, { okAgo: 95000, failures: 4, last_error: "eqn_http_503", http_status: 503, next_retry_at: iso(now() + 20000) });
      Object.assign(eqn.channels.major, { gap: { from: "22788", reason: "eqn_anchor_missing" }, pending: { target: "22788", before: "22791" } });
    }
    if (name === "rate_limited") {
      eqn.limited_until = iso(now() + 120000);
      for (const c of Object.values(eqn.channels)) Object.assign(c, { last_error: "eqn_http_429", http_status: 429 });
    }
  }
  scenario(eqnScenario);
  const eqnStats = { live: 2, official: "3810.50" };
  // 同 management._eqn_status：期望运行时，限流 → rate_limited；连续失败 ≥3、超过 60 秒没有成功或有缺口 → degraded；有失败 → retrying。
  function eqnStatus(s) {
    const expected = s.enabled && s.options.collector_enabled && s.desired === "running";
    const limited = eqn.limited_until && Date.parse(eqn.limited_until) > now() ? eqn.limited_until : null;
    const channels = {};
    for (const [key, name, category] of EQN) {
      const { okAgo, pending, gap, ...c } = eqn.channels[key];
      const running = s.state === "running";
      const success = running ? iso(now() - okAgo) : c.last_success_at ?? iso(now() - okAgo);
      const since = Date.parse(success ?? s.connected_at);
      const missed = now() - since > 60000;
      let health = success ? "running" : "connecting";
      if (!expected) health = s.state;
      else if (limited) health = "rate_limited";
      else if (c.failures >= 3 || missed || gap) health = "degraded";
      else if (c.failures) health = "retrying";
      channels[key] = { name, category, health, recovering: Boolean(pending), gap, ...c,
        last_success_at: success, last_check_at: running ? iso(now() - Math.min(okAgo, 4000)) : success };
    }
    return { since: eqn.since, limited_until: limited, channels };
  }

  function run(platform, trigger, extra = {}) {
    return { id: randomUUID(), platform, trigger, operation_id: null, status: "running", created_at: iso(), started_at: iso(), finished_at: null,
      start_time: null, end_time: null, attempts: 1, inserted: 0, updated: 0, duplicates: 0, compensated: 0, rejected: 0, doneAt: now() + settleMs, ...extra };
  }
  function failure(platform, extra) {
    return { id: randomUUID(), run_id: null, platform, job_status: "failed", message_key: null, occurred_at: iso(now() - 600000), next_retry_at: null,
      resolved_at: null, range_start: null, range_end: null, retries: 0, status: "open", ...extra };
  }
  // 命令受理后过 settleMs 才「执行」，用来验证页面不把 202 当成功。
  function settle(s) {
    if (s.settleAt && now() >= s.settleAt) {
      s.settleAt = 0;
      s.state = s.enabled && s.options.collector_enabled ? s.desired : "stopped";
      s.health = s.state;
      if (s.state === "running") { s.connected_at = iso(); s.heartbeat_at = iso(); }
    }
    if (!s.enabled || !s.options.collector_enabled) { s.state = "stopped"; s.health = "stopped"; }
    if (s.state === "running") s.heartbeat_at = iso();
  }
  const view = (p) => {
    const s = flash[p];
    settle(s);
    const { settleAt, ...out } = s;
    const result = { ...out, uptime_seconds: s.state === "running" ? 3600 : null };
    if (p === "eqn") {
      result.checkpoint = eqnStatus(s);
      const statuses = new Set(Object.values(result.checkpoint.channels).map((c) => c.health));
      if (result.health === "running" && statuses.has("degraded")) result.health = "degraded";
      if (result.health === "running" && result.checkpoint.limited_until) result.health = "rate_limited";
    }
    return result;
  };
  const runView = (r) => { if (r.status === "running" && r.trigger !== "stream" && now() >= r.doneAt) Object.assign(r, r.outcome ?? { status: "succeeded", inserted: 2, updated: 1, duplicates: 18 }, { finished_at: iso() });
    const { doneAt, outcome, request, ...out } = r; return { ...out, elapsed_ms: String((Date.parse(r.finished_at ?? iso()) - Date.parse(r.started_at))) }; };

  const problem = (status, code, detail) => ({ status, body: { code, message: code, request_id: randomUUID().slice(0, 8), detail } });

  function handle(method, url, body) {
    const path = url.pathname;
    let m;
    if (method === "GET" && path === "/v1/monitoring") return { status: 200, body: { flash: PLATFORMS.map(view), sources: [], runs: [], quality: {}, costs: {}, recent_errors: [] } };
    if ((m = path.match(/^\/v1\/collectors\/(cls|jin10|eqn)\/settings$/))) {
      const p = m[1];
      if (method === "GET") return { status: 200, body: view(p) };
      if (method === "PUT") {
        if (!manageable) return problem(403, "forbidden");
        if (typeof body?.enabled !== "boolean") return problem(422, "unprocessable_entity", "enabled 必填布尔");
        const opts = body.options ?? {};
        for (const [k, v] of Object.entries(opts)) {
          if (k === "collector_enabled") { if (typeof v !== "boolean") return problem(422, "unprocessable_entity", k); continue; }
          if (INCOMPATIBLE[p].includes(k)) return problem(422, "incompatible_transport", `${p} 不接受 ${k}`);
          if (k === "collector_type" || !RANGES[k]) return problem(422, "unprocessable_entity", `未知参数 ${k}`);
          if (!Number.isInteger(v) || v < RANGES[k][0] || v > RANGES[k][1]) return problem(422, "unprocessable_entity", `${k} 超出范围`);
        }
        const merged = { ...flash[p].options, ...opts };
        if (merged.retry_seconds > merged.max_backoff_seconds) return problem(422, "unprocessable_entity", "retry_seconds 大于 max_backoff_seconds");
        if (merged.raw_days > merged.retention_days) return problem(422, "unprocessable_entity", "raw_days 长于 retention_days");
        Object.assign(flash[p], { enabled: body.enabled, options: merged, settleAt: now() + settleMs });
        log.push({ p, method, body });
        return { status: 200, body: view(p) };
      }
    }
    if ((m = path.match(/^\/v1\/collectors\/(wechat|xiaohongshu|douyin|x)\/settings$/)) && method === "GET")
      return { status: 200, body: { platform: m[1], enabled: false, manageable, collector_type: m[1] === "wechat" ? "weixinmp_v1" : null } };
    if ((m = path.match(/^\/v1\/collectors\/(cls|jin10|eqn)\/commands$/)) && method === "POST") {
      const p = m[1], s = flash[p], a = body?.action;
      if (!manageable) return problem(403, "forbidden");
      log.push({ p, method, body });
      if (["start", "resume", "pause", "stop", "restart"].includes(a)) {
        if (!s.enabled || !s.options.collector_enabled) return problem(409, "conflict", "平台或采集器开关关闭");
        if (a === "resume" && s.desired !== "paused") return problem(409, "conflict", "当前不是暂停");
        s.desired = a === "pause" ? "paused" : a === "stop" ? "stopped" : "running";
        if (a === "restart") { s.generation += 1; s.state = "connecting"; s.health = "connecting"; }
        s.settleAt = now() + settleMs;
        return { status: 202, body: view(p) };
      }
      if (a === "sync" || a === "backfill") {
        if (!UUID.test(body.operation_id ?? "")) return problem(422, "unprocessable_entity", "operation_id 必填 UUID");
        const request = JSON.stringify([a, body.start_time ?? null, body.end_time ?? null]);
        const old = runs[p].find((r) => r.operation_id === body.operation_id);
        if (old) return old.request === request ? { status: 202, body: runView(old) } : problem(409, "conflict", "同一操作 ID 参数不同");
        if (a === "backfill") {
          const st = Date.parse(body.start_time), en = Date.parse(body.end_time);
          if (!/[zZ]|[+-]\d\d:\d\d$/.test(body.start_time ?? "") || !/[zZ]|[+-]\d\d:\d\d$/.test(body.end_time ?? "")) return problem(422, "unprocessable_entity", "需要带时区时间");
          if (!(st < en)) return problem(422, "unprocessable_entity", "开始须早于结束");
          if (en > now() + 1000) return problem(422, "unprocessable_entity", "结束不能晚于现在");
          if (en - st > s.options.recovery_seconds * 1000) return problem(422, "unprocessable_entity", "超过单次补采范围");
        }
        const r = run(p, a, { operation_id: body.operation_id, start_time: body.start_time ?? null, end_time: body.end_time ?? null, request,
          outcome: a === "backfill" ? { status: "failed", inserted: 1, duplicates: 5 } : undefined });
        if (a === "backfill") failures[p].unshift(failure(p, { stage: "backfill", reason: "coverage_unverified", retryable: true, run_id: r.id, range_start: body.start_time, range_end: body.end_time, occurred_at: iso() }));
        runs[p].unshift(r);
        return { status: 202, body: runView(r) };
      }
      if (a === "retry" || a === "close") {
        const f = failures[p].find((x) => x.id === body.failure_id);
        if (!f) return problem(404, "not_found");
        if (a === "retry") { if (!f.retryable || f.status !== "open") return problem(409, "conflict", "不可重试"); f.status = "retrying"; f.retries += 1; f.next_retry_at = iso(now() + 30000); }
        else { if (!["open", "retrying"].includes(f.status)) return problem(409, "conflict", "已结单"); f.status = "closed"; f.resolved_at = iso(); }
        return { status: 202, body: view(p) };
      }
      return problem(422, "unprocessable_entity", "未知 action");
    }
    if (method === "GET" && path === "/v1/flash-news/stats") {
      const want = url.searchParams.get("platform");
      const end = Date.parse(url.searchParams.get("end_time") ?? iso()), start = Date.parse(url.searchParams.get("start_time") ?? iso(now() - 3600000 * 8));
      if (!(end > start) || end - start > 31 * 86400000) return problem(422, "unprocessable_entity", "区间不合法");
      const hours = [];
      for (let t = Math.ceil(start / 3600000) * 3600000; t < end; t += 3600000) hours.push({ bucket: iso(t), added: (t / 3600000) % 5 === 0 ? 0 : 6 + ((t / 3600000) % 7) });
      const platforms = PLATFORMS.filter((p) => !want || p === want).map((p) => {
        const added = hours.reduce((n, h) => n + h.added, 0);
        const common = { platform: p, health: view(p).health, uptime_seconds: 3600, added, updates: p === "eqn" ? 0 : 3, withdrawn: p === "eqn" ? 0 : 1, today: 50,
          measured: 48, avg_ms: "120.5", p50_ms: 90.2, p95_ms: 284.3, p99_ms: 370.1, max_ms: "391.6", delay_alert_ms: flash[p].options.delay_alert_ms, delay_alerts: 0,
          failures: failures[p].length, unresolved: failures[p].filter((f) => ["open", "retrying"].includes(f.status)).length, disconnects: 0, retries: 0, rejected: 0, hours, minutes: [] };
        // 方程式新闻：没有重点和页面观察（DOM）指标；补采（含启动基线）占大头，实时延迟只按实时样本统计。
        if (p === "eqn") return { ...common, important: 0, important_ratio: 0, compensated: Math.max(0, added - eqnStats.live), duplicates: 277,
          p95_capture_ms: null, max_capture_ms: null, p95_dom_ingest_ms: null, max_dom_ingest_ms: null, p95_dom_delivery_ms: null, max_dom_delivery_ms: null, dom_delay_alerts: 0,
          avg_delivery_ms: "3646730.69", live_official_samples: eqnStats.live, avg_official_ms: eqnStats.live ? eqnStats.official : null };
        return { ...common, important: 4, important_ratio: 0.08, compensated: 1, duplicates: 12, p95_dom_ingest_ms: 342.9, dom_delay_alerts: 0,
          avg_delivery_ms: null, live_official_samples: 0, avg_official_ms: null };
      });
      return { status: 200, body: { start_time: iso(start), end_time: iso(end), total: platforms.reduce((n, p) => n + p.added, 0), platforms } };
    }
    if (method === "GET" && path === "/v1/collection-jobs") {
      const p = url.searchParams.get("platform");
      if (!runs[p]) return { status: 200, body: { items: [], next_cursor: null } };
      const limit = Number(url.searchParams.get("limit") ?? 50), cursor = url.searchParams.get("cursor");
      const all = runs[p].map(runView);
      const from = cursor ? all.findIndex((r) => r.id === cursor) + 1 : 0;
      const items = all.slice(from, from + limit);
      return { status: 200, body: { items, next_cursor: from + limit < all.length ? items.at(-1).id : null } };
    }
    if (method === "GET" && path === "/v1/collection-failures") {
      const p = url.searchParams.get("platform");
      if (!failures[p]) return { status: 200, body: [] };
      const open = url.searchParams.get("unresolved_only") === "true";
      const offset = Number(url.searchParams.get("offset") ?? 0), limit = Number(url.searchParams.get("limit") ?? 50);
      return { status: 200, body: failures[p].filter((f) => !open || ["open", "retrying"].includes(f.status)).slice(offset, offset + limit) };
    }
    if (method === "GET" && path === "/v1/sources") return { status: 200, body: [] };
    return problem(404, "not_found");
  }

  const server = createServer(async (request, response) => {
    const chunks = [];
    for await (const c of request) chunks.push(c);
    let body = null;
    try { body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString("utf8")) : null; } catch { body = null; }
    const out = handle(request.method, new URL(request.url, "http://mock"), body);
    response.writeHead(out.status, { "Content-Type": "application/json; charset=utf-8", "X-Request-ID": out.body?.request_id ?? "mock" });
    response.end(JSON.stringify(out.body));
  });
  return { server, flash, runs, failures, log, handle, eqn, eqnStats, scenario };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const port = Number(process.env.FLASH_MOCK_PORT || 18799);
  createFlashMock({ manageable: process.env.FLASH_MOCK_READONLY !== "1", settleMs: 2500, eqnScenario: process.env.FLASH_MOCK_EQN || "healthy" }).server.listen(port, "127.0.0.1", () =>
    console.log(`flash mock on http://127.0.0.1:${port}`));
}
