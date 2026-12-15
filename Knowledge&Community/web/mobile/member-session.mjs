// 仅由登录站点加载。先校验成员，再初始化列表、文章与播放器。
import { unifiedReader } from "./reader-route.mjs";
import { liveEnabled } from "./summary-live.mjs";
const request = window.fetch.bind(window);
const login = "/ui/account.html?reader=1";
const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("tang-auth") : null;
let active, closed = false;
function stop() {
  if (closed) return;
  closed = true;
  document.body.replaceChildren();
  location.replace(login);
}

async function check() {
  const response = await request("/v1/auth/session",{cache:"no-store",redirect:"error"});
  if (response.status === 401) return stop();
  if (!response.ok) throw new Error("身份服务暂不可用");
  const next = await response.json();
  if (active && active.session_id !== next.session_id) return stop();
  active = next;
}

async function start() {
  await check();
  if (!active || closed) return;
  const {org_id,user_id,nickname,role} = active;
  globalThis.tangMember = Object.freeze({org_id,user_id,nickname,role});
  if (channel) channel.onmessage = stop;
  window.addEventListener("pageshow",event => { if (event.persisted) location.reload(); });
  document.addEventListener("visibilitychange",() => {
    if (!document.hidden) check().catch(() => location.reload());
  });
  // 兼容既有列表、摘要抽屉与播放器的 Fetch 调用。所有站外地址原样交给浏览器。
  window.fetch = async (input,options = {}) => {
    const url = new URL(input instanceof Request ? input.url : input,location.href);
    if (url.origin !== location.origin || !/^\/(?:v[12]|bridge)\//.test(url.pathname)) return request(input,options);
    const headers = new Headers(options.headers ?? (input instanceof Request ? input.headers : undefined));
    const method = options.method || (input instanceof Request ? input.method : "GET");
    headers.set("X-Session-ID", active.session_id);
    if (method !== "GET" && method !== "HEAD") headers.set("X-CSRF-Token",active.csrf_token);
    const reply = await request(input,{...options,headers,cache:"no-store",redirect:"error"});
    if (reply.status === 401) stop();
    return reply;
  };
  if (document.documentElement.dataset.memberReader === "pc") {
    await import("/reader/member-reader.mjs");
    return;
  }
  try {
    const { createKnowledge } = await import("./knowledge.mjs");
    const style = document.createElement("link");
    style.rel = "stylesheet";
    style.href = "/mobile/knowledge.css";
    document.head.append(style);
    globalThis.privateReader = createKnowledge();
  } catch {
    // 知识服务故障时仍允许阅读、查看摘要与朗读。
    console.warn("个人知识模块暂时无法加载");
  }
  try {
    const { createCommunity } = await import("./community.mjs");
    const style = document.createElement("link");
    style.rel = "stylesheet";
    style.href = "/mobile/community.css";
    document.head.append(style);
    globalThis.community = createCommunity(globalThis.tangMember);
  } catch {
    console.warn("企业广场暂时无法加载");
  }
  try {
    const { createFollows } = await import("./follows.mjs");
    const style = document.createElement("link");
    style.rel = "stylesheet";
    style.href = "/mobile/follows.css";
    document.head.append(style);
    globalThis.follows = createFollows();
  } catch {
    // 关注模块故障时不影响阅读、广场与其他“我的”功能。
    console.warn("我的关注暂时无法加载");
  }
  await import("./app.mjs");
}

const destination = unifiedReader(location.origin, location.hash, liveEnabled());
if (destination) location.replace(destination);
else start().catch(() => {
  const retry = document.createElement("button");
  retry.textContent = "暂时无法连接服务，点击重试";
  retry.onclick = () => location.reload();
  document.body.replaceChildren(retry);
});
