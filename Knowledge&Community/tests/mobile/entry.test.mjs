import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer, request } from "node:http";
import test from "node:test";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";

test("01 serves the mobile entry and forwards only authorized content reads", async (t) => {
  const proxied = [];
  const upstream = createServer((request, response) => {
    proxied.push({ url: request.url, authorization: request.headers.authorization });
    response.writeHead(request.headers.authorization ? 200 : 401, {
      "Content-Type": "application/json", "X-Request-ID": "req-entry",
    });
    response.end('{"items":[],"next_cursor":null}');
  }).listen(0, "127.0.0.1");
  t.after(() => upstream.close());
  await once(upstream, "listening");
  const server = createMobileServer({ upstream: `http://127.0.0.1:${upstream.address().port}` }).listen(0, "127.0.0.1");
  t.after(() => server.close());
  await once(server, "listening");
  const base = `http://127.0.0.1:${server.address().port}`;
  const entry = await fetch(base);
  const html = await entry.text();
  // 新版只保留「领宽科技」字样，不再显示页面大标题。
  assert.match(html, /<span class="wordmark">.*领宽科技<\/span>/);
  assert.doesNotMatch(html, /<h1[^>]*>信息广场<\/h1>/);
  assert.match(html, /<script type="module" src="\/mobile\/app\.mjs"><\/script>/);
  for (const module of ["app.mjs", "feed.mjs", "article.mjs", "reader-model.mjs", "viewer.mjs", "gallery.mjs", "player.mjs", "summary.mjs", "audio-engine.mjs"]) {
    assert.equal((await fetch(`${base}/mobile/${module}`)).status, 200, module);
  }
  assert.doesNotMatch(html, /成员令牌|切换成员/);
  assert.equal((await fetch(`${base}/mobile-theme.css`)).status, 200);

  const list = `${base}/v1/contents?limit=20`;
  const anonymous = await fetch(list);
  assert.equal(anonymous.status, 401);
  assert.equal(anonymous.headers.get("x-request-id"), "req-entry");
  const member = await fetch(list, { headers: { Authorization: "Bearer test-member" } });
  assert.equal(member.status, 200);
  assert.equal(member.headers.get("cache-control"), "no-store");
  assert.deepEqual(await member.json(), { items: [], next_cursor: null });
  assert.equal((await fetch(`${base}/v1/sources`)).status, 404);
  assert.equal((await fetch(list, { method: "POST" })).status, 405);
  const preview = createMobileServer({ upstream: `http://127.0.0.1:${upstream.address().port}`,
    previewToken: "preview-member" }).listen(0, "127.0.0.1");
  t.after(() => preview.close());
  await once(preview, "listening");
  const configured = await fetch(`http://127.0.0.1:${preview.address().port}/v1/contents?limit=20`);
  assert.equal(configured.status, 200);
  assert.doesNotMatch(await configured.text(), /preview-member/);
  assert.deepEqual(proxied, [
    { url: "/v1/contents?limit=20", authorization: undefined },
    { url: "/v1/contents?limit=20", authorization: "Bearer test-member" },
    { url: "/v1/contents?limit=20", authorization: "Bearer preview-member" },
  ]);
});

test("02 sends authenticated speech and summary requests to the main API while keeping the local feed read-only", async (t) => {
  const id = "13b0c0b0-0900-4100-8100-111111111111";
  const path = `/v1/contents/${id}/versions/1/speech`;
  const visits = [];
  async function start(handler) {
    const service = handler.listen(0, "127.0.0.1");
    t.after(() => service.close());
    await once(service, "listening");
    return `http://127.0.0.1:${service.address().port}`;
  }
  const upstream = await start(createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    visits.push([request.method, request.url, request.headers.authorization, Buffer.concat(chunks).toString()]);
    const asset = request.url === `${path}/${id}`;
    response.writeHead(asset ? 200 : request.method === "POST" ? 202 : 200,
      { "Content-Type": asset ? "audio/flac" : "application/json", "X-Request-ID": "listen" });
    response.end(asset ? "fLaC" : '{}');
  }));
  const localFeedUrl = await start(createServer((request, response) => {
    visits.push([request.method, request.url, request.headers.authorization]);
    response.end('{}');
  }));
  const base = await start(createMobileServer({ upstream, localFeedUrl, localFeedKey: "read", previewToken: "member" }));
  await fetch(`${base}/v1/contents?limit=20`);
  await fetch(`${base}/v1/contents?listen=true`);
  const data = '{"text_source":"article","voice":"Serena"}';
  const submit = await fetch(base + path, { method: "POST", body: data, headers: { "Content-Type": "application/json" } });
  assert.equal(submit.status, 202);
  assert.equal(submit.headers.get("x-request-id"), "listen");
  const processing = path.replace(/\/speech$/, "/processing");
  const generation = JSON.stringify({ operation_id: id });
  assert.equal((await fetch(base + processing)).status, 200);
  assert.equal((await fetch(`${base}${processing}?refresh=true`, {
    method: "POST", body: generation, headers: { "Content-Type": "application/json" },
  })).status, 405);
  const media = await fetch(`${base}${path}/${id}`);
  assert.equal(media.headers.get("content-type"), "audio/flac");
  assert.equal(await media.text(), "fLaC");
  assert.equal((await fetch(`${base}${path}/${id}`, { method: "POST" })).status, 405);
  assert.equal((await fetch(base + path, { method: "POST", body: "opaque" })).status, 415);
  assert.equal((await fetch(base + path, { method: "POST", body: "x".repeat(4097),
    headers: { "Content-Type": "application/json" } })).status, 413);
  assert.deepEqual(visits, [
    ["GET", "/v1/contents?limit=20", "Bearer read"],
    ["GET", "/v1/contents?listen=true", "Bearer member", ""],
    ["POST", path, "Bearer member", data],
    ["GET", processing, "Bearer member", ""],
    ["GET", `${path}/${id}`, "Bearer member", ""],
  ]);
});

test("03 limits shared preview content and listening to local requests", async (t) => {
  const visits = [];
  async function start(handler) {
    const server = handler.listen(0, "127.0.0.1");
    t.after(() => server.close());
    await once(server, "listening");
    return `http://127.0.0.1:${server.address().port}`;
  }
  function upstream(name) {
    return createServer((req, res) => {
      visits.push([name, req.method, req.url, req.headers.authorization]);
      req.resume();
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end("{}");
    });
  }
  const [localFeedUrl, localListenUrl] = await Promise.all([
    start(upstream("feed")), start(upstream("listen")),
  ]);
  const base = await start(createMobileServer({ localFeedUrl, localListenUrl, localFeedKey: "internal-key" }));
  const id = "13b0c0b0-0900-4100-8100-111111111111";
  const version = `/v1/contents/${id}/versions/1`;
  const routes = [
    ["feed", "GET", "/v1/contents?limit=20"],
    ["feed", "GET", `/v1/contents/${id}`],
    ["feed", "GET", `/v1/contents/${id}/images/${id}`],
    ["listen", "GET", "/v1/contents?listen=true"],
    ["listen", "GET", "/v1/speech/models/qwen3-tts"],
    ["listen", "GET", `${version}/processing`],
    ["listen", "POST", `${version}/listen/prepare`],
    ["listen", "POST", `${version}/speech`],
    ["listen", "GET", `${version}/speech/${id}`],
  ];
  for (const [, method, path] of routes) {
    const status = await new Promise((resolve, reject) => {
      const headers = { Host: "mobile-tunnel.invalid" };
      const body = method === "POST" ? "{}" : undefined;
      if (body) headers["Content-Type"] = "application/json";
      const req = request(base + path, { method, headers }, (res) => {
        res.resume();
        res.on("end", () => resolve(res.statusCode));
      });
      req.on("error", reject);
      req.end(body);
    });
    assert.equal(status, 403, `tunnel ${method} ${path}`);
    const local = await fetch(base+path,{method,
      ...(method === "POST" ? {body:"{}", headers:{"Content-Type":"application/json"}} : {})});
    assert.equal(local.status,200);
    await local.text();
  }
  assert.deepEqual(visits, routes.map((route) => [...route, "Bearer internal-key"]));
});

test("04 forwards v2 article blocks and media with Range through the same upstream", async (t) => {
  const visits = [];
  const upstream = createServer((request, response) => {
    visits.push([request.method, request.url, request.headers.authorization, request.headers.range]);
    const media = request.url.includes("/media/");
    response.writeHead(media ? 206 : 200, media
      ? { "Content-Type": "video/mp4", "Content-Range": "bytes 0-3/10", "Content-Length": "4", "Accept-Ranges": "bytes" }
      : { "Content-Type": "application/json" });
    response.end(media ? "mp4!" : '{"content_blocks":[]}');
  }).listen(0, "127.0.0.1");
  t.after(() => upstream.close());
  await once(upstream, "listening");
  const server = createMobileServer({ upstream: `http://127.0.0.1:${upstream.address().port}`, previewToken: "member" })
    .listen(0, "127.0.0.1");
  t.after(() => server.close());
  await once(server, "listening");
  const base = `http://127.0.0.1:${server.address().port}`;
  const id = "13b0c0b0-0900-4100-8100-111111111111";
  const detail = await fetch(`${base}/v2/contents/${id}`);
  assert.equal(detail.status, 200);
  assert.deepEqual(await detail.json(), { content_blocks: [] });
  const media = await fetch(`${base}/v2/contents/${id}/versions/2/media/${id}`, { headers: { Range: "bytes=0-3" } });
  assert.equal(media.status, 206);
  assert.equal(media.headers.get("content-range"), "bytes 0-3/10");
  assert.equal(await media.text(), "mp4!");
  assert.equal((await fetch(`${base}/v2/contents/${id}/versions/2/media/not-a-uuid`)).status, 404);
  assert.equal((await fetch(`${base}/v2/contents/${id}`, { method: "POST" })).status, 405);
  assert.deepEqual(visits, [
    ["GET", `/v2/contents/${id}`, "Bearer member", undefined],
    ["GET", `/v2/contents/${id}/versions/2/media/${id}`, "Bearer member", "bytes=0-3"],
  ]);
});

test("05 the v2 proxy matches only article, version and media paths and keeps the thumbnail variant without Range", async (t) => {
  const visits = [];
  const upstream = createServer((request, response) => {
    visits.push([request.url, request.headers.authorization, request.headers.range]);
    const thumbnail = request.url.endsWith("?variant=thumbnail");
    response.writeHead(200, { "Content-Type": thumbnail ? "image/webp" : request.url.includes("/media/") ? "image/png" : "application/json",
      "Content-Length": thumbnail ? "4" : request.url.includes("/media/") ? "3" : "2", "X-Upstream-Secret": "no" });
    response.end(thumbnail ? "webp" : request.url.includes("/media/") ? "png" : "{}");
  }).listen(0, "127.0.0.1");
  t.after(() => upstream.close());
  await once(upstream, "listening");
  const server = createMobileServer({ upstream: `http://127.0.0.1:${upstream.address().port}`, previewToken: "member" }).listen(0, "127.0.0.1");
  t.after(() => server.close());
  await once(server, "listening");
  const base = `http://127.0.0.1:${server.address().port}`;
  const id = "13b0c0b0-0900-4100-8100-111111111111";
  const media = "23b0c0b0-0900-4100-8100-222222222222";

  const versioned = await fetch(`${base}/v2/contents/${id}/versions/3`);
  assert.equal(versioned.status, 200, "a fixed historical version is readable");
  const thumbnail = await fetch(`${base}/v2/contents/${id}/versions/3/media/${media}?variant=thumbnail`, { headers: { Range: "bytes=0-1" } });
  assert.equal(thumbnail.status, 200);
  assert.equal(thumbnail.headers.get("content-type"), "image/webp");
  assert.equal(thumbnail.headers.get("content-length"), "4");
  assert.equal(thumbnail.headers.get("x-upstream-secret"), null, "only the listed response headers are forwarded");
  assert.equal(await thumbnail.text(), "webp");

  for (const path of [
    `/v2/contents/${id}/versions/3/media/${media}?variant=thumbnail&variant=thumbnail`,
    `/v2/contents/${id}/versions/3/media/${media}?variant=original`,
    `/v2/contents/${id}/versions/3/media/${media}?url=https://evil.example/a.png`,
    `/v2/contents/${id}?variant=thumbnail`,
  ]) assert.equal((await fetch(base + path)).status, 400, path);
  for (const path of [
    `/v2/contents/${id}/versions/0/media/${media}`,
    `/v2/contents/${id}/versions/3/media/${media}/extra`,
    `/v2/contents/${id.replace(/-/g, "")}`,
    `/v2/contents/${id}/media/${media}`,
    "/v2/contents/----------------------------------------",
  ]) assert.equal((await fetch(base + path)).status, 404, path);

  assert.deepEqual(visits, [
    [`/v2/contents/${id}/versions/3`, "Bearer member", undefined],
    [`/v2/contents/${id}/versions/3/media/${media}?variant=thumbnail`, "Bearer member", undefined],
  ], "the thumbnail keeps its variant but never sends Range");
});
