// Only a deliberate, same-origin reader action can reach the private streaming service.
import { createHash } from "node:crypto";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { spokenSummary } from "../web/mobile/summary-live.mjs";

const uuid = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i;
const receipt = /^\d{10}\.[a-f0-9]{64}\.[a-f0-9]{64}$/;
const voices = new Set(["Serena","Vivian","Dylan","Uncle_Fu"]);
const allowedErrors = new Set(["live_disabled","live_busy","request_replayed","material_changed",
  "retention_not_allowed","summary_export_denied","model_unavailable","insufficient_material","rate_limited"]);
const actions = {
  generate: ["content_id","version","action","request_id"],
  verify: ["content_id","version","action","receipt"],
  speak: ["content_id","version","action","receipt","summary","voice"],
};

function localEndpoint(url) {
  const parsed = new URL(url);
  if (parsed.hostname !== "127.0.0.1" || parsed.protocol !== "http:" || !parsed.port ||
      parsed.username || parsed.password || parsed.pathname !== "/" || parsed.search || parsed.hash) {
    throw new Error("实时服务只允许专用回环地址");
  }
  return parsed.origin;
}

export function liveConfig() {
  if (process.env.READER_SUMMARY !== "live") return null;
  return { url: process.env.DP_LIVE_READER_URL || "http://127.0.0.1:18771",
    key: process.env.DP_LIVE_READER_KEY, ttsUrl: process.env.MOBILE_TTS_URL || "http://127.0.0.1:8008" };
}

export function markLive(html) {
  return html.replace("<head>", '<head><meta name="reader-summary" content="live">');
}

function respond(res, status, data) {
  if (res.destroyed) return;
  if (res.headersSent) return res.destroy();
  res.writeHead(status,{"Content-Type":"application/json; charset=utf-8","Cache-Control":"private, no-store"});
  res.end(JSON.stringify(data));
}

async function parse(req) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    if ((size += chunk.length) > 32 * 1024) return null;
    chunks.push(chunk);
  }
  const data = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  if (!data || !Object.hasOwn(actions, data.action) || typeof data.action !== "string") return null;
  const fields = actions[data.action];
  if (Object.keys(data).length !== fields.length || fields.some(k=>!Object.hasOwn(data,k))) return null;
  if (typeof data.content_id !== "string" || !uuid.test(data.content_id) ||
      !Number.isSafeInteger(data.version) || data.version < 1 || data.version > 2147483647) return null;
  if (data.action === "generate") return typeof data.request_id === "string" && uuid.test(data.request_id) ? data : null;
  if (typeof data.receipt !== "string" || !receipt.test(data.receipt)) return null;
  if (data.action === "speak" && (!voices.has(data.voice) || typeof data.summary !== "string" ||
      !data.summary.trim() || data.summary.length > 12000)) return null;
  return data;
}

export function createLiveBridge(config, mode) {
  if (!config) return null;
  if (!["local", "member"].includes(mode) || !/^[\da-f]{64}$/i.test(config.key || "")) {
    throw new Error("实时摘要缺少独立服务凭据");
  }
  const service = localEndpoint(config.url), tts = localEndpoint(config.ttsUrl);
  return async (req,res,origin,member={}) => {
    if (req.method !== "POST") return respond(res,405,{code:"method_not_allowed"});
    if (req.url !== "/bridge/summary/live" || req.headers.origin !== origin || req.headers.authorization ||
        (req.headers["sec-fetch-site"] && req.headers["sec-fetch-site"] !== "same-origin") ||
        req.headers["x-summary-intent"] !== "reader" || !/^application\/json(?:;|$)/i.test(req.headers["content-type"]||"")) {
      return respond(res,403,{code:"origin_denied"});
    }
    const data = await parse(req).catch(()=>null);
    if (!data) return respond(res,422,{code:"invalid_request"});
    const controller = new AbortController();
    res.once("close",()=>controller.abort());
    const signal=AbortSignal.any([controller.signal, AbortSignal.timeout(data.action==="speak"?300000:200000)]);
    const headers={"Content-Type":"application/json","X-Live-Key":config.key,"X-Live-Reader":mode};
    if (mode==="member") {
      if (!member.Cookie || !member["x-session-id"] || !member["x-csrf-token"]) return respond(res,401,{code:"platform_auth_required"});
      Object.assign(headers,member,{origin:origin.startsWith("https:")?origin:service});
    }
    const body=data.action==="generate"?{action:data.action,request_id:data.request_id}:{action:"verify",receipt:data.receipt};
    const path="/v1/contents/"+data.content_id+"/versions/"+data.version+"/summary/stream";
    try {
      let response=await fetch(service+path,{method:"POST",headers,signal,body:JSON.stringify(body),cache:"no-store",redirect:"error"});
      if (!response.ok) {
        const detail=await response.json().then(j=>j.detail,()=>null);
        const code=allowedErrors.has(detail)?detail:({401:"platform_auth_required",403:"content_unavailable",404:"content_unavailable",
          409:"material_changed",422:"insufficient_material",429:"rate_limited"}[response.status]||"platform_unavailable");
        return respond(res,response.status,{code});
      }
      if(data.action!=="generate"){
        const result=await response.json();
        if(result.version!==data.version||result.summary_sha256!==data.receipt.split(".")[1])return respond(res,409,{code:"material_changed"});
        if(data.action==="verify")return respond(res,200,{version:data.version,summary_sha256:result.summary_sha256,speech:result.speech===true});
        if(!result.speech)return respond(res,403,{code:"speech_unavailable"});
        if(createHash("sha256").update(data.summary).digest("hex")!==result.summary_sha256)return respond(res,409,{code:"material_changed"});
        const text=spokenSummary({title:result.title,author:result.author},data.summary);
        // Qwen's ordinary /tts/stream inserts the input into SQLite. Never fall back to it.
        response=await fetch(tts+"/tts/live",{method:"POST",headers:{"Content-Type":"application/json"},signal,
          body:JSON.stringify({text,speaker:data.voice,language:"Chinese"}),cache:"no-store",redirect:"error"});
        if(!response.ok)return respond(res,503,{code:"speech_unavailable"});
      }
      if(!response.body||!response.headers.get("content-type")?.startsWith("application/x-ndjson")){
        return respond(res,502,{code:"invalid_stream"});
      }
      res.writeHead(200,{"Content-Type":"application/x-ndjson; charset=utf-8","Cache-Control":"private, no-store",
        "X-Accel-Buffering":"no","X-Content-Type-Options":"nosniff"});
      await pipeline(Readable.fromWeb(response.body),res);
    }catch{
      if(!controller.signal.aborted)respond(res,502,{code:data.action==="speak"?"speech_unavailable":"platform_unavailable"});
    }
  };
}
