// 运营台的中台接口层。请求都发往同源的 /v1、/v2，由 scripts/serve-pc.mjs 按白名单转发。
// 读接口短时缓存，避免切换页面时重复请求；写操作成功后清掉相关缓存。
import { createContentsClient } from "/mobile/contents-api.mjs";
import { PLATFORMS, uuid, scheduleOf } from "./model.mjs";

const client = createContentsClient({ onUnauthorized: () => {}, timeoutMs: 15000, log: () => {} });
const cache = new Map();
const TTL = 20000;

function cached(key, load, ttl = TTL) {
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < ttl) return hit.value;
  const value = load().catch((error) => { cache.delete(key); throw error; });
  cache.set(key, { at: Date.now(), value });
  return value;
}
export const invalidate = (...prefixes) => {
  for (const key of cache.keys()) if (!prefixes.length || prefixes.some((p) => key.startsWith(p))) cache.delete(key);
};

const get = (path, signal) => client.request(path, { endpoint: path.split("?")[0], signal });
const send = (method, path, body) => client.request(path, { method, body, endpoint: path });
const qs = (params) => new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== "")).toString();
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// 批次写接口单独发：中台 409 的 detail 可能是对象（batch_in_progress 带 batch_id），共用客户端只保留字符串。
async function batchWrite(path, body) {
  let response;
  try {
    response = await fetch(path, { method: "POST", cache: "no-store", signal: AbortSignal.timeout(45000),
      headers: { Accept: "application/json", "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (error) {
    throw Object.assign(new Error("batch request failed"), { status: 0, kind: error?.name === "TimeoutError" ? "timeout" : "network" });
  }
  const data = /json/i.test(response.headers.get("content-type") || "") ? await response.json().catch(() => null) : null;
  if (!response.ok) {
    const detail = data?.detail;
    throw Object.assign(new Error(`batch request ${response.status}`), {
      status: response.status, requestId: response.headers.get("x-request-id") || undefined,
      code: typeof detail === "string" ? detail : typeof detail?.reason === "string" ? detail.reason : data?.code,
      batchId: typeof detail?.batch_id === "string" ? detail.batch_id : null,
    });
  }
  return data;
}
const afterBatch = () => invalidate("jobs:", "failures:", "sources", "monitoring", "sjobs:", "batches:");

export const api = {
  monitoring: () => cached("monitoring", () => get("/v1/monitoring")),
  sources: () => cached("sources", () => get("/v1/sources?include_latest=true")),
  settings: () => cached("settings", async () => {
    const entries = await Promise.all(PLATFORMS.filter((p) => !p.planned).map(async (p) => {
      try { return [p.id, await get(`/v1/collectors/${p.id}/settings`)]; } catch (error) { return [p.id, { error }]; }
    }));
    return new Map(entries);
  }),
  failures: ({ unresolved = true, limit = 200, platform } = {}) =>
    cached(`failures:${unresolved}:${limit}:${platform ?? ""}`, () => get(`/v1/collection-failures?${qs({ unresolved_only: unresolved, limit, platform })}`)),
  // 跨来源任务：按创建时间往回翻页，直到早于 since 或达到页数上限。
  jobsSince: (since, { platform, status, maxPages = 10 } = {}) => cached(`jobs:${since}:${platform ?? ""}:${status ?? ""}`, async () => {
    const items = [];
    let cursor = null;
    for (let page = 0; page < maxPages; page++) {
      const data = await get(`/v1/collection-jobs?${qs({ limit: 200, created_from: since, platform, status, cursor })}`);
      items.push(...(data.items ?? []));
      cursor = data.next_cursor;
      if (!cursor) return { items, complete: true };
    }
    return { items, complete: false };
  }),
  jobsPage: ({ platform, status, cursor, limit = 50 } = {}) => get(`/v1/collection-jobs?${qs({ platform, status, cursor, limit })}`),
  sourceJobs: (id, limit = 20) => cached(`sjobs:${id}`, () => get(`/v1/sources/${id}/collection-jobs?limit=${limit}`)),
  job: (sourceId, jobId) => cached(`job:${jobId}`, () => get(`/v1/sources/${sourceId}/collection-jobs/${jobId}`)),
  schedule: (id) => cached(`schedule:${id}`, () => get(`/v1/sources/${id}/collection-schedule`), 60000),
  // 中台没有批量读频率的接口，这里按来源逐个读，最多 6 个并发；单个失败不影响其余。
  async schedules(ids, { concurrency = 6 } = {}) {
    const out = new Map();
    const queue = [...ids];
    const worker = async () => {
      while (queue.length) {
        const id = queue.shift();
        try { out.set(id, scheduleOf(await api.schedule(id))); } catch (error) { out.set(id, scheduleOf({ error })); }
      }
    };
    await Promise.all(Array.from({ length: Math.min(concurrency, queue.length) }, worker));
    return out;
  },
  // 内容按页读取，统计用；上限防止一次拉太多。
  contentsAll: ({ maxPages = 30 } = {}) => cached("contents:all", async () => {
    const items = [];
    let cursor = null;
    for (let page = 0; page < maxPages; page++) {
      const data = await get(`/v1/contents?${qs({ limit: 100, cursor })}`);
      items.push(...(data.items ?? []));
      cursor = data.next_cursor;
      if (!cursor) return { items, complete: true };
    }
    return { items, complete: false };
  }, 60000),
  contentsPage: ({ platform, query, cursor, limit = 30 } = {}) => get(`/v1/contents?${qs({ platform, query, cursor, limit })}`),

  // 本机采集程序（由 scripts/serve-pc.mjs 管理，不经过中台）。
  workers: async () => { const r = await fetch("/pc/workers", { cache: "no-store" }); if (!r.ok) throw Object.assign(new Error("workers"), { status: r.status }); return r.json(); },

  // ── 写操作：调用方必须先经过确认框 ──
  async worker(platform, action) {
    const r = await fetch(`/pc/workers/${platform}/${action}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(data.code || "worker_failed"), { status: r.status, code: data.code });
    return data;
  },
  // ── 实时快讯：只用管理与监控接口，不读快讯正文（阅读在客户端底栏） ──
  // 统计按本地入库时间，区间不超过 31 天；不传区间时中台取北京时间今天零点到现在。
  flashStats: ({ platform, start, end } = {}) => cached(`flash:stats:${platform ?? ""}:${start ?? ""}:${end ?? ""}`,
    () => get(`/v1/flash-news/stats?${qs({ platform, start_time: start, end_time: end })}`), 5000),
  flashSettings: (platform) => get(`/v1/collectors/${platform}/settings`),
  flashJobs: ({ platform, cursor, limit = 50 }) => get(`/v1/collection-jobs?${qs({ platform, cursor, limit })}`),
  // 异常按 offset 翻页，返回不足 limit 即末页。快讯查询不传 source_id / collector_type。
  flashFailures: ({ platform, unresolved = true, offset = 0, limit = 50 }) =>
    get(`/v1/collection-failures?${qs({ platform, unresolved_only: unresolved, limit, offset })}`),
  // body 由调用方组装：sync / backfill 的 operation_id 在一次新请求时生成，重试同一请求时原样复用。
  async flashCommand(platform, body) {
    try { return await send("POST", `/v1/collectors/${platform}/commands`, body); }
    finally { invalidate("settings", "monitoring", "flash:"); }
  },
  async setPlatform(platform, enabled, options) {
    // 只传改动过的 options；快讯平台不传 collector_type，文章平台不传快讯 options。
    const result = await send("PUT", `/v1/collectors/${platform}/settings`, options && Object.keys(options).length ? { enabled, options } : { enabled });
    invalidate("settings", "jobs:", "monitoring");
    return result;
  },
  async setSchedule(id, { enabled, interval }) {
    const result = await send("PUT", `/v1/sources/${id}/collection-schedule`, { enabled, interval_seconds: interval });
    invalidate(`schedule:${id}`, "sources");
    return result;
  },
  async collectNow(id) {
    const result = await send("POST", `/v1/sources/${id}/collection-jobs`, { operation_id: uuid() });
    invalidate(`sjobs:${id}`, "jobs:", "sources");
    return result;
  },
  // 取消关注只影响当前成员：已采集内容保留；没有人关注时中台停止采集并取消排队中的任务。
  async follow(id, on) {
    const result = await send("POST", `/v1/sources/${id}/actions/${on ? "subscribe" : "unsubscribe"}`, {});
    invalidate("sources", `sjobs:${id}`, "jobs:", "failures:", "monitoring");
    return result;
  },
  async retry(sourceId, jobId) {
    const result = await send("POST", `/v1/sources/${sourceId}/collection-jobs/${jobId}/retry`, {});
    invalidate(`sjobs:${sourceId}`, `job:${jobId}`, "jobs:", "failures:");
    return result;
  },

  // ── 全关注采集批次（Data_Platform/docs/008「全关注采集批次」）：一次一个文章平台 ──
  // 每个平台最近一批，用来在刷新后恢复进度。只缓存几秒，轮询用不缓存的 batch()。
  latestBatch: (platform) => cached(`batches:${platform}`, async () => (await get(`/v1/collection-batches?${qs({ platform, limit: 1 })}`)).items?.[0] ?? null, 3000),
  batch: (id) => get(`/v1/collection-batches/${id}`),
  // 当前失败的账号（带来源显示名与尝试次数）和未解决的历次失败原因，都按批次 ID 查。
  batchJobs: (id, { status, cursor, limit = 200 } = {}) => get(`/v1/collection-jobs?${qs({ batch_id: id, status, cursor, limit })}`),
  batchFailures: (id, { limit = 200, offset = 0 } = {}) => get(`/v1/collection-failures?${qs({ batch_id: id, unresolved_only: true, limit, offset })}`),
  // 每次点击一个新的 operation_id；超时、连不上或代理 502 时沿用原值重发，中台按操作号返回同一批次，不会重复建批。
  async startBatch(platform, operationId) {
    try {
      for (let attempt = 0; ; attempt++) {
        try { return await batchWrite(`/v1/collectors/${platform}/batches`, { operation_id: operationId }); }
        catch (error) {
          if (attempt >= 2 || ![0, 502, 504].includes(error.status)) throw error;
          await sleep(1500 * (attempt + 1));
        }
      }
    } finally { afterBatch(); }
  },
};
