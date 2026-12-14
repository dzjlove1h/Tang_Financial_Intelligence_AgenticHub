// 设计稿预览服务：/v2/ 提供新版 UI 设计稿，其余请求原样转发到现有移动端预览（默认 4173），
// 因此 / 仍是现有页面，/v1 接口沿用 4173 的本机鉴权与真实数据。不修改任何现有代码。
//
// 另提供两个仅限本机的桥接接口，替代中台尚未提供的「现场摘要」「现场转语音」：
//   POST /bridge/summary/stream  {content_id}        → NDJSON：stage / delta / done / error
//   POST /bridge/tts/stream      {text, voice, interrupt} → 透传本机 Qwen3-TTS 的 NDJSON 音频流
// 摘要不读取、不存储中台的版本摘要。模型调用走中台的 POST /v1/deepseek/chat/completions
// （DeepSeek 密钥留在中台，预览不接触任何凭据）；每次调用都计入中台 DeepSeek 账户用量。
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname } from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { MODEL_OPTIONS, SYSTEM_PROMPT, TEMPLATE_ID, buildUserPrompt } from "../design-preview/mobile-v2/summary-prompt.mjs";

const root = new URL("../design-preview/mobile-v2/", import.meta.url);
const upstream = process.env.MOBILE_PREVIEW_URL || "http://127.0.0.1:4173";
// 中台地址：--platform <url> 优先，其次 DATA_PLATFORM_URL，默认本机 18761。只接受本机地址。
const platformArg = process.argv.indexOf("--platform");
const platform = (platformArg > 0 && process.argv[platformArg + 1]) || process.env.DATA_PLATFORM_URL || "http://127.0.0.1:18761";
if (!/^http:\/\/(127\.0\.0\.1|localhost):\d+\/?$/.test(platform)) throw new Error("中台地址只能是本机地址");
const ttsBase = process.env.DP_TTS_BASE_URL || "http://127.0.0.1:8008";
const port = Number(process.env.PORT || 4174);
const types = {
  ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8", ".js": "text/javascript; charset=utf-8",
  ".svg": "image/svg+xml", ".png": "image/png",
};


async function serveDesign(path, response) {
  const relative = path === "/v2/" || path === "/v2" ? "index.html" : path.slice("/v2/".length);
  if (!/^[a-z0-9-]+(?:\/[a-z0-9-]+)*\.[a-z]+$/i.test(relative)) {
    response.writeHead(404).end();
    return;
  }
  try {
    const body = await readFile(new URL(relative, root));
    response.writeHead(200, { "Content-Type": types[extname(relative)] || "application/octet-stream",
      "Cache-Control": "no-cache" });
    response.end(body);
  } catch {
    response.writeHead(404).end();
  }
}

async function forward(request, response) {
  const controller = new AbortController();
  response.once("close", () => controller.abort());
  const headers = {};
  for (const name of ["accept", "content-type", "range"]) if (request.headers[name]) headers[name] = request.headers[name];
  let body;
  if (request.method === "POST") {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    body = Buffer.concat(chunks);
  }
  try {
    const reply = await fetch(new URL(request.url, upstream), {
      method: request.method, headers, body, redirect: "manual", signal: controller.signal,
    });
    const forwarded = {};
    reply.headers.forEach((value, name) => {
      if (!["content-encoding", "transfer-encoding", "connection"].includes(name)) forwarded[name] = value;
    });
    response.writeHead(reply.status, forwarded);
    if (reply.body) await pipeline(Readable.fromWeb(reply.body), response);
    else response.end();
  } catch {
    if (!response.headersSent) response.writeHead(502, { "Content-Type": "application/json" }).end('{"code":"preview_unavailable"}');
    else response.destroy();
  }
}

async function readJson(request, limit) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > limit) throw Object.assign(new Error("too large"), { status: 413 });
    chunks.push(chunk);
  }
  try { return JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}"); } catch { throw Object.assign(new Error("bad json"), { status: 400 }); }
}

function fail(response, status, code) {
  if (!response.headersSent) response.writeHead(status, { "Content-Type": "application/json; charset=utf-8" }).end(JSON.stringify({ code }));
}

// ── 现场摘要 ───────────────────────────────────────────────────────────────
const timeFmt = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", year: "numeric", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

async function upstreamJson(path, signal) {
  const reply = await fetch(new URL(path, upstream), { headers: { Accept: "application/json" }, signal });
  if (!reply.ok) throw Object.assign(new Error("upstream"), { status: reply.status });
  return reply.json();
}

// 按文章 ID 在服务端组装材料（优先 v2 内容块，退回 v1）。前端不上传原文。
async function materialsFor(id, signal) {
  let article;
  let via = "v2";
  try { article = await upstreamJson(`/v2/contents/${id}`, signal); } catch (error) {
    if (signal.aborted || ![404, 405].includes(error.status)) throw error;
    via = "v1";
    article = await upstreamJson(`/v1/contents/${id}`, signal);
  }
  const blocks = via === "v2" ? article.content_blocks || [] : [
    ...(article.paragraphs || []).map((paragraph) => ({ type: "paragraph", text: paragraph.text })),
    ...(article.images || []).map(() => ({ type: "image", availability: "ready" })),
    ...(/douyin\.com\/video\//.test(article.source_url || "") ? [{ type: "video", availability: "reference_only" }] : []),
  ];
  const body = blocks.filter((block) => block.type === "paragraph").map((block) => block.text).join("\n");
  const images = blocks.filter((block) => block.type === "image").length;
  const videos = blocks.filter((block) => block.type === "video").length;
  // 预览环境拿不到中台缓存的配图识别和视频转写，如实标注覆盖情况。
  const missing = [images && "配图识别", videos && "视频转写"].filter(Boolean);
  const time = article.published_at || article.collected_at;
  return {
    platform: article.platform, author: article.author_name, title: article.title, body,
    published: time ? timeFmt.format(new Date(time)) : "",
    coverage: missing.length ? `部分材料未读取（${missing.join("、")}暂不可用）` : "完整",
    stats: { paragraphs: blocks.filter((block) => block.type === "paragraph").length, images, videos, via },
  };
}

// 中台 DeepSeek 文本对话：请求体只接受 model / messages / max_tokens / thinking。
const PLATFORM_ERRORS = { 401: "platform_auth_required", 402: "insufficient_balance", 422: "model_failed", 429: "rate_limited", 504: "model_timeout" };

async function platformCompletion(materials, signal) {
  let reply;
  try {
    reply = await fetch(new URL("/v1/deepseek/chat/completions", platform), {
      method: "POST", signal, headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({
        model: MODEL_OPTIONS.model, max_tokens: MODEL_OPTIONS.max_tokens, thinking: false,
        messages: [{ role: "system", content: SYSTEM_PROMPT }, { role: "user", content: buildUserPrompt(materials) }],
      }),
    });
  } catch (error) {
    if (signal.aborted) throw error;
    throw Object.assign(new Error("platform"), { code: "platform_unavailable" });
  }
  const body = await reply.json().catch(() => ({}));
  if (!reply.ok) {
    const notConfigured = reply.status === 503 && /not configured/i.test(`${body.detail || body.message || ""}`);
    throw Object.assign(new Error("deepseek"), { code: notConfigured ? "deepseek_not_configured" : PLATFORM_ERRORS[reply.status] || "model_failed" });
  }
  const text = body.choices?.[0]?.message?.content;
  if (typeof text !== "string" || !text.trim()) throw Object.assign(new Error("empty"), { code: "model_failed" });
  const usage = body.usage && { prompt_tokens: body.usage.prompt_tokens, completion_tokens: body.usage.completion_tokens };
  return { text, usage };
}

const pause = (ms, signal) => new Promise((resolve) => {
  const timer = setTimeout(resolve, ms);
  signal.addEventListener("abort", () => { clearTimeout(timer); resolve(); }, { once: true });
});

// 约 120 字/秒，标题行一次给出；600 字的摘要约 5 秒打完。
async function typeOut(text, send, signal) {
  for (const line of text.replace(/\r\n/g, "\n").split(/(?<=\n)/)) {
    if (signal.aborted) return;
    if (/^##\s/.test(line)) { send({ type: "delta", text: line }); await pause(60, signal); continue; }
    for (let index = 0; index < line.length && !signal.aborted; index += 3) {
      send({ type: "delta", text: line.slice(index, index + 3) });
      await pause(25, signal);
    }
  }
}

async function summaryStream(request, response) {
  const input = await readJson(request, 2048);
  if (!/^[0-9a-f-]{36}$/i.test(input.content_id || "")) return fail(response, 422, "invalid_content_id");
  const controller = new AbortController();
  response.once("close", () => controller.abort());
  response.writeHead(200, { "Content-Type": "application/x-ndjson; charset=utf-8", "Cache-Control": "no-store", "X-Accel-Buffering": "no" });
  const send = (event) => response.write(`${JSON.stringify(event)}\n`);
  try {
    send({ type: "stage", stage: "reading" });
    const materials = await materialsFor(input.content_id, controller.signal);
    send({ type: "material", coverage: materials.coverage, ...materials.stats });
    if (!materials.body.trim() && !materials.title?.trim()) {
      send({ type: "delta", text: "## 说明\n材料不足，无法生成摘要。" });
      send({ type: "done", template: TEMPLATE_ID });
      return response.end();
    }
    send({ type: "stage", stage: "writing" });
    const started = Date.now();
    const completion = await platformCompletion(materials, controller.signal);
    const waited = Date.now() - started;
    // 中台接口同步返回整段结果，这里按行、按字逐段推给前端，呈现“正在生成”的效果。
    await typeOut(completion.text, send, controller.signal);
    if (controller.signal.aborted) return response.destroy();
    send({ type: "done", template: TEMPLATE_ID, first_token_ms: waited, total_ms: Date.now() - started, usage: completion.usage });
    response.end();
  } catch (error) {
    if (controller.signal.aborted) return response.destroy();
    send({ type: "error", code: error.code || (error.status === 404 ? "content_unavailable" : "summary_failed") });
    response.end();
  }
}

// ── 现场转语音：透传本机 Qwen3-TTS 流式接口 ──────────────────────────────────
const VOICES = new Set(["Vivian", "Serena", "Uncle_Fu", "Dylan"]);

async function ttsStream(request, response) {
  const input = await readJson(request, 64 * 1024);
  const text = typeof input.text === "string" ? input.text.trim() : "";
  if (!text || text.length > 6000) return fail(response, 422, "invalid_text");
  if (!VOICES.has(input.voice)) return fail(response, 422, "invalid_voice");
  const controller = new AbortController();
  response.once("close", () => controller.abort());
  try {
    const created = await fetch(`${ttsBase}/tts/stream`, {
      method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, language: "Chinese", speaker: input.voice, interrupt_current: input.interrupt === true }),
    });
    if (!created.ok) return fail(response, created.status === 503 ? 503 : 502, "tts_unavailable");
    const task = await created.json();
    const stream = await fetch(`${ttsBase}${task.stream_url}`, { signal: controller.signal, headers: { Accept: "application/x-ndjson" } });
    if (!stream.ok || !stream.body) return fail(response, 502, "tts_stream_failed");
    response.writeHead(200, { "Content-Type": "application/x-ndjson; charset=utf-8", "Cache-Control": "no-store", "X-Accel-Buffering": "no" });
    await pipeline(Readable.fromWeb(stream.body), response);
  } catch {
    if (controller.signal.aborted) return;
    if (!response.headersSent) fail(response, 502, "tts_unavailable");
    else response.destroy();
  }
}

const loopback = (request) => ["127.0.0.1", "::1", "::ffff:127.0.0.1"].includes(request.socket.remoteAddress);

createServer((request, response) => {
  const path = new URL(request.url, "http://design.local").pathname;
  if (path.startsWith("/bridge/")) {
    if (!loopback(request) || request.method !== "POST") return fail(response, 404, "not_found");
    const handler = path === "/bridge/summary/stream" ? summaryStream : path === "/bridge/tts/stream" ? ttsStream : null;
    if (!handler) return fail(response, 404, "not_found");
    handler(request, response).catch((error) => fail(response, error.status || 500, "bridge_failed"));
    return;
  }
  // /v2/contents 是中台图文视频详情接口，照常转发；其余 /v2/ 是设计稿文件。
  if (path.startsWith("/v2/contents/")) void forward(request, response);
  else if (path === "/v2" || path.startsWith("/v2/")) void serveDesign(path, response);
  else void forward(request, response);
}).listen(port, "127.0.0.1", () => {
  console.log(`设计稿 http://127.0.0.1:${port}/v2/ · 现有页面 http://127.0.0.1:${port}/ · AI 摘要走中台 ${platform}/v1/deepseek`);
});
