import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { createBridges } from "./mobile-bridges.mjs";
import { createLiveBridge, liveConfig, markLive } from "./live-summary-bridge.mjs";
import { analysisBody, analysisRoute, fusionAllowed, markAnalysis } from "./analysis-routes.mjs";
import { watchMobileSources } from "./mobile-live-reload.mjs";

const appRoot = new URL("../web/mobile/", import.meta.url);
const previewRoot = new URL("../design-preview/mobile-plaza/", import.meta.url);
const files = new Map([
  ["/", new URL("index.html", appRoot)],
  ["/mobile-theme.css", new URL("mobile.css", previewRoot)],
  ["/identity.js", new URL("identity.js", previewRoot)],
  ["/demo-samples.js", new URL("samples.js", previewRoot)],
  ["/marks/tang-sail.svg", new URL("marks/tang-sail.svg", previewRoot)],
]);
const types = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".mp3": "audio/mpeg",
  ".svg": "image/svg+xml",
};

function answer(response, status, code) {
  response.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  });
  response.end(JSON.stringify({ code }));
}

async function proxyContents(request, response, upstreamUrl, authorization) {
  const signal = new AbortController();
  response.once("close", () => signal.abort());
  const streaming = upstreamUrl.pathname.endsWith("/stream");
  const flashStream = upstreamUrl.pathname === "/v1/flash-news/stream";
  const accepts = flashStream ? "text/event-stream" : streaming ? "application/x-ndjson"
    : upstreamUrl.pathname.includes("/images/") ? "image/*"
    : upstreamUrl.pathname.includes("/media/") ? "image/*, video/*, audio/*" : "application/json, audio/*";
  // 音频与 /v2 媒体（图片、视频）需要透传 Range 和长度，便于拖动播放。缩略图不支持 Range（中台返回 416），不转发。
  const audio = /\/speech\/[0-9a-f-]{36}$|^\/v1\/speech\/prompts\//i.test(upstreamUrl.pathname) || v2Media.test(upstreamUrl.pathname);
  const thumbnail = v2Media.test(upstreamUrl.pathname) && upstreamUrl.search === "?variant=thumbnail";
  const headers = { Accept: accepts };
  if (flashStream && request.headers["last-event-id"]) headers["last-event-id"] = request.headers["last-event-id"];
  if (authorization) headers.Authorization = authorization;
  if (audio && !thumbnail && /^bytes=(?:\d+-\d*|-\d+)$/.test(request.headers.range ?? "")) headers.Range = request.headers.range;

  let timeout;
  try {
    let body;
    if (request.method === "POST") {
      if (!/^application\/json(?:\s*;|$)/i.test(request.headers["content-type"] ?? "")) {
        return answer(response, 415, "json_required");
      }
      const chunks = [];
      let length = 0;
      for await (const chunk of request.iterator({ destroyOnReturn: false })) {
        length += chunk.length;
        if (length > 4096) {
          request.resume();
          return answer(response, 413, "body_too_large");
        }
        chunks.push(chunk);
      }
      body = Buffer.concat(chunks, length);
      if (upstreamUrl.pathname.includes("/analysis") && !analysisBody(upstreamUrl.pathname, body)) return answer(response, 422, "invalid_analysis");
      headers["Content-Type"] = "application/json";
    }
    timeout = setTimeout(() => signal.abort(), audio ? 60000 : 15000);
    const upstream = await fetch(upstreamUrl, {
      method: request.method,
      headers,
      body,
      redirect: "error",
      signal: signal.signal,
    });
    if (streaming) clearTimeout(timeout);
    const forwarded = { "Cache-Control": "no-store" };
    for (const name of ["content-type", "x-request-id", "retry-after", "x-content-type-options",
      "accept-ranges", "content-range", "x-accel-buffering", ...(audio ? ["content-length"] : [])]) {
      const value = upstream.headers.get(name);
      if (value) forwarded[name] = value;
    }
    response.writeHead(upstream.status, forwarded);
    if (upstream.body) await pipeline(Readable.fromWeb(upstream.body), response);
    else response.end();
  } catch {
    if (response.destroyed) return;
    if (response.headersSent) response.destroy();
    else answer(response, 502, "data_platform_unavailable");
  } finally {
    clearTimeout(timeout);
  }
}

const loopbackHost = /^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?$/i;
const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
// /v2：当前版本详情、指定版本详情、媒体文件。只代理这三种路径，不代理任意外链。
const v2Detail = new RegExp(`^/v2/contents/${UUID}(?:/versions/[1-9]\\d{0,8})?$`, "i");
const v2Media = new RegExp(`^/v2/contents/${UUID}/versions/[1-9]\\d{0,8}/media/${UUID}$`, "i");
const flashPath = new RegExp(`^/v1/flash-news(?:/(?:changes|stream|stats|${UUID}(?:/versions)?))?$`, "i");
const contentsPath = /^\/v1\/contents(?:\/[0-9a-f-]{36}(?:\/images\/[0-9a-f-]{36})?)?$/i;
const v2Query = (path, search) => search === "" || (v2Media.test(path) && search === "?variant=thumbnail");
const listeningPath = /^\/v1\/contents\/[0-9a-f-]{36}\/versions\/[1-9]\d*(?:\/processing|\/listen\/prepare|\/speech(?:\/[0-9a-f-]{36}|\/jobs\/[0-9a-f-]{36}(?:\/stream)?)?)?$/i;
const audioPromptPath = /^\/v1\/speech\/prompts\/media-summary\/(?:Vivian|Serena|Uncle_Fu|Dylan)$/;

export function createMobileServer({ upstream = "http://127.0.0.1:18761", previewToken,
  localFeedUrl, localListenUrl, localFeedKey, live = null, watchFrontend = false, manual = process.env.READER_FUSION === "manual", fusion = process.env.READER_FUSION === "simulation",
  ttsUrl = "http://127.0.0.1:8008" } = {}) {
  const upstreamOrigin = new URL(upstream).origin;
  const localFeed = localFeedUrl ? new URL(localFeedUrl) : null;
  const localListen = localListenUrl ? new URL(localListenUrl) : null;
  if ([localFeed, localListen].some((url) => url && (!loopbackHost.test(url.host) || !localFeedKey))) {
    throw new Error("本机信息广场联调需要本机上游地址和开发密钥。");
  }
  if (live && (!localFeed || !localListen || !localFeedKey || previewToken)) throw new Error("实时摘要需要专用本机入口");
  const realtime = createLiveBridge(live, "local");
  const reload = watchFrontend ? watchMobileSources(appRoot, previewRoot) : null;
  const bridges = createBridges({
    allowGlobalInterrupt: !localFeed && !localListen && !previewToken,
    readProcessing: (path, signal, request) => {
      const key = localListen ? localFeedKey : loopbackHost.test(request.headers.host ?? "") && previewToken;
      const authorization = key ? `Bearer ${key}` : request.headers.authorization;
      return fetch(new URL(path, localListen?.origin ?? upstreamOrigin), {
        signal, redirect: "error", cache: "no-store", headers: { Accept: "application/json",
          ...(authorization && { Authorization: authorization }) },
      });
    },
    ttsOrigin: new URL(ttsUrl).origin,
  });
  const server = createServer(async (request, response) => {
    const url = new URL(request.url, "http://mobile.local");
    const path = url.pathname;
    const peer = request.socket.remoteAddress;
    const localPeer = ["127.0.0.1", "::1", "::ffff:127.0.0.1"].includes(peer);
    const localRequest = localPeer && loopbackHost.test(request.headers.host ?? "");
    // 共享身份只用于单机预览。远程成员使用独立登录站点。
    const shared = localFeed || localListen || previewToken || path.startsWith("/bridge/");
    const forwarded = ["forwarded","x-forwarded-for","x-forwarded-host","x-forwarded-proto"]
      .some(key => key in request.headers);
    if (shared && (!localRequest || forwarded || request.headers["sec-fetch-site"] === "cross-site" ||
        (request.headers.origin && request.headers.origin !== "http://" + request.headers.host))) {
      return answer(response,403,"local_preview_only");
    }
    const analysis = !shared && localRequest && !forwarded && fusionAllowed(fusion || manual,upstreamOrigin);
    if (path.includes("/analysis")) {
      const code = analysis ? analysisRoute(url, request.method,manual) : 404;
      if (code !== 200) return answer(response, code, "analysis_unavailable");
      if (request.headers["sec-fetch-site"] === "cross-site" || (request.method !== "GET" && request.headers.origin !== "http://" + request.headers.host)) return answer(response,403,"origin_denied");
      if (!/^Bearer .+/.test(request.headers.authorization || "")) return answer(response,401,"platform_auth_required");
      return proxyContents(request,response,new URL(path+url.search,upstreamOrigin),request.headers.authorization);
    }
    if (path === "/bridge/summary/live" && realtime) {
      return realtime(request,response,"http://"+request.headers.host);
    }
    if (bridges(request, response, path, localRequest)) return;
    if (path === "/__mobile_reload" && reload && localRequest && request.method === "GET") {
      reload.connect(response);
      return;
    }
    const v2Read = v2Detail.test(path) || v2Media.test(path);
    // 媒体只允许无查询或唯一的缩略图参数，详情不带查询。
    if (v2Read && !v2Query(path, url.search)) return answer(response, 400, "invalid_query");
    const flashRead = flashPath.test(path);
    const contentRead = contentsPath.test(path) || v2Read || flashRead;
    const listening = listeningPath.test(path) || audioPromptPath.test(path) || path === "/v1/speech/models/qwen3-tts";
    if (contentRead || listening) {
      const prepares = path.endsWith("/listen/prepare");
      const canPost = listening && (path.endsWith("/speech") || prepares && localListen);
      const canGet = !(listening && path.endsWith("/speech") || prepares);
      if (!((request.method === "GET" && canGet) || (request.method === "POST" && canPost))) {
        return answer(response, 405, "method_not_allowed");
      }
      const listenList = path === "/v1/contents" && url.searchParams.get("listen") === "true";
      // 快讯只读主 API，预览信息流的共享密钥没有快讯权限。
      const localUpstream = flashRead ? null : (listening || listenList) ? localListen : localFeed;
      const localKey = localUpstream ? localFeedKey : localRequest && previewToken;
      const authorization = localKey ? `Bearer ${localKey}` : request.headers.authorization;
      await proxyContents(request, response, new URL(path + url.search, localUpstream?.origin ?? upstreamOrigin), authorization);
      return;
    }

    if (!["GET", "HEAD"].includes(request.method)) return answer(response, 405, "method_not_allowed");
    const demoAudio = /^\/demo-audio\/((?:huihui|kangkang)-post-(?:cycle|ships|notes)\.mp3)$/.exec(path);
    const file = files.get(path) ?? (/^\/mobile\/[a-z-]+\.(mjs|css)$/.test(path)
      ? new URL(path.slice("/mobile/".length), appRoot)
      : demoAudio ? new URL(`audio/${demoAudio[1]}`, previewRoot) : null);
    if (!file) return answer(response, 404, "not_found");
    try {
      let content = await readFile(file);
      if (path === "/" && analysis && manual && /^Bearer .+/.test(request.headers.authorization || "")) content = Buffer.from(markAnalysis(content.toString(),true));
      if (path === "/" && realtime && localRequest) content = Buffer.from(markLive(content.toString()));
      if (path === "/" && reload && localRequest) {
        content = Buffer.from(content.toString().replace("<html ", "<html data-mobile-live-reload "));
      }
      response.writeHead(200, {
        "Content-Type": types[extname(file.pathname)],
        "Content-Length": content.length,
        "Cache-Control": "no-cache",
        "X-Content-Type-Options": "nosniff",
      });
      response.end(request.method === "HEAD" ? undefined : content);
    } catch (error) {
      if (error.code === "ENOENT") return answer(response, 404, "not_found");
      answer(response, 500, "file_unavailable");
    }
  });
  if (reload) server.once("close", () => reload.close());
  return server;
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  if (process.channel) process.once("disconnect", () => process.exit(0));
  const host = process.env.MOBILE_HOST || "127.0.0.1";
  const port = Number(process.env.MOBILE_PORT || (process.env.READER_SUMMARY === "live" ? 4186 : 4173));
  const previewToken = process.env.MOBILE_PREVIEW_TOKEN?.trim();
  const localFeedUrl = process.env.MOBILE_LOCAL_FEED_URL;
  const localListenUrl = process.env.MOBILE_LOCAL_LISTEN_URL;
  if ((previewToken || localFeedUrl || localListenUrl) && !["127.0.0.1", "::1"].includes(host)) {
    throw new Error("本机联调只能在本机监听。");
  }
  const watchFrontend = ["127.0.0.1", "::1", "localhost"].includes(host) && process.env.MOBILE_LIVE_RELOAD !== "0";
  createMobileServer({ upstream: process.env.DATA_PLATFORM_URL, previewToken, localFeedUrl, localListenUrl,
    localFeedKey: process.env.DP_MOBILE_FEED_KEY?.trim(), live:liveConfig(), watchFrontend,
    ttsUrl: process.env.MOBILE_TTS_URL }).listen(port, host, () => {
    console.log(`信息广场 http://${host}:${port}${watchFrontend ? " · 热更新已启用" : ""} · AI 摘要${process.env.READER_SUMMARY === "live" ? "实时生成" : "只读指定版本"}`);
  });
}
