// 版本摘要只读取中台已发布结果。独立语音预览不参与摘要朗读。
import { createHash } from "node:crypto";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

const VOICES = new Set(["Vivian", "Serena", "Uncle_Fu", "Dylan"]);
const UUID = /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i;
const ERRORS = { 401: "platform_auth_required", 403: "content_unavailable",
  404: "content_unavailable", 429: "rate_limited" };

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

export function createBridges({ readProcessing, ttsOrigin, allowGlobalInterrupt = false, fusion = false }) {
  async function summary(request, response) {
    const input = await readJson(request, 2048);
    const { content_id: id, version } = input;
    if (typeof id !== "string" || !UUID.test(id)) return fail(response, 422, "invalid_content_id");
    if (!Number.isSafeInteger(version) || version < 1 || version > 2147483647) return fail(response, 422, "invalid_version");
    const controller = new AbortController();
    response.once("close", () => controller.abort());
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]);
    response.writeHead(200, { "Content-Type": "application/x-ndjson; charset=utf-8", "Cache-Control": "private, no-store", "X-Accel-Buffering": "no" });
    const send = (event) => response.write(JSON.stringify(event) + "\n");
    try {
      send({ type: "stage", stage: "reading" });
      if (input.target === "summary") {
        if (!fusion) return void send({type:"error",code:"summary_blocked"});
        const data = await readProcessing(`/v2/contents/${id}/versions/${version}/analysis?target=summary`,signal,request);
        if (!data.ok) return void send({type:"error",code:ERRORS[data.status] || "platform_unavailable"});
        const state = await data.json(), r = state.published;
        if (state.version !== version || state.origin !== "simulation") return void send({type:"error",code:"version_mismatch"});
        if (r?.origin !== "simulation" || !UUID.test(r.revision_id) || !r.summary) return void send({type:"error",code:"summary_missing"});
        send({type:"material",version,origin:r.origin,revision_id:r.revision_id,coverage_detail:r.coverage_detail});
        send({type:"delta",text:r.summary});
        return void send({type:"done",version,origin:r.origin,revision_id:r.revision_id,summary_sha256:createHash("sha256").update(r.summary).digest("hex")});
      }
      const reply = await readProcessing(`/v1/contents/${id}/versions/${version}/processing`, signal, request);
      if (!reply.ok) {
        send({ type: "error", code: ERRORS[reply.status] || "platform_unavailable" });
        return;
      }
      const data = await reply.json();
      if (data.input_content_version !== version) {
        send({ type: "error", code: "version_mismatch" });
        return;
      }
      if (data.processing_status !== "succeeded" || typeof data.summary !== "string" || !data.summary.trim()) {
        const pending = ["queued", "running"].includes(data.generation_status);
        send({ type: "error", code: pending ? "summary_pending" : data.can_generate ? "summary_missing" : "summary_blocked" });
        return;
      }
      send({ type: "material", legacy: true, coverage: data.coverage, version,
        generation_status: data.generation_status });
      send({ type: "delta", text: data.summary });
      send({ type: "done", version, template: data.prompt_version,
        summary_sha256: createHash("sha256").update(data.summary).digest("hex") });
    } catch {
      if (!controller.signal.aborted) send({ type: "error", code: "platform_unavailable" });
    } finally {
      if (!response.destroyed) response.end();
    }
  }

  async function speech(request, response) {
    const input = await readJson(request, 64 * 1024);
    const text = typeof input.text === "string" ? input.text.trim() : "";
    if (!text || text.length > 6000) return fail(response, 422, "invalid_text");
    if (!VOICES.has(input.voice)) return fail(response, 422, "invalid_voice");
    // 本机语音服务的 interrupt_current 会打断共享队列，成员只能中断自己的文章任务。
    if (input.interrupt === true && !allowGlobalInterrupt) return fail(response, 403, "interrupt_denied");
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
