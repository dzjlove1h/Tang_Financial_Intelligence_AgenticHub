// 中台与私人知识各有独立回环入口。预览令牌、全库代理和调试热重载不进入此进程。
import { createServer } from "node:http";
import { analysisBody, analysisRoute, fusionAllowed, markAnalysis } from "./analysis-routes.mjs";
import { timingSafeEqual } from "node:crypto";
import { readFile } from "node:fs/promises";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { createBridges } from "./mobile-bridges.mjs";
import { createLiveBridge, liveConfig, markLive } from "./live-summary-bridge.mjs";

if (process.channel) process.once("disconnect", () => process.exit(0));
const local = process.env.MEMBER_LOCAL === "1";
const port = Number(process.env.MEMBER_PORT || (local && process.env.READER_SUMMARY === "live" ? 4187 : 4180));
const origin = local ? "http://localhost:" + port : process.env.DP_PUBLIC_ORIGIN;
const upstream = new URL(process.env.MEMBER_UPSTREAM || "http://127.0.0.1:18761");
const knowledge = new URL(process.env.KNOWLEDGE_UPSTREAM || "http://127.0.0.1:18765");
if (knowledge.hostname !== "127.0.0.1" || knowledge.protocol !== "http:" ||
    !knowledge.port || ["18762","18763"].includes(knowledge.port) || knowledge.origin === upstream.origin) {
  throw new Error("请检查独立的本机知识服务地址。");
}
if (!origin || (!local && !/^https:\/\/[a-z0-9.-]+(:\d+)?$/i.test(origin)) ||
    upstream.hostname !== "127.0.0.1" || ["18762","18763"].includes(upstream.port) ||
    ["MOBILE_PREVIEW_TOKEN","MOBILE_LOCAL_FEED_URL","MOBILE_LOCAL_LISTEN_URL","DP_MOBILE_FEED_KEY","DP_LOCAL_DEV_MEMBER"]
      .some(key => process.env[key])) throw new Error("请使用独立成员入口，检查正式域名、预览配置和上游端口。");

const root = new URL("../web/mobile/", import.meta.url);
const manual = local && fusionAllowed(process.env.READER_FUSION === "manual",upstream);
const fusion = local && fusionAllowed(process.env.READER_FUSION === "simulation", upstream);
const desktop = process.env.MEMBER_READER === "pc";
const realtime = desktop ? null : createLiveBridge(liveConfig(), "member");
if (desktop && !manual) throw new Error("成员电脑阅读需要本机手动模式。");
const pc = new URL("../web/pc/", import.meta.url);
const routes = [
  ["PUT", /^\/v1\/sources\/[a-f\d-]{36}\/quote-permission$/],
  ["GET", /^\/v1\/references\/[a-f\d-]{36}\/status$/],
  ["DELETE", /^\/v1\/references\/[a-f\d-]{36}$/],
  ["GET", /^\/v1\/flash-news(?:\/(?:changes|stream|stats|[a-f\d-]{36}(?:\/versions)?))?$/],
  ["POST", /^\/v1\/contents\/[a-f\d-]{36}\/anchors\/resolve$/],
  ["GET", /^\/ui\/(?:index\.html|account\.(?:css|html|js)|sources\.js|styles\.css)?$/],
  ["GET", /^\/v1\/(?:auth\/sessions?|me|members\/[a-f\d-]{36}\/(?:profile|avatar)|admin\/(?:members|audit-events)|monitoring|sources(?:\/[a-f\d-]{36}\/runs(?:\/[a-f\d-]{36})?)?)$/],
  ["POST", /^\/v1\/(?:auth\/(?:login|activate|password\/(?:change|reset)|logout(?:-all)?|reauthenticate)|admin\/members(?:\/[a-f\d-]{36}\/tickets)?|source-imports\/(?:preview|confirm)|source-categories\/batch|sources(?:\/[a-f\d-]{36}\/(?:actions\/(?:subscribe|unsubscribe|pause|resume|archive|request-delete)|promotions|sync))?)$/],
  ["PATCH", /^\/v1\/(?:me|(?:admin\/members|sources)\/[a-f\d-]{36})$/],
  ["PUT", /^\/v1\/me\/avatar$/],
  ["DELETE", /^\/v1\/(?:me\/avatar|auth\/sessions\/[a-f\d-]{36})$/],
  ["GET", /^\/v2\/contents\/[a-f\d-]{36}(?:\/versions\/[1-9]\d*(?:\/media\/[a-f\d-]{36})?)?$/],
  ["GET", /^\/v1\/contents(?:\/[a-f\d-]{36}(?:\/versions\/[1-9]\d*(?:\/processing|\/speech\/(?:[a-f\d-]{36}|jobs\/[a-f\d-]{36}(?:\/stream)?))?)?)?$/],
  ["GET", /^\/v1\/speech\/(?:models\/qwen3-tts|prompts\/media-summary\/(?:Vivian|Serena|Uncle_Fu|Dylan))$/],
  ["POST", /^\/v1\/contents\/[a-f\d-]{36}\/versions\/[1-9]\d*\/speech$/],
  // 我的关注：查找、核对、订阅和本人来源的手动采集。暂停、恢复沿用上面的来源动作；企业来源的写操作由中台限定管理员。
  ["GET", /^\/v2\/(?:account-capabilities|follows(?:\/[a-f\d-]{36}\/(?:status|contents))?)$/],
  ["POST", /^\/v2\/(?:accounts\/(?:search|resolve)|account-candidates\/[a-f\d-]{36}\/validate|follows(?:\/[a-f\d-]{36}\/(?:subscribe|unsubscribe|works))?)$/],
  ["GET", /^\/v1\/sources\/[a-f\d-]{36}\/(?:collection-schedule|collection-jobs(?:\/[a-f\d-]{36})?)$/],
  ["PUT", /^\/v1\/sources\/[a-f\d-]{36}\/collection-schedule$/],
  ["POST", /^\/v1\/sources\/[a-f\d-]{36}\/collection-jobs(?:\/[a-f\d-]{36}\/retry)?$/],
];

const privateRoutes = [
  ["GET", /^\/v1\/community\/groups(?:\/[a-f\d-]{36})?$/],
  ["POST", /^\/v1\/community\/groups(?:\/[a-f\d-]{36}\/archive)?$/],
  ["PUT", /^\/v1\/community\/groups\/[a-f\d-]{36}$/],
  ["DELETE", /^\/v1\/community\/groups\/[a-f\d-]{36}\/membership$/],
  ["GET", /^\/v1\/knowledge\/(?:history|articles\/[a-f\d-]{36}\/progress|bot\/permissions)$/],
  ["PUT", /^\/v1\/knowledge\/(?:articles\/[a-f\d-]{36}\/progress|bot\/permissions)$/],
  ["POST", /^\/v1\/knowledge\/(?:articles\/[a-f\d-]{36}\/opens|history\/clear|bot\/search)$/],
  ["DELETE", /^\/v1\/knowledge\/(?:history\/[a-f\d-]{36}|articles\/[a-f\d-]{36}\/progress)$/],
  ["GET", /^\/v1\/community\/(?:articles\/[a-f\d-]{36}\/reactions|me\/(?:likes|saves)|notifications(?:\/unread-count)?|reports)$/],
  ["POST", /^\/v1\/community\/(?:reports(?:\/[a-f\d-]{36}\/resolve)?|notifications\/read-through|search)$/],
  ["PUT", /^\/v1\/community\/notifications\/[1-9]\d{0,18}\/read$/],
  ...["PUT","DELETE"].map(method=>[method,/^\/v1\/community\/(?:(?:posts|comments)\/[a-f\d-]{36}\/(?:like|save)|articles\/[a-f\d-]{36}\/like)$/]),
  ["GET", /^\/v1\/community\/(?:articles\/[a-f\d-]{36}\/(?:permissions|comments|related-posts|notes)|posts(?:\/[a-f\d-]{36}(?:\/(?:comments|image))?)?|comments(?:\/[a-f\d-]{36}(?:\/replies)?)?)$/],
  ["POST", /^\/v1\/community\/(?:publication-previews|posts|(?:articles|posts)\/[a-f\d-]{36}\/comments|comments\/[a-f\d-]{36}\/replies|(?:posts|comments)\/[a-f\d-]{36}\/(?:withdraw|hide))$/],
  ["DELETE", /^\/v1\/community\/(?:posts|comments)\/[a-f\d-]{36}(?:\/citation)?$/],
  ["GET", /^\/v1\/knowledge\/(?:articles\/[a-f\d-]{36}\/state|folders|bookmarks|notes(?:\/[a-f\d-]{36})?|highlights(?:\/[a-f\d-]{36}(?:\/anchors)?)?)$/],
  ["POST", /^\/v1\/knowledge\/(?:articles\/[a-f\d-]{36}\/highlights|highlights\/[a-f\d-]{36}\/anchors|folders|notes)$/],
  ["POST", /^\/v2\/contents\/[a-f\d-]{36}\/anchors\/resolve-batch$/],
  ["PATCH", /^\/v1\/knowledge\/(?:highlights|notes|folders)\/[a-f\d-]{36}$/],
  ["DELETE", /^\/v1\/knowledge\/(?:highlights|notes|folders|bookmarks)\/[a-f\d-]{36}$/],
  ["PUT", /^\/v1\/knowledge\/bookmarks\/[a-f\d-]{36}$/],
  ["PUT", /^\/v1\/knowledge\/notes\/[a-f\d-]{36}\/visibility$/],
];

function reject(res, status, code) {
  if (res.headersSent) return res.destroy();
  res.writeHead(status, { "Content-Type":"application/json" });
  res.end(JSON.stringify({code}));
}

function credentials(req) {
  const name = local ? "tang_session=" : "__Host-tang_session=";
  const cookie = (req.headers.cookie || "").split(/;\s*/).find(pair => pair.startsWith(name));
  const headers = { "X-Session-Required":"1" };
  if (cookie) headers.Cookie = cookie;
  for (const key of ["x-session-id","x-csrf-token"]) if (req.headers[key]) headers[key] = req.headers[key];
  return headers;
}

async function session(headers) {
  const answer = await fetch(upstream.origin+"/v1/auth/session", {
    headers, signal:AbortSignal.timeout(5000), redirect:"error", cache:"no-store"
  });
  if (answer.status === 401) return null;
  if (!answer.ok) throw new Error("Identity unavailable");
  return answer.json();
}

function monitor(res, headers) {
  const timer = setInterval(async () => {
    try { if (!await session(headers)) res.destroy(); }
    catch { res.destroy(); }
  }, 10000);
  res.once("close", () => clearInterval(timer));
}

async function bridge(req, res, path, headers) {
  if (req.method !== "POST") return reject(res,405,"method_not_allowed");
  const member = await session(headers);
  if (!member) return reject(res,401,"platform_auth_required");
  const proof = Buffer.from(headers["x-csrf-token"] || "");
  const expected = Buffer.from(member.csrf_token);
  if (proof.length !== expected.length || !timingSafeEqual(proof,expected)) return reject(res,403,"csrf");
  const readProcessing = (url, signal) => fetch(upstream.origin+url, {headers, signal, redirect:"error", cache:"no-store"});
  if (path === "/bridge/tts/stream") {
    const response = await readProcessing("/v1/speech/models/qwen3-tts",AbortSignal.timeout(5000));
    if (!response.ok || !(await response.json()).enabled) return reject(res,403,"speech_unavailable");
  }
  monitor(res,headers);
  if (path === "/bridge/summary/live" && realtime) return realtime(req,res,origin,headers);
  const handle = createBridges({readProcessing, fusion, ttsOrigin:"http://127.0.0.1:8008"});
  handle(req,res,path,true);
}

async function proxy(req,res,url,headers,destination=upstream) {
  const controller = new AbortController();
  const flashStream = url.pathname === "/v1/flash-news/stream";
  if (flashStream && req.headers["last-event-id"]) headers["last-event-id"] = req.headers["last-event-id"];
  res.once("close",() => controller.abort());
  for (const key of ["content-type","if-match","range","accept"]) {
    if (req.headers[key]) headers[key] = req.headers[key];
  }
  let body;
  if (req.method !== "GET") {
    headers.Origin = local ? destination.origin : origin;
    const limit = url.pathname.startsWith("/v1/community/") ? 1800000 : destination === knowledge ? 524288 : url.pathname === "/v1/me/avatar" ? 2097152 : url.pathname.startsWith("/v1/source-imports/") ? 3100000 : 65536;
    const chunks = [];
    let total = 0;
    for await (const chunk of req) {
      total += chunk.length;
      if (total > limit) return reject(res,413,"body_too_large");
      chunks.push(chunk);
    }
    body = Buffer.concat(chunks);
    if (url.pathname.includes("/analysis") && !analysisBody(url.pathname, body)) return reject(res,422,"invalid_analysis");
  }
  const retrieve = () => fetch(destination.origin+url.pathname+url.search, {
    method:req.method, headers, body, redirect:"error", cache:"no-store",
    signal:flashStream ? controller.signal : AbortSignal.any([controller.signal, AbortSignal.timeout(300000)])
  });
  // 仅在首次响应前恢复一次断开的只读连接。写请求、已开始的流和权限拒绝均不重放。
  const mediaRead = req.method==="GET" && url.pathname.startsWith("/v2/contents/") && url.pathname.includes("/media/");
  const discussionRead = req.method==="GET" && destination===knowledge && url.pathname.startsWith("/v1/community/");
  let reply;
  try {
    reply = await retrieve();
  } catch(error) {
    if (!(mediaRead || discussionRead) || controller.signal.aborted ||
        !["UND_ERR_SOCKET","ECONNRESET","EPIPE"].includes(error.cause?.code)) throw error;
    if (discussionRead) reply = await retrieve();
  }
  if (mediaRead && (!reply || reply.status===503) && !controller.signal.aborted) {
    await reply?.body?.cancel();
    reply = await retrieve();
  }
  if (!reply || controller.signal.aborted) return;
  for (const key of ["content-type","etag","content-range","accept-ranges","x-request-id","retry-after","set-cookie","x-accel-buffering"]) {
    const value = reply.headers.get(key);
    if (value) res.setHeader(key,value);
  }
  if (reply.ok && /^(?:audio|video)\/|ndjson/.test(reply.headers.get("content-type") || "")) monitor(res,credentials(req));
  res.writeHead(reply.status);
  if (!reply.body) return res.end();
  await pipeline(Readable.fromWeb(reply.body), res);
}

async function handle(req,res) {
  res.setHeader("X-Reader-Gateway","1");
  res.setHeader("Cache-Control","private, no-store");
  res.setHeader("X-Content-Type-Options","nosniff");
  res.setHeader("Referrer-Policy","no-referrer");
  res.setHeader("Content-Security-Policy","frame-ancestors 'none'; base-uri 'none'; object-src 'none'; connect-src 'self'; form-action 'self'");
  if (req.headers.host !== new URL(origin).host || req.headers.authorization ||
      (req.headers.origin && req.headers.origin !== origin) || req.headers["sec-fetch-site"] === "cross-site" ||
      (req.method !== "GET" && req.headers.origin !== origin)) return reject(res,403,"origin_denied");
  const url = new URL(req.url,origin);
  const path = url.pathname;
  if (url.origin !== origin) return reject(res,403,"origin_denied");
  const headers = credentials(req);
  if (path.includes("/analysis")) {
    const code = (fusion || manual) ? analysisRoute(url,req.method,manual) : 404;
    if (code !== 200) return reject(res,code,"analysis_unavailable");
    if (!headers.Cookie || !headers["x-session-id"]) return reject(res,401,"platform_auth_required");
    if (req.method === "POST" && (!headers["x-csrf-token"] || !/^application\/json(?:;|$)/i.test(req.headers["content-type"] || ""))) return reject(res,403,"csrf");
    return proxy(req,res,url,headers);
  }
  if (privateRoutes.some(([verb,pattern]) => verb === req.method && pattern.test(path))) return proxy(req,res,url,headers,knowledge);
  if (routes.some(([verb,pattern]) => verb === req.method && pattern.test(path))) return proxy(req,res,url,headers);
  if ((realtime && path==="/bridge/summary/live") || ["/bridge/summary/stream","/bridge/tts/stream"].includes(path)) return bridge(req,res,path,headers);
  if (req.method !== "GET") return reject(res,405,"method_not_allowed");
  if (path === "/" && !await session(headers)) {
    res.writeHead(302,{Location:"/ui/account.html?reader=1"});
    return res.end();
  }
  let asset;
  if (path === "/") asset = desktop ? new URL("member-reader.html",pc) : new URL("index.html",root);
  else if (desktop && /^\/reader\/(?:(?:member-reader|reading|model|ui|boot|api)\.mjs|(?:member-reader|pc)\.css)$/.test(path)) asset = new URL(path.slice(8),pc);
  else if (desktop && /^\/assets\/platform-(?:wechat|xiaohongshu|x|douyin)\.svg$/.test(path)) asset = new URL(path.slice(1),pc);
  else if (path === "/marks/tang-sail.svg") asset = new URL("../design-preview/mobile-plaza/marks/tang-sail.svg",import.meta.url);
  else if (/^\/mobile\/[a-z-]+\.(mjs|css)$/.test(path)) asset = new URL(path.slice(8),root);
  if (!asset) return reject(res,404,"not_found");
  let content = await readFile(asset,"utf8");
  if (path === "/" && !desktop) content = content.replace('src="/mobile/app.mjs"', 'src="/mobile/member-session.mjs"')
    .replace('class="demo-tag">演示数据','class="demo-tag">企业内部');
  if (path === "/" && (fusion || manual)) content = markAnalysis(content,manual);
  if (path === "/" && realtime) content = markLive(content);
  const types = {html:"text/html",mjs:"text/javascript",css:"text/css",svg:"image/svg+xml"};
  res.writeHead(200,{"Content-Type":types[asset.pathname.split(".").pop()]+"; charset=utf-8"});
  res.end(content);
}

createServer((req,res) => handle(req,res).catch(error => {
  if (!res.destroyed) reject(res,error.code === "ENOENT" ? 404 : 503,"upstream_unavailable");
})).listen(port,"127.0.0.1",() => console.log("成员阅读入口 "+origin));
