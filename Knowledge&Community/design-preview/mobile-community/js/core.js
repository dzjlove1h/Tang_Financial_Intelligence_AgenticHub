// 设计预览公共层：DOM 工具（与 web/mobile/ui.mjs 同名同用法，便于后续迁移）、图标、时间、弹层、状态块、模拟接口与路由。
// 全部数据在内存里，刷新即恢复；不写 localStorage / sessionStorage / Cookie。

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

export function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  for (const child of children.flat()) if (child != null && child !== false) node.append(child);
  return node;
}

export function button(className, label, onClick, attrs = {}) {
  const node = el("button", className);
  node.type = "button";
  if (label != null) node.append(...[label].flat().filter((part) => part != null && part !== false));
  if (onClick) node.addEventListener("click", onClick);
  for (const [key, value] of Object.entries(attrs)) if (value != null) node.setAttribute(key, value);
  return node;
}

const paths = {
  back: "M15 5l-7 7 7 7", close: "M6 6l12 12M18 6L6 18", chevronDown: "M6 9l6 6 6-6", chevronRight: "M9 6l6 6-6 6",
  sun: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2.5v2m0 15v2M2.5 12h2m15 0h2M5.3 5.3l1.4 1.4m10.6 10.6 1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4",
  moon: "M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z",
  spark: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16l.7 1.8 1.8.7-1.8.7L19 21l-.7-1.8-1.8-.7 1.8-.7z",
  comment: "M20.5 11.5c0 4-3.8 7-8.5 7-1.1 0-2.1-.1-3-.5L4.5 20l1.1-4c-1.3-1.2-2.1-2.7-2.1-4.5 0-4 3.8-7 8.5-7s8.5 3 8.5 7Z",
  external: "M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5",
  alert: "M12 8v5m0 3.2v.3M10.3 3.9 2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
  refresh: "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7",
  play: "M8 5.5v13a1 1 0 0 0 1.5.86l11-6.5a1 1 0 0 0 0-1.72l-11-6.5A1 1 0 0 0 8 5.5z", pause: "M7 5h3.5v14H7zM13.5 5H17v14h-3.5z",
  search: "M11 4.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM16 16l4.5 4.5",
  bell: "M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2h-15zM10 20.5h4",
  pen: "M5 19l1-4L16 5l3 3L9 18zM14 7l3 3",
  like: "M7.5 10.5V20H4.5v-9.5zM7.5 10.5 11.3 4c1.5 0 2.4 1.2 2.1 2.6l-.7 3.4h5.4a2 2 0 0 1 2 2.4l-1.3 5.9a2 2 0 0 1-2 1.7H7.5",
  bookmark: "M7 4h10a1 1 0 0 1 1 1v15l-6-4-6 4V5a1 1 0 0 1 1-1z",
  more: "M5.5 12h.01M12 12h.01M18.5 12h.01",
  quote: "M6 7h4.5v4.5c0 3-1.6 5-4.5 6M13.5 7H18v4.5c0 3-1.6 5-4.5 6",
  forward: "M14 5l6 6-6 6M20 11H10a5.5 5.5 0 0 0-5.5 5.5V19",
  lock: "M7.5 11V8a4.5 4.5 0 0 1 9 0v3M5.5 11h13v9.5h-13z",
  people: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20a6.5 6.5 0 0 1 13 0M16 4.3a3.5 3.5 0 0 1 0 6.4M18 14.2a6.5 6.5 0 0 1 3.5 5.8",
  building: "M4 20.5h16M6 20.5V4.5h8v16M14 9.5h4v11M9 8h2M9 11.5h2M9 15h2",
  image: "M4 5h16v14H4zM4 16l4.5-4.5 3.5 3.5 2.5-2.5L20 17M15.5 9.5h.01",
  trash: "M5 7h14M10 7V4.5h4V7M7 7l1 13h8l1-13",
  plus: "M12 5v14M5 12h14", check: "M5 12.5l4.5 4.5L19 7.5",
  eye: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
  follow: "M9.5 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM3 20.5c.8-3.6 3.4-5.5 6.5-5.5s5.7 1.9 6.5 5.5M18.5 8v6M15.5 11h6",
  eyeOff: "M3.5 3.5l17 17M10.6 5.6c.5-.1.9-.1 1.4-.1 6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-2.7 3.4M6.6 6.6C3.9 8.3 2.5 12 2.5 12S6 18.5 12 18.5c1.6 0 3-.4 4.3-1.1M9.9 9.9a3 3 0 0 0 4.2 4.2",
  phone: "M8 2.5h8a1 1 0 0 1 1 1v17a1 1 0 0 1-1 1H8a1 1 0 0 1-1-1v-17a1 1 0 0 1 1-1zM11 18.5h2",
  laptop: "M5 6h14v9H5zM3 18.5h18",
  shield: "M12 3l7.5 3v5.5c0 4.5-3.2 8.2-7.5 9.5-4.3-1.3-7.5-5-7.5-9.5V6z",
  key: "M7.5 15a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM11 11.5h9.5M17.5 11.5V15M20.5 11.5v2.5",
  flag: "M5.5 21V4.5M5.5 4.5h11l-2 4 2 4h-11",
  clock: "M12 7.5V12l3 2M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17z",
  highlighter: "M14.5 4.5l5 5L11 18H6v-5zM4 21h9",
  note: "M6 3.5h9l3.5 3.5V20a.5.5 0 0 1-.5.5H6a.5.5 0 0 1-.5-.5V4a.5.5 0 0 1 .5-.5zM8.5 11h7M8.5 14.5h7M8.5 7.5h3.5",
  folder: "M3.5 6.5a1 1 0 0 1 1-1h5l2 2h8a1 1 0 0 1 1 1V18a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1z",
  sliders: "M4 7h9M17 7h3M15 5v4M4 17h3M11 17h9M9 15v4",
  logout: "M14 4h4a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4M10 8l-4 4 4 4M6 12h10",
  list: "M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01",
  link: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
  archive: "M4 5h16v4H4zM5.5 9v10h13V9M10 13h4",
  copy: "M8.5 8.5h11v11h-11zM15.5 8.5v-4h-11v11h4",
  headphones: "M4 15v-3a8 8 0 0 1 16 0v3M4 14h3.5v6H5.5A1.5 1.5 0 0 1 4 18.5zM20 14h-3.5v6h2a1.5 1.5 0 0 0 1.5-1.5z",
  text: "M4 7V5h16v2M12 5v14M9 19h6",
  inbox: "M4 13.5l2.5-8h11l2.5 8V19a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1zM4 13.5h5l1 2h4l1-2h5",
  info: "M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17zM12 11v5.5M12 7.8v.2",
};

export function icon(name, className) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  if (className) svg.setAttribute("class", className);
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", paths[name] || paths.alert);
  svg.append(path);
  if (["play", "pause"].includes(name)) svg.style.fill = "currentColor";
  if (name === "more") svg.style.strokeWidth = "3";
  return svg;
}

const glyphs = {
  wechat: "M9.2 3.5C4.9 3.5 1.5 6.3 1.5 9.8c0 2 1.1 3.7 2.8 4.9l-.7 2.2 2.6-1.4c.9.3 1.9.4 3 .4h.6a5.4 5.4 0 0 1-.2-1.5c0-3.4 3.2-6.1 7.2-6.1h.6C16.6 5.4 13.2 3.5 9.2 3.5zm7.6 6.2c-3.4 0-6.1 2.3-6.1 5.1s2.7 5.1 6.1 5.1c.8 0 1.6-.1 2.3-.4l2.1 1.1-.6-1.8c1.4-.9 2.3-2.4 2.3-4 0-2.8-2.7-5.1-6.1-5.1z",
  x: "M17.8 3h3.1l-6.8 7.8L22 21h-6.2l-4.9-6.4L5.3 21H2.2l7.3-8.3L1.9 3h6.4l4.4 5.8zm-1.1 16.2h1.7L7.4 4.7H5.6z",
  douyin: "M16.6 2.5h-3.4v13.1a2.9 2.9 0 1 1-2-2.8V9.3a6.3 6.3 0 1 0 5.4 6.3V9a8 8 0 0 0 4.7 1.5V7.1a4.7 4.7 0 0 1-4.7-4.6z",
};
export const platforms = new Map([["wechat", "公众号"], ["x", "X"], ["xiaohongshu", "小红书"], ["douyin", "抖音"]]);
export function platformBadge(platform) {
  const badge = el("span", "pf");
  badge.dataset.p = platform || "demo";
  badge.setAttribute("aria-hidden", "true");
  if (glyphs[platform]) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", glyphs[platform]);
    svg.append(path);
    badge.append(svg);
  } else badge.textContent = platform === "xiaohongshu" ? "红" : "示";
  return badge;
}

// ── 时间：一律按北京时间显示 ──
const tz = "Asia/Shanghai";
const keyFmt = new Intl.DateTimeFormat("sv-SE", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" });
const hm = new Intl.DateTimeFormat("zh-CN", { timeZone: tz, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const md = new Intl.DateTimeFormat("zh-CN", { timeZone: tz, month: "long", day: "numeric" });
const wk = new Intl.DateTimeFormat("zh-CN", { timeZone: tz, weekday: "short" });
export const dayKey = (t) => keyFmt.format(t);
export function dayLabel(t, now = Date.now()) {
  const key = dayKey(t);
  if (key === dayKey(now)) return { name: "今天", sub: `${md.format(t)} ${wk.format(t)}` };
  if (key === dayKey(now - 864e5)) return { name: "昨天", sub: `${md.format(t)} ${wk.format(t)}` };
  return { name: md.format(t), sub: wk.format(t) };
}
export function when(t, now = Date.now()) {
  const gap = now - t;
  if (gap < 60e3) return "刚刚";
  if (gap < 3600e3) return `${Math.floor(gap / 60e3)} 分钟前`;
  const key = dayKey(t);
  if (key === dayKey(now)) return hm.format(t);
  if (key === dayKey(now - 864e5)) return `昨天 ${hm.format(t)}`;
  return `${md.format(t)} ${hm.format(t)}`;
}
// 内容署名行一律显示绝对时间（与正式信息流一致）：今天 HH:mm、昨天 HH:mm、更早 M月D日 HH:mm。
export function stamp(t, now = Date.now()) {
  const key = dayKey(t);
  if (key === dayKey(now)) return hm.format(t);
  if (key === dayKey(now - 864e5)) return `昨天 ${hm.format(t)}`;
  return `${md.format(t)} ${hm.format(t)}`;
}
// 信息流条目下方的“发布多久”，与正式版 publicationAge 同一规则：分钟、小时、天。
export function age(t, now = Date.now()) {
  const gap = now - t;
  if (gap < 0) return "";
  const [unit, name] = gap < 3600e3 ? [60e3, "分钟"] : gap < 864e5 ? [3600e3, "小时"] : [864e5, "天"];
  const n = Math.floor(gap / unit);
  return n ? `${n} ${name}前` : "刚刚";
}
export const clock = (t) => hm.format(t);
export const monthDay = (t) => md.format(t);

// ── 头像：没有头像地址时用昵称首字，底色按人固定 ──
export function avatar(person, size = "") {
  const node = el("span", `av ${size} t${person?.tone ?? 0}`.trim(), Array.from(person?.name || "?")[0]);
  node.setAttribute("aria-hidden", "true");
  return node;
}

// ── 提示条、状态块、骨架 ──
const toastNode = () => $("#toast");
let toastTimer;
export function toast(message, action) {
  const node = toastNode();
  node.replaceChildren(el("span", null, message));
  if (action) node.append(button("toast-act", action.label, () => { node.classList.remove("show"); action.run(); }));
  node.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove("show"), action ? 5200 : 2600);
}

export function stateBlock({ title, text, action, onAction, tone }) {
  const box = el("div", `state${tone ? " " + tone : ""}`);
  if (tone === "error" || tone === "denied") box.append(el("span", "state-icon", icon(tone === "denied" ? "lock" : "alert")));
  box.append(el("strong", null, title));
  if (text) box.append(el("p", null, text));
  if (action) box.append(button("btn small ghost", action, onAction));
  return box;
}
export function skeleton(rows = 4) {
  const box = el("div", "sk-list");
  box.setAttribute("aria-busy", "true");
  box.setAttribute("aria-label", "正在加载");
  for (let i = 0; i < rows; i += 1) box.append(el("div", "skeleton", el("i", null), el("i", null), el("i", "short")));
  return box;
}
export function banner(tone, text, action) {
  const node = el("div", `banner ${tone}`, icon(tone === "private" ? "lock" : tone === "ok" ? "check" : tone === "info" ? "info" : "alert"), el("span", null, text));
  if (action) node.append(button("banner-act", action.label, action.run));
  node.setAttribute("role", tone === "danger" ? "alert" : "status");
  return node;
}

// ── 底部弹层：沿用正式版 .sheet 外观；返回关闭函数 ──
export function sheet({ title, body, foot, className = "", onClose, label }) {
  const node = el("dialog", `sheet ${className}`.trim());
  node.setAttribute("aria-label", label || title || "操作");
  const close = () => { if (node.open) node.close(); };
  const head = el("header", "sheet-head", el("h2", null, title || ""), button("icon-btn", icon("close"), close, { "aria-label": "关闭" }));
  node.append(el("div", "grabber"), head, el("div", "sheet-body", body));
  if (foot) node.append(el("div", "sheet-foot", foot));
  node.addEventListener("close", () => { node.remove(); onClose?.(); });
  node.addEventListener("click", (event) => { if (event.target === node) close(); });
  document.body.append(node);
  node.showModal();
  return { node, close };
}

export function confirmSheet({ title, text, ok = "确定", danger = false, cancel = "取消", extra }) {
  return new Promise((resolve) => {
    let answer = false;
    const okBtn = button(`btn ${danger ? "danger" : "primary"}`, ok, () => { answer = true; handle.close(); });
    const handle = sheet({
      title, className: "confirm", body: el("div", null, el("p", "confirm-text", text), extra || null),
      foot: [button("btn ghost", cancel, () => handle.close()), okBtn], onClose: () => resolve(answer),
    });
  });
}

// ── 模拟接口：所有读写都经过这里，评审台可切换加载 / 空 / 异常 / 无权限 / 登录失效 / 下一次提交失败 ──
export const preview = { state: "normal", failNext: false };
export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// main=true 表示页面主数据，只有它受「页面状态」影响。
export async function read(produce, { main = false, delay = 320 } = {}) {
  if (main && preview.state === "loading") return new Promise(() => {});
  await wait(delay);
  if (main && preview.state === "error") throw new ApiError(503, "服务暂时不可用");
  if (main && preview.state === "denied") throw new ApiError(403, "没有权限");
  if (preview.state === "expired") { document.dispatchEvent(new Event("session-expired")); throw new ApiError(401, "登录已失效"); }
  const value = produce();
  return main && preview.state === "empty" ? emptyOf(value) : value;
}
function emptyOf(value) {
  if (Array.isArray(value)) return [];
  if (value && typeof value === "object") return { ...value, empty: true, items: [] };
  return value;
}
export async function write(apply, { delay = 520 } = {}) {
  await wait(delay);
  if (preview.state === "expired") { document.dispatchEvent(new Event("session-expired")); throw new ApiError(401, "登录已失效"); }
  if (preview.failNext) { preview.failNext = false; parent?.postMessage({ type: "fail-consumed" }, "*"); throw new ApiError(0, "网络中断"); }
  return apply();
}
// 写操作统一提示：名字问题和恢复办法。
export function failText(error, verb = "操作") {
  if (error.status === 0) return `${verb}没有完成：网络中断，内容已保留，可以重试`;
  if (error.status === 401) return "登录已失效，请重新登录";
  if (error.status === 403) return `${verb}没有完成：你没有这项权限`;
  if (error.status === 409) return `${verb}没有完成：内容已被修改，请刷新后再试`;
  if (error.status === 412) return "内容已在其他设备修改，已载入最新版本，请核对后再保存";
  if (error.status === 429) return "操作太频繁，请稍后再试";
  return `${verb}没有完成，请稍后重试`;
}

// 防重复提交：按钮进入提交中，结束后恢复。
export async function busy(node, run, label = "提交中…") {
  if (node.dataset.busy) return;
  node.dataset.busy = "1";
  const text = node.textContent;
  node.disabled = true;
  node.setAttribute("aria-busy", "true");
  if (label) node.textContent = label;
  try { return await run(); }
  // 运行期间按钮文字被改成下一步（例如「确认发布」）时保留新文字，否则恢复原文字。
  finally { delete node.dataset.busy; node.disabled = false; node.removeAttribute("aria-busy"); if (label && node.textContent === label) node.textContent = text; }
}

// ── 路由 ──
const routes = [];
export function route(pattern, build, options = {}) {
  const keys = [];
  const regex = new RegExp("^" + pattern.replace(/:(\w+)/g, (_, key) => { keys.push(key); return "([^/]+)"; }) + "$");
  routes.push({ pattern, regex, keys, build, ...options });
}
export function match(hash) {
  const [path, query = ""] = (hash.replace(/^#/, "") || "/").split("?");
  for (const entry of routes) {
    const hit = path.match(entry.regex);
    if (hit) return { entry, path, params: Object.fromEntries(entry.keys.map((key, i) => [key, decodeURIComponent(hit[i + 1])])), query: new URLSearchParams(query) };
  }
  return null;
}
let depth = 0;
export function go(path) { depth += 1; location.hash = path; }
export function replace(path) { history.replaceState(null, "", "#" + path); window.dispatchEvent(new HashChangeEvent("hashchange")); }
export function back(fallback = "/") { if (depth > 0) { depth -= 1; history.back(); } else replace(fallback); }

// 二级页顶栏：返回 + 标题 + 右侧操作。
export function topbar(title, { fallback = "/", actions = [], onBack, sample = true } = {}) {
  const bar = el("header", "topbar sub-top",
    button("icon-btn", icon("back"), onBack || (() => back(fallback)), { "aria-label": "返回" }),
    el("h1", "tb-title", title), sample ? sampleTag() : null, ...actions);
  return bar;
}

export function sampleTag() { return el("span", "demo-tag", "示例数据"); }
// 设计标注：这一处依赖尚未提供的接口（编号见 08-API对接清单 第 4 节）。只出现在设计预览里。
export function gapTag(id, text) { return el("span", "gap-tag", `接口缺口 ${id} · ${text}`); }

// 一级页刊头：品牌字样 + 页面自己的按钮 + 主题切换（与正式版一致，每个一级页都有）。
export function mast(...extra) {
  const dark = document.documentElement.dataset.theme === "dark";
  const toggle = button("icon-btn theme-toggle", icon(dark ? "sun" : "moon"), null, { "aria-label": dark ? "切换为浅色" : "切换为暗灰" });
  const mark = el("span", "brand-mark");
  mark.setAttribute("aria-hidden", "true");
  return el("header", "mast", el("span", "wordmark", mark, "领宽科技"), ...extra, toggle);
}
