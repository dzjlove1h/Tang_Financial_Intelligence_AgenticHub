import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer, request } from "node:http";
import { createHash } from "node:crypto";
import test from "node:test";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";

const id = "13b0c0b0-0900-4100-8100-111111111111";

async function start(t, handler) {
  const server = handler.listen(0, "127.0.0.1");
  t.after(() => { server.closeAllConnections?.(); server.close(); });
  await once(server, "listening");
  return `http://127.0.0.1:${server.address().port}`;
}

async function readBody(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  return Buffer.concat(chunks).toString();
}

const events = (text) => text.trim().split("\n").map((line) => JSON.parse(line));
const post = (url, body, headers = { "Content-Type": "application/json" }) =>
  fetch(url, { method: "POST", headers, body: typeof body === "string" ? body : JSON.stringify(body) });

test("summary bridge reads only the selected published version even during a failed refresh", async (t) => {
  const visits = [];
  const text = "图".repeat(271);
  const localListenUrl = await start(t, createServer((req, res) => {
    visits.push([req.method, req.url, req.headers.authorization]);
    res.end(JSON.stringify({ input_content_version: 3, processing_status: "succeeded", generation_status: "failed",
      summary: text, coverage: "partial", error_message: "sensitive", can_generate: true }));
  }));
  const base = await start(t, createMobileServer({ localListenUrl, localFeedKey: "local" }));
  for (let n = 0; n < 2; n++) {
    const response = await post(base + "/bridge/summary/stream", { content_id: id, version: 3 });
    const batch = events(await response.text());
    assert.deepEqual(batch.map(e => e.type), ["stage", "material", "delta", "done"]);
    assert.equal(batch[1].legacy, true);
    assert.equal(batch[1].coverage, "partial");
    assert.equal(batch[2].text, text);
    assert.equal(batch[3].summary_sha256, createHash("sha256").update(text).digest("hex"));
    assert.ok(!JSON.stringify(batch).includes("sensitive"));
  }
  assert.deepEqual(visits, Array(2).fill(["GET", `/v1/contents/${id}/versions/3/processing`, "Bearer local"]));
});

test("summary bridge rejects missing versions, inaccessible content and mismatched results without model fallback", async (t) => {
  let answer;
  let status = 200;
  let calls = 0;
  const upstream = await start(t, createServer((req, res) => {
    calls++;
    assert.equal(req.method, "GET");
    assert.equal(req.url, `/v1/contents/${id}/versions/1/processing`);
    res.writeHead(status);
    res.end(JSON.stringify(answer));
  }));
  const base = await start(t, createMobileServer({ upstream }));
  for (const version of [undefined, 0, "1", 1.1, 2147483648]) {
    assert.equal((await post(base + "/bridge/summary/stream", { content_id: id, version })).status, 422);
  }
  assert.equal(calls, 0);
  const read = async () => events(await (await post(base + "/bridge/summary/stream", { content_id: id, version: 1 })).text()).at(-1).code;
  answer = { input_content_version: 1, can_generate: false };
  assert.equal(await read(), "summary_blocked");
  answer.can_generate = true;
  assert.equal(await read(), "summary_missing");
  answer.generation_status = "running";
  assert.equal(await read(), "summary_pending");
  answer = { input_content_version: 2, summary: "wrong version", processing_status: "succeeded" };
  assert.equal(await read(), "version_mismatch");
  status = 404;
  assert.equal(await read(), "content_unavailable");
  assert.equal(calls, 5);
});

test("preview bridges validate local JSON and reject tunneled connections", async (t) => {
  const base = await start(t, createMobileServer({ deepseekUrl: "http://127.0.0.1:9", ttsUrl: "http://127.0.0.1:9" }));
  assert.equal((await fetch(`${base}/bridge/summary/stream`)).status, 405);
  assert.equal((await fetch(`${base}/bridge/unknown`, { method: "POST" })).status, 404);
  assert.equal((await post(`${base}/bridge/summary/stream`, "{}", { "Content-Type": "text/plain" })).status, 415);
  assert.equal((await post(`${base}/bridge/summary/stream`, "{bad")).status, 400);
  assert.equal((await post(`${base}/bridge/summary/stream`, { content_id: "../etc" })).status, 422);
  assert.equal((await post(`${base}/bridge/summary/stream`, { content_id: id, pad: "x".repeat(3000) })).status, 413);
  assert.equal((await post(`${base}/bridge/tts/stream`, { text: "你好", voice: "Nobody" })).status, 422);
  assert.equal((await post(`${base}/bridge/tts/stream`, { text: "长".repeat(6001), voice: "Serena" })).status, 422);
  // 非回环 Host 不得使用本机预览身份。
  const tunneled = await new Promise((resolve, reject) => {
    const req = request(`${base}/bridge/summary/stream`, { method: "POST",
      headers: { Host: "mobile-tunnel.invalid", "Content-Type": "application/json" } }, (res) => { res.resume(); resolve(res.statusCode); });
    req.on("error", reject);
    req.end(JSON.stringify({ content_id: "bad" }));
  });
  assert.equal(tunneled, 403, "tunneled requests are denied");
});

test("speech bridge relays the local Qwen3-TTS stream and forwards the interrupt flag", async (t) => {
  const seen = [];
  const lines = ['{"type":"start","sample_rate":24000}', '{"type":"audio","data":"AAAA"}', '{"type":"completed"}'];
  const tts = await start(t, createServer(async (req, res) => {
    if (req.method === "POST" && req.url === "/tts/stream") {
      seen.push(JSON.parse(await readBody(req)));
      res.writeHead(202, { "Content-Type": "application/json" });
      return res.end(JSON.stringify({ task_id: "t1", stream_url: "/tts/tasks/t1/stream" }));
    }
    seen.push(req.url);
    res.writeHead(200, { "Content-Type": "application/x-ndjson" });
    res.end(`${lines.join("\n")}\n`);
  }));
  const shared = await start(t, createMobileServer({ ttsUrl: tts, localListenUrl: tts, localFeedKey: "local" }));
  const denied = await post(`${shared}/bridge/tts/stream`, { text: "共享会话", voice: "Uncle_Fu", interrupt: true });
  assert.equal(denied.status, 403);
  assert.deepEqual(seen, []);
  const base = await start(t, createMobileServer({ ttsUrl: tts }));
  const response = await post(`${base}/bridge/tts/stream`, { text: " 以下是摘要。 ", voice: "Uncle_Fu", interrupt: true });
  assert.equal(response.status, 200);
  assert.equal(await response.text(), `${lines.join("\n")}\n`);
  assert.deepEqual(seen, [
    { text: "以下是摘要。", language: "Chinese", speaker: "Uncle_Fu", interrupt_current: true },
    "/tts/tasks/t1/stream",
  ]);
  const offline = await start(t, createMobileServer({ ttsUrl: "http://127.0.0.1:9" }));
  const failed = await post(`${offline}/bridge/tts/stream`, { text: "你好", voice: "Serena" });
  assert.equal(failed.status, 502);
  assert.deepEqual(await failed.json(), { code: "tts_unavailable" });
});
