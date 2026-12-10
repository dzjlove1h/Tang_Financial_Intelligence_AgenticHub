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
