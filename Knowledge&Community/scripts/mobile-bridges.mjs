// 本机预览的两个桥接接口（只接受本机连接，含经本机隧道转发的手机预览），替代中台尚未提供的「现场摘要」「现场转语音」：
// 注意：经隧道公开时，拿到隧道地址的人都能触发 DeepSeek 调用并计入中台账户用量。
//   POST /bridge/summary/stream  {content_id}             → NDJSON：stage / material / delta / done / error
//   POST /bridge/tts/stream      {text, voice, interrupt} → 透传本机 Qwen3-TTS 的 NDJSON 音频流
// 摘要不读取、不存储中台的版本摘要。模型调用走中台 POST /v1/deepseek/chat/completions，
// DeepSeek 密钥只在中台；每次调用都计入中台 DeepSeek 账户用量。
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { MODEL_OPTIONS, SYSTEM_PROMPT, TEMPLATE_ID, buildUserPrompt } from "../web/mobile/summary-prompt.mjs";

const VOICES = new Set(["Vivian", "Serena", "Uncle_Fu", "Dylan"]);
const PLATFORM_ERRORS = { 401: "platform_auth_required", 402: "insufficient_balance", 422: "model_failed", 429: "rate_limited", 504: "model_timeout" };
const timeFormat = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", year: "numeric", month: "long",
  day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

function fail(response, status, code) {
  if (response.headersSent) return response.destroy();
  response.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
  response.end(JSON.stringify({ code }));
}

async function readJson(request, limit) {
  if (!/^application\/json(?:\s*;|$)/i.test(request.headers["content-type"] ?? "")) {
    throw Object.assign(new Error("json required"), { status: 415, code: "json_required" });
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > limit) throw Object.assign(new Error("too large"), { status: 413, code: "body_too_large" });
    chunks.push(chunk);
  }
  try {
    const value = JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}");
    if (value && typeof value === "object") return value;
  } catch { /* 下面统一报错 */ }
  throw Object.assign(new Error("bad json"), { status: 400, code: "invalid_json" });
}

const pause = (ms, signal) => new Promise((resolve) => {
  const timer = setTimeout(resolve, ms);
  signal.addEventListener("abort", () => { clearTimeout(timer); resolve(); }, { once: true });
});

// 中台接口同步返回整段结果：按行、按字逐段推送（约 120 字/秒），小节标题整行给出。
async function typeOut(text, send, signal, { step = 3, delay = 25 } = {}) {
  for (const line of text.replace(/\r\n/g, "\n").split(/(?<=\n)/)) {
    if (signal.aborted) return;
    if (/^##\s/.test(line)) {
      send({ type: "delta", text: line });
      await pause(delay * 2, signal);
      continue;
    }
    for (let index = 0; index < line.length && !signal.aborted; index += step) {
      send({ type: "delta", text: line.slice(index, index + step) });
      await pause(delay, signal);
    }
  }
}

/**
 * @param {object} options
 * @param {(path: string, signal: AbortSignal) => Promise<Response>} options.readContent 读取文章详情（沿用预览的鉴权和上游）
 * @param {string} options.deepseekOrigin 中台地址，用于 /v1/deepseek/chat/completions
 * @param {string} [options.deepseekAuthorization] 可选的成员令牌（中台目前不要求）
 * @param {string} options.ttsOrigin 本机 Qwen3-TTS 服务地址
 * @param {{ step?: number, delay?: number }} [options.typing] 逐段推送的节奏（测试可调快）
 */
export function createBridges({ readContent, deepseekOrigin, deepseekAuthorization, ttsOrigin, typing }) {
  async function contentJson(path, signal) {
    const reply = await readContent(path, signal);
    if (!reply.ok) throw Object.assign(new Error("content"), { status: reply.status });
    return reply.json();
  }

  // 按文章 ID 在服务端组装材料（优先 /v2 内容块，退回 /v1）。前端不上传原文。
  async function materialsFor(id, signal) {
    let article;
    let via = "v2";
    try {
      article = await contentJson(`/v2/contents/${id}`, signal);
    } catch (error) {
      if (signal.aborted || ![404, 405, 501].includes(error.status)) throw error;
      via = "v1";
      article = await contentJson(`/v1/contents/${id}`, signal);
    }
    const blocks = via === "v2" ? (Array.isArray(article.content_blocks) ? article.content_blocks : []) : [
      ...(article.paragraphs || []).map((paragraph) => ({ type: "paragraph", text: paragraph?.text ?? paragraph })),
      ...(article.images || []).map(() => ({ type: "image" })),
      ...(/douyin\.com\/video\//.test(article.source_url || "") ? [{ type: "video" }] : []),
    ];
    const paragraphs = blocks.filter((block) => block.type === "paragraph" && typeof block.text === "string");
    const body = paragraphs.map((block) => block.text).join("\n") || (typeof article.body_text === "string" ? article.body_text : "");
    const images = blocks.filter((block) => block.type === "image").length;
    const videos = blocks.filter((block) => block.type === "video").length;
    // 预览拿不到中台缓存的配图识别和视频转写，如实标注覆盖情况。
    const missing = [images && "配图识别", videos && "视频转写"].filter(Boolean);
    const time = article.published_at || article.collected_at;
    return {
      platform: article.platform, author: article.author_name, title: article.title, body,
      published: time && Number.isFinite(Date.parse(time)) ? timeFormat.format(new Date(time)) : "",
      coverage: missing.length ? `部分材料未读取（${missing.join("、")}暂不可用）` : "完整",
      stats: { paragraphs: paragraphs.length, images, videos, via },
    };
  }

  async function complete(materials, signal) {
    let reply;
    try {
      reply = await fetch(new URL("/v1/deepseek/chat/completions", deepseekOrigin), {
        method: "POST", signal, redirect: "error",
        headers: { "Content-Type": "application/json", Accept: "application/json",
          ...(deepseekAuthorization && { Authorization: deepseekAuthorization }) },
        // 中台请求体只接受 model / messages / max_tokens / thinking。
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
    return { text, usage: body.usage && { prompt_tokens: body.usage.prompt_tokens, completion_tokens: body.usage.completion_tokens } };
  }

  async function summary(request, response) {
    const input = await readJson(request, 2048);
    if (typeof input.content_id !== "string" || !/^[0-9a-f-]{36}$/i.test(input.content_id)) return fail(response, 422, "invalid_content_id");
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
      const completion = await complete(materials, controller.signal);
      const waited = Date.now() - started;
      await typeOut(completion.text, send, controller.signal, typing);
      if (controller.signal.aborted) return response.destroy();
      send({ type: "done", template: TEMPLATE_ID, first_token_ms: waited, total_ms: Date.now() - started, usage: completion.usage });
      response.end();
    } catch (error) {
      if (controller.signal.aborted) return response.destroy();
      send({ type: "error", code: error.code || ([403, 404].includes(error.status) ? "content_unavailable" : "summary_failed") });
      response.end();
    }
  }

  async function speech(request, response) {
    const input = await readJson(request, 64 * 1024);
    const text = typeof input.text === "string" ? input.text.trim() : "";
    if (!text || text.length > 6000) return fail(response, 422, "invalid_text");
    if (!VOICES.has(input.voice)) return fail(response, 422, "invalid_voice");
    const controller = new AbortController();
    response.once("close", () => controller.abort());
    try {
      const created = await fetch(new URL("/tts/stream", ttsOrigin), {
        method: "POST", signal: controller.signal, redirect: "error", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, language: "Chinese", speaker: input.voice, interrupt_current: input.interrupt === true }),
      });
      if (!created.ok) return fail(response, created.status === 503 ? 503 : 502, "tts_unavailable");
      const task = await created.json();
      if (typeof task.stream_url !== "string" || !task.stream_url.startsWith("/tts/tasks/")) return fail(response, 502, "tts_unavailable");
      const stream = await fetch(new URL(task.stream_url, ttsOrigin), {
        signal: controller.signal, redirect: "error", headers: { Accept: "application/x-ndjson" },
      });
      if (!stream.ok || !stream.body) return fail(response, 502, "tts_stream_failed");
      response.writeHead(200, { "Content-Type": "application/x-ndjson; charset=utf-8", "Cache-Control": "no-store", "X-Accel-Buffering": "no" });
      await pipeline(Readable.fromWeb(stream.body), response);
    } catch {
      if (controller.signal.aborted || response.destroyed) return;
      fail(response, 502, "tts_unavailable");
    }
  }

  const routes = new Map([["/bridge/summary/stream", summary], ["/bridge/tts/stream", speech]]);

  /** 处理 /bridge/*；返回 false 表示不是桥接路径。localPeer：连接来自本机（与听模式接口规则一致）。 */
  return function handle(request, response, path, localPeer) {
    if (!path.startsWith("/bridge/")) return false;
    const route = routes.get(path);
    if (!route || !localPeer) fail(response, 404, "not_found");
    else if (request.method !== "POST") fail(response, 405, "method_not_allowed");
    else route(request, response).catch((error) => fail(response, error.status || 500, error.code || "bridge_failed"));
    return true;
  };
}
