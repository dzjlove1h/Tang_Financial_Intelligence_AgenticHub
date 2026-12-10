import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer } from "node:http";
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
  assert.match(html, /<h1[^>]*>信息广场<\/h1>/);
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

test("02 sends authenticated speech requests to the main API while keeping the local feed read-only", async (t) => {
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
    ["GET", `${path}/${id}`, "Bearer member", ""],
  ]);
});
