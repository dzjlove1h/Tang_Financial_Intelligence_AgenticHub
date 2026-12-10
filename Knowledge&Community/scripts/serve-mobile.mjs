import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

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
  ".svg": "image/svg+xml",
};

function answer(response, status, code) {
  response.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  });
  response.end(JSON.stringify({ code }));
}

async function proxyContents(response, upstreamUrl, authorization) {
  const signal = new AbortController();
  response.once("close", () => signal.abort());
  const headers = { Accept: upstreamUrl.pathname.includes("/images/") ? "image/*" : "application/json" };
  if (authorization) headers.Authorization = authorization;

  try {
    const upstream = await fetch(upstreamUrl, {
      headers,
      redirect: "error",
      signal: AbortSignal.any([signal.signal, AbortSignal.timeout(15000)]),
    });
    const forwarded = { "Cache-Control": "no-store" };
    for (const name of ["content-type", "x-request-id", "retry-after", "x-content-type-options"]) {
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
  }
}

const loopbackHost = /^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?$/i;
const contentsPath = /^\/v1\/contents(?:\/[0-9a-f-]{36}(?:\/images\/[0-9a-f-]{36})?)?$/i;

export function createMobileServer({ upstream = "http://127.0.0.1:18761", previewToken,
  localFeedUrl, localFeedKey } = {}) {
  const upstreamOrigin = new URL(upstream).origin;
  const localFeed = localFeedUrl ? new URL(localFeedUrl) : null;
  if (localFeed && (!loopbackHost.test(localFeed.host) || !localFeedKey)) {
    throw new Error("本机信息广场联调需要本机上游地址和开发密钥。");
  }
  return createServer(async (request, response) => {
    const url = new URL(request.url, "http://mobile.local");
    const path = url.pathname;
    if (contentsPath.test(path)) {
      if (request.method !== "GET") return answer(response, 405, "method_not_allowed");
      const peer = request.socket.remoteAddress;
      const localRequest = loopbackHost.test(request.headers.host ?? "") &&
        ["127.0.0.1", "::1", "::ffff:127.0.0.1"].includes(peer);
      if (localFeed && !localRequest) return answer(response, 404, "not_found");
      const localKey = localFeed ? localFeedKey : previewToken;
      const authorization = localRequest && localKey ? `Bearer ${localKey}` : request.headers.authorization;
      await proxyContents(response, new URL(path + url.search, localFeed?.origin ?? upstreamOrigin), authorization);
      return;
    }

    if (!["GET", "HEAD"].includes(request.method)) return answer(response, 405, "method_not_allowed");
    const file = files.get(path) ?? (/^\/mobile\/[a-z-]+\.(mjs|css)$/.test(path)
      ? new URL(path.slice("/mobile/".length), appRoot)
      : null);
    if (!file) return answer(response, 404, "not_found");
    try {
      const content = await readFile(file);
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
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  const host = process.env.MOBILE_HOST || "127.0.0.1";
  const port = Number(process.env.MOBILE_PORT || 4173);
  const previewToken = process.env.MOBILE_PREVIEW_TOKEN?.trim();
  const localFeedUrl = process.env.MOBILE_LOCAL_FEED_URL;
  if ((previewToken || localFeedUrl) && !["127.0.0.1", "::1"].includes(host)) {
    throw new Error("本机联调只能在本机监听。");
  }
  createMobileServer({ upstream: process.env.DATA_PLATFORM_URL, previewToken, localFeedUrl,
    localFeedKey: process.env.DP_MOBILE_FEED_KEY?.trim() }).listen(port, host, () => {
    console.log(`信息广场 http://${host}:${port}`);
  });
}
