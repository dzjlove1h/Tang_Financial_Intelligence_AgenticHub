import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer, request } from "node:http";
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

test("summary bridge reads the article server-side and types out the platform DeepSeek reply", async (t) => {
  const seen = [];
  const feed = await start(t, createServer((req, res) => {
    seen.push(["feed", req.url, req.headers.authorization]);
    if (req.url.startsWith("/v2/")) { res.writeHead(404, { "Content-Type": "application/json" }); return res.end("{}"); }
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ id, platform: "wechat", author_name: "聪明投资者", title: "陶冬最新分享",
      published_at: "2026-12-09T07:00:00Z", paragraphs: [{ text: "第一段 2.3 倍" }, { text: "第二段" }],
      images: [{ id }], source_url: "https://mp.weixin.qq.com/s/x" }));
  }));
  const reply = "## 一句话\n陶冬认为美股或将调整。\n## 关键信息\n- 市值为 GDP 的 2.3 倍\n";
  const platform = await start(t, createServer(async (req, res) => {
    const body = JSON.parse(await readBody(req));
    seen.push(["deepseek", req.method, req.url, req.headers.authorization, Object.keys(body).sort().join(","),
      body.model, body.thinking, body.messages.map((message) => message.role).join(",")]);
    assert.match(body.messages[1].content, /<article>[\s\S]*【正文】\n第一段 2\.3 倍\n第二段[\s\S]*<\/article>/);
    assert.match(body.messages[1].content, /材料覆盖：部分材料未读取（配图识别暂不可用）/);
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ choices: [{ message: { role: "assistant", content: reply } }],
      usage: { prompt_tokens: 900, completion_tokens: 40, total_tokens: 940 } }));
  }));
  const base = await start(t, createMobileServer({ localFeedUrl: feed, localFeedKey: "read", deepseekUrl: platform,
    summaryTyping: { step: 5, delay: 0 } }));

  const response = await post(`${base}/bridge/summary/stream`, { content_id: id });
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type"), /application\/x-ndjson/);
  const stream = events(await response.text());
  assert.deepEqual(stream.slice(0, 3), [
    { type: "stage", stage: "reading" },
    { type: "material", coverage: "部分材料未读取（配图识别暂不可用）", paragraphs: 2, images: 1, videos: 0, via: "v1" },
    { type: "stage", stage: "writing" },
  ]);
  const deltas = stream.filter((event) => event.type === "delta");
  assert.ok(deltas.length > 5, "reply is delivered in several pieces");
  assert.equal(deltas.map((event) => event.text).join(""), reply);
  const done = stream.at(-1);
  assert.equal(done.type, "done");
  assert.equal(done.template, "finance-zh-stream-v1");
  assert.deepEqual(done.usage, { prompt_tokens: 900, completion_tokens: 40 });
  assert.deepEqual(seen, [
    ["feed", `/v2/contents/${id}`, "Bearer read"],
    ["feed", `/v1/contents/${id}`, "Bearer read"],
    ["deepseek", "POST", "/v1/deepseek/chat/completions", undefined, "max_tokens,messages,model,thinking",
      "deepseek-flash", false, "system,user"],
  ]);
});

test("summary bridge maps platform failures to stable error codes", async (t) => {
  const feed = await start(t, createServer((req, res) => {
    if (req.url.includes("missing")) { res.writeHead(404); return res.end("{}"); }
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ id, title: "标题", content_blocks: [{ type: "paragraph", text: "正文" }] }));
  }));
  let status = 401;
  let detail = "";
  const platform = await start(t, createServer(async (req, res) => {
    await readBody(req);
    res.writeHead(status, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ detail }));
  }));
  const base = await start(t, createMobileServer({ localFeedUrl: feed, localFeedKey: "read", deepseekUrl: platform }));
  async function lastEvent() {
    return events(await (await post(`${base}/bridge/summary/stream`, { content_id: id })).text()).at(-1);
  }
  for (const [code, message, expected] of [
    [401, "", "platform_auth_required"], [402, "", "insufficient_balance"], [429, "", "rate_limited"],
    [503, "DeepSeek is not configured", "deepseek_not_configured"], [503, "DeepSeek is temporarily unavailable", "model_failed"],
    [504, "", "model_timeout"],
  ]) {
    status = code;
    detail = message;
    assert.deepEqual(await lastEvent(), { type: "error", code: expected }, `${code} ${message}`);
  }
  status = 200;
  assert.deepEqual(await lastEvent(), { type: "error", code: "model_failed" }, "empty completion");

  const offline = await start(t, createMobileServer({ localFeedUrl: feed, localFeedKey: "read", deepseekUrl: "http://127.0.0.1:9" }));
  const unreachable = events(await (await post(`${offline}/bridge/summary/stream`, { content_id: id })).text());
  assert.deepEqual(unreachable.at(-1), { type: "error", code: "platform_unavailable" });
});

test("bridges answer JSON POSTs with valid input from local and tunneled connections", async (t) => {
  const base = await start(t, createMobileServer({ deepseekUrl: "http://127.0.0.1:9", ttsUrl: "http://127.0.0.1:9" }));
  assert.equal((await fetch(`${base}/bridge/summary/stream`)).status, 405);
  assert.equal((await fetch(`${base}/bridge/unknown`, { method: "POST" })).status, 404);
  assert.equal((await post(`${base}/bridge/summary/stream`, "{}", { "Content-Type": "text/plain" })).status, 415);
  assert.equal((await post(`${base}/bridge/summary/stream`, "{bad")).status, 400);
  assert.equal((await post(`${base}/bridge/summary/stream`, { content_id: "../etc" })).status, 422);
  assert.equal((await post(`${base}/bridge/summary/stream`, { content_id: id, pad: "x".repeat(3000) })).status, 413);
  assert.equal((await post(`${base}/bridge/tts/stream`, { text: "你好", voice: "Nobody" })).status, 422);
  assert.equal((await post(`${base}/bridge/tts/stream`, { text: "长".repeat(6001), voice: "Serena" })).status, 422);
  // 经本机隧道转发的手机预览（Host 不是本机）与听模式接口一致，同样可用。
  const tunneled = await new Promise((resolve, reject) => {
    const req = request(`${base}/bridge/summary/stream`, { method: "POST",
      headers: { Host: "mobile-tunnel.invalid", "Content-Type": "application/json" } }, (res) => { res.resume(); resolve(res.statusCode); });
    req.on("error", reject);
    req.end(JSON.stringify({ content_id: "bad" }));
  });
  assert.equal(tunneled, 422, "tunneled requests reach the bridge");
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
