// PC 运营台本机服务：提供 web/pc 页面，并按白名单把同源 /v1、/v2 请求转给数据中台。
// 只在本机监听。浏览器不持有任何凭据：配置了 PC_API_TOKEN 时由这里加 Bearer，
// 否则不带 Authorization，交给中台本机免登录开发模式（见 Data_Platform/docs/012-信息源权限.md）。
// 不转发 DeepSeek、Agent 工具和任意外链；写操作只接受同源 JSON。
//   node scripts/serve-pc.mjs            → http://127.0.0.1:4178/
//   DATA_PLATFORM_URL  中台地址，默认 http://127.0.0.1:18761
//   PC_API_TOKEN       可选的成员令牌，只在服务端使用
//   DATA_PLATFORM_DIR  中台代码目录，默认同仓 ../Data_Platform；用来启动本机采集程序
// /pc/workers 管理本机采集程序（见 scripts/pc-workers.mjs）：只接受同源 JSON 写请求，平台名走白名单。
import { analysisBody, analysisRoute, fusionAllowed, markAnalysis } from "./analysis-routes.mjs";
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";
import { createWorkers, WORKER_PLATFORMS } from "./pc-workers.mjs";

const pcRoot = new URL("../web/pc/", import.meta.url);
const mobileRoot = new URL("../web/mobile/", import.meta.url);
// 与手机端共用、且不依赖 DOM 的模块。
const SHARED = new Set(["contents-api.mjs", "reader-model.mjs", "data.mjs", "listen-api.mjs"]);
const types = {
  ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
};

const U = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const PLATFORM = "(?:x|wechat|douyin|xiaohongshu|cls|jin10|eqn)";
const re = (source) => new RegExp(`^${source}$`, "i");
// 每条规则：方法、路径、允许的查询参数。查询参数逐个检查，未列出的一律拒绝。
const ROUTES = [
  // 实时快讯只开放管理与监控：命令仅限三路快讯（财联社、金十数据、方程式新闻）；不转发快讯列表、增量和 SSE（阅读在客户端底栏）。
  ["POST", re("/v1/collectors/(?:cls|jin10|eqn)/commands"), []],
  ["GET", re("/v1/flash-news/stats"), ["platform", "start_time", "end_time"]],
  ["GET", re("/v1/monitoring"), []],
  ["GET", re("/v1/sources"), ["include_latest"]],
  ["GET", re(`/v1/collectors/${PLATFORM}/settings`), []],
  ["PUT", re(`/v1/collectors/${PLATFORM}/settings`), []],
  ["GET", re(`/v1/sources/${U}/collection-schedule`), []],
  ["PUT", re(`/v1/sources/${U}/collection-schedule`), []],
  ["GET", re(`/v1/sources/${U}/collection-jobs`), ["limit", "collector_type"]],
  ["POST", re(`/v1/sources/${U}/collection-jobs`), []],
  ["GET", re(`/v1/sources/${U}/collection-jobs/${U}`), []],
  ["POST", re(`/v1/sources/${U}/collection-jobs/${U}/retry`), []],
  // 只开放关注与取消关注；暂停、归档、删除申请不在运营台范围内。
  ["POST", re(`/v1/sources/${U}/actions/(subscribe|unsubscribe)`), []],
  // 全关注采集批次：每次只发起一个文章平台（不含三路快讯）；进度只按批次 ID 查，不接受其他路径。
  ["POST", re("/v1/collectors/(?:x|wechat|douyin|xiaohongshu)/batches"), []],
  ["GET", re("/v1/collection-batches"), ["platform", "limit"]],
  ["GET", re(`/v1/collection-batches/${U}`), []],
  ["GET", re("/v1/collection-jobs"), ["batch_id", "platform", "collector_type", "source_id", "status", "created_from", "created_to", "cursor", "limit"]],
  ["GET", re("/v1/collection-failures"), ["batch_id", "platform", "collector_type", "source_id", "unresolved_only", "limit", "offset"]],
  ["GET", re("/v1/contents"), ["query", "platform", "cursor", "limit"]],
  ["GET", re(`/v1/contents/${U}(?:/versions/[1-9]\\d{0,8})?`), []],
  ["GET", re(`/v2/contents/${U}(?:/versions/[1-9]\\d{0,8})?`), []],
  ["GET", re(`/v2/contents/${U}/versions/[1-9]\\d{0,8}/media/${U}`), ["variant"]],
];
const loopbackHost = /^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?$/i;
const loopbackPeer = new Set(["127.0.0.1", "::1", "::ffff:127.0.0.1"]);
const MAX_BODY = 4096;

function answer(response, status, code) {
  response.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
  response.end(JSON.stringify({ code }));
}

export function matchRoute(method, url) {
  const route = ROUTES.find(([m, pattern]) => m === method && pattern.test(url.pathname));
  if (!route) return ROUTES.some(([, pattern]) => pattern.test(url.pathname)) ? "method" : null;
  for (const [key, value] of url.searchParams) {
    if (!route[2].includes(key) || value.length > 200) return "query";
  }
  if (url.searchParams.has("variant") && url.searchParams.get("variant") !== "thumbnail") return "query";
  return "ok";
}

async function readBody(request) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > MAX_BODY) throw Object.assign(new Error("too large"), { status: 413, code: "body_too_large" });
    chunks.push(chunk);
  }
  const body = Buffer.concat(chunks);
  try { JSON.parse(body.toString("utf8") || "null"); } catch {
    throw Object.assign(new Error("bad json"), { status: 400, code: "invalid_json" });
  }
  return body;
}

export function createPcServer({ upstream = "http://127.0.0.1:18761", token, manual = process.env.READER_FUSION === "manual", fusion = process.env.READER_FUSION === "simulation", fetcher = globalThis.fetch, workers = null } = {}) {
  const upstreamOrigin = new URL(upstream).origin;
  const analysis = Boolean(token) && fusionAllowed(fusion || manual,upstreamOrigin);

  async function proxy(request, response, url) {
    const media = url.pathname.includes("/media/");
    const headers = { Accept: media ? "image/*, video/*" : "application/json" };
    if (media && !url.search && /^bytes=(?:\d+-\d*|-\d+)$/.test(request.headers.range || "")) headers.Range=request.headers.range;
    if (token) headers.Authorization = `Bearer ${token}`;
    let body;
    if (request.method !== "GET") {
      if (!/^application\/json(?:\s*;|$)/i.test(request.headers["content-type"] ?? "")) return answer(response, 415, "json_required");
      body = await readBody(request);
      if (url.pathname.includes("/analysis") && !analysisBody(url.pathname, body)) return answer(response,422,"invalid_analysis");
      headers["Content-Type"] = "application/json";
    }
    const abort = new AbortController();
    response.once("close", () => abort.abort());
    const timer = setTimeout(() => abort.abort(), media ? 30000 : 20000);
    try {
      const upstreamResponse = await fetcher(new URL(url.pathname + url.search, upstreamOrigin), {
        method: request.method, headers, body, redirect: "error", signal: abort.signal,
      });
      const forwarded = { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" };
      for (const name of ["content-type", "content-length", "content-range", "accept-ranges", "x-request-id", "retry-after"]) {
        const value = upstreamResponse.headers.get(name);
        if (value) forwarded[name] = value;
      }
      response.writeHead(upstreamResponse.status, forwarded);
      if (upstreamResponse.body) await pipeline(Readable.fromWeb(upstreamResponse.body), response);
      else response.end();
    } catch {
      if (response.headersSent) response.destroy();
      else answer(response, 502, "data_platform_unavailable");
    } finally {
      clearTimeout(timer);
    }
  }

  const json = (response, status, value) => {
    response.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
    response.end(JSON.stringify(value));
  };
  async function workerRoute(request, response, path, host) {
    if (!workers) return answer(response, 404, "not_found");
    if (path === "/pc/workers") {
      if (request.method !== "GET") return answer(response, 405, "method_not_allowed");
      return json(response, 200, { available: workers.available(), items: await workers.status() });
    }
    const match = /^\/pc\/workers\/([a-z]+)\/(start|stop)$/.exec(path);
    if (!match || !WORKER_PLATFORMS.includes(match[1])) return answer(response, 404, "not_found");
    if (request.method !== "POST") return answer(response, 405, "method_not_allowed");
    if (request.headers.origin !== `http://${host}`) return answer(response, 403, "same_origin_required");
    if (!/^application\/json(?:\s*;|$)/i.test(request.headers["content-type"] ?? "")) return answer(response, 415, "json_required");
    try {
      await readBody(request);
      json(response, 200, await workers[match[2]](match[1]));
    } catch (error) {
      answer(response, error.status || 500, error.code || "worker_failed");
    }
  }

  return createServer(async (request, response) => {
    const peerOk = loopbackPeer.has(request.socket.remoteAddress);
    const host = request.headers.host ?? "";
    if (!peerOk || !loopbackHost.test(host)) return answer(response, 403, "local_only");
    const url = new URL(request.url, `http://${host}`);
    const path = url.pathname;

    if (path.startsWith("/v1/") || path.startsWith("/v2/")) {
      let verdict;
      if (path.includes("/analysis")) {
        const code = analysis ? analysisRoute(url, request.method,manual) : 404;
        if (code !== 200) return answer(response,code,"analysis_unavailable");
        if (request.headers["sec-fetch-site"] === "cross-site" || ["forwarded","x-forwarded-for","x-forwarded-host","x-forwarded-proto"].some(k => k in request.headers)) return answer(response,403,"origin_denied");
        verdict = "ok";
      } else verdict = matchRoute(request.method, url);
      if (verdict === null) return answer(response, 404, "not_found");
      if (verdict === "method") return answer(response, 405, "method_not_allowed");
      if (verdict === "query") return answer(response, 400, "invalid_query");
      // 写操作只接受本页发起的请求：Origin 必须与当前地址一致，防止别的本机网页借用开发身份。
      if (request.method !== "GET" && request.headers.origin !== `http://${host}`) return answer(response, 403, "same_origin_required");
      try {
        await proxy(request, response, url);
      } catch (error) {
        if (!response.headersSent) answer(response, error.status || 500, error.code || "proxy_failed");
      }
      return;
    }

    if (path === "/pc/workers" || path.startsWith("/pc/workers/")) return workerRoute(request, response, path, host);

    if (!["GET", "HEAD"].includes(request.method)) return answer(response, 405, "method_not_allowed");
    let file = null;
    if (path === "/") file = new URL("index.html", pcRoot);
    else if (/^\/[a-z-]+\.(?:mjs|css)$/.test(path)) file = new URL(path.slice(1), pcRoot);
    else if (/^\/assets\/[a-z0-9-]+\.(?:svg|png)$/.test(path)) file = new URL(path.slice(1), pcRoot);
    else if (analysis && ["/mobile/fusion-panel.mjs","/mobile/manual-panel.mjs","/mobile/fusion.css"].includes(path)) file=new URL(path.slice(8),mobileRoot);
    else if (/^\/mobile\/[a-z-]+\.mjs$/.test(path) && SHARED.has(path.slice(8))) file = new URL(path.slice(8), mobileRoot);
    if (!file) return answer(response, 404, "not_found");
    try {
      let content = await readFile(file);
      if (path === "/" && analysis) content = Buffer.from(markAnalysis(content.toString(),manual));
      response.writeHead(200, {
        "Content-Type": types[extname(file.pathname)] ?? "application/octet-stream",
        "Content-Length": content.length, "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff",
        ...(path === "/" && { "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'" }),
      });
      response.end(request.method === "HEAD" ? undefined : content);
    } catch (error) {
      answer(response, error.code === "ENOENT" ? 404 : 500, error.code === "ENOENT" ? "not_found" : "file_unavailable");
    }
  });
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  const port = Number(process.env.PC_PORT || 4178);
  const upstream = process.env.DATA_PLATFORM_URL || "http://127.0.0.1:18761";
  const token = process.env.PC_API_TOKEN?.trim() || undefined;
  const dataPlatformDir = process.env.DATA_PLATFORM_DIR || fileURLToPath(new URL("../../Data_Platform/", import.meta.url));
  const workers = createWorkers({ dataPlatformDir });
  // 运营台退出时一并结束它启动的采集程序；其他终端里手动启动的不受影响。
  for (const signal of ["SIGINT", "SIGTERM", "SIGBREAK"]) process.on(signal, () => { workers.stopAll(); process.exit(0); });
  createPcServer({ upstream, token, workers }).listen(port, "127.0.0.1", () => {
    console.log(`PC 运营台 http://127.0.0.1:${port}/ · 中台 ${new URL(upstream).origin} · ${token ? "使用成员令牌" : "使用中台本机开发身份"}`);
  });
}
