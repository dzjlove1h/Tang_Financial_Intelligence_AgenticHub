import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer, request } from "node:http";
import test from "node:test";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";

test("local preview gives the browser access to listening without sending a member token", async (t) => {
  const requests = [];
  async function start(server) {
    server.listen(0, "127.0.0.1");
    t.after(() => server.close());
    await once(server, "listening");
    return `http://127.0.0.1:${server.address().port}`;
  }
  const localListenUrl = await start(createServer((request, response) => {
    requests.push([request.method, request.url, request.headers.authorization]);
    response.writeHead(request.method === "POST" ? 202 : 200);
    response.end("{}");
  }));
  const base = await start(createMobileServer({ localListenUrl, localFeedKey: "test-local-key" }));
  const content = "/v1/contents/13b0c0b0-0900-4100-8100-111111111111/versions/1";
  const write = { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" };
  assert.equal((await fetch(`${base}/v1/contents?listen=true`)).status, 200);
  assert.equal((await fetch(`${base}/v1/speech/models/qwen3-tts`)).status, 200);
  assert.equal((await fetch(`${base}${content}/listen/prepare`, write)).status, 202);
  assert.equal((await fetch(`${base}${content}/speech`, write)).status, 202);
  const foreignHost = await new Promise((resolve, reject) => {
    const client = request(`${base}${content}/speech`, {
      method: "POST", headers: { ...write.headers, Host: "preview.example" },
    }, (response) => {
      response.resume();
      resolve(response.statusCode);
    });
    client.on("error", reject);
    client.end(write.body);
  });
  assert.equal(foreignHost, 403);
  assert.deepEqual(requests, [
    ["GET", "/v1/contents?listen=true", "Bearer test-local-key"],
    ["GET", "/v1/speech/models/qwen3-tts", "Bearer test-local-key"],
    ["POST", `${content}/listen/prepare`, "Bearer test-local-key"],
    ["POST", `${content}/speech`, "Bearer test-local-key"],
  ]);
});
