// 跨模块共用：图标、平台标识、署名行、内容条目、加载/空/错误反馈、底部抽屉、轻提示。
import { coverLabel, mediaFacts, stripPostUrls } from "./reader-model.mjs";
export const platforms = new Map([
  ["wechat", "公众号"], ["x", "X"], ["xiaohongshu", "小红书"], ["douyin", "抖音"],
]);

export function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  for (const child of children) if (child != null && child !== false) node.append(child);
  return node;
}

// sourceUrl 已在数据层校验。原生链接支持长按复制和在新标签页打开。
export function sourceLink(item, className, ...children) {
  if (!item?.sourceUrl) return null;
  const link = el("a", className, ...children);
  link.href = item.sourceUrl;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

export function button(className, label, onClick, attrs = {}) {
  const node = el("button", className);
  node.type = "button";
  if (typeof label === "string") node.textContent = label; else if (label) node.append(...[label].flat());
  if (onClick) node.addEventListener("click", onClick);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

const paths = {
  back: "M15 5l-7 7 7 7",
  close: "M6 6l12 12M18 6L6 18",
  chevronDown: "M6 9l6 6 6-6",
  chevronRight: "M9 6l6 6-6 6",
  sun: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2.5v2m0 15v2M2.5 12h2m15 0h2M5.3 5.3l1.4 1.4m10.6 10.6 1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4",
  moon: "M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z",
  spark: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16l.7 1.8 1.8.7-1.8.7L19 21l-.7-1.8-1.8-.7 1.8-.7z",
  headphones: "M4 15v-3a8 8 0 0 1 16 0v3M4 14h3.5v6H5.5A1.5 1.5 0 0 1 4 18.5zM20 14h-3.5v6h2a1.5 1.5 0 0 0 1.5-1.5z",
  comment: "M20.5 11.5c0 4-3.8 7-8.5 7-1.1 0-2.1-.1-3-.5L4.5 20l1.1-4c-1.3-1.2-2.1-2.7-2.1-4.5 0-4 3.8-7 8.5-7s8.5 3 8.5 7Z",
  external: "M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5",
  play: "M8 5.5v13a1 1 0 0 0 1.5.86l11-6.5a1 1 0 0 0 0-1.72l-11-6.5A1 1 0 0 0 8 5.5z",
  pause: "M7 5h3.5v14H7zM13.5 5H17v14h-3.5z",
  prev: "M6 5v14M19 5.8v12.4a.8.8 0 0 1-1.2.7L9 12.7a.8.8 0 0 1 0-1.4l8.8-6.2a.8.8 0 0 1 1.2.7z",
  next: "M18 5v14M5 5.8v12.4a.8.8 0 0 0 1.2.7l8.8-6.2a.8.8 0 0 0 0-1.4L6.2 5.1A.8.8 0 0 0 5 5.8z",
  back15: "M4.5 12a7.5 7.5 0 1 0 2.2-5.3M4 4v4h4",
  fwd15: "M19.5 12a7.5 7.5 0 1 1-2.2-5.3M20 4v4h-4",
  doc: "M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10A.5.5 0 0 1 6 20V4a.5.5 0 0 1 .5-.5zM9 12h6M9 15.5h6M9 8.5h3",
  alert: "M12 8v5m0 3.2v.3M10.3 3.9 2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
  refresh: "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7",
  text: "M4 7V5h16v2M12 5v14M9 19h6",
};

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", paths[name]);
  svg.append(path);
  if (["play", "pause", "prev", "next"].includes(name)) svg.style.fill = "currentColor";
  return svg;
}

const glyphs = {
  wechat: "M9.2 3.5C4.9 3.5 1.5 6.3 1.5 9.8c0 2 1.1 3.7 2.8 4.9l-.7 2.2 2.6-1.4c.9.3 1.9.4 3 .4h.6a5.4 5.4 0 0 1-.2-1.5c0-3.4 3.2-6.1 7.2-6.1h.6C16.6 5.4 13.2 3.5 9.2 3.5zm7.6 6.2c-3.4 0-6.1 2.3-6.1 5.1s2.7 5.1 6.1 5.1c.8 0 1.6-.1 2.3-.4l2.1 1.1-.6-1.8c1.4-.9 2.3-2.4 2.3-4 0-2.8-2.7-5.1-6.1-5.1z",
  x: "M17.8 3h3.1l-6.8 7.8L22 21h-6.2l-4.9-6.4L5.3 21H2.2l7.3-8.3L1.9 3h6.4l4.4 5.8zm-1.1 16.2h1.7L7.4 4.7H5.6z",
  douyin: "M16.6 2.5h-3.4v13.1a2.9 2.9 0 1 1-2-2.8V9.3a6.3 6.3 0 1 0 5.4 6.3V9a8 8 0 0 0 4.7 1.5V7.1a4.7 4.7 0 0 1-4.7-4.6z",
};

export function platformBadge(platform, large = false) {
  const badge = el("span", large ? "pf lg" : "pf");
  badge.dataset.p = platform || "demo";
  badge.setAttribute("aria-hidden", "true");
  if (glyphs[platform]) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", glyphs[platform]);
    svg.append(path);
    badge.append(svg);
  } else {
    badge.textContent = platform === "xiaohongshu" ? "红" : "演";
  }
  return badge;
}

const tz = "Asia/Shanghai";
const dayKeyFmt = new Intl.DateTimeFormat("sv-SE", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" });
const hm = new Intl.DateTimeFormat("zh-CN", { timeZone: tz, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const md = new Intl.DateTimeFormat("zh-CN", { timeZone: tz, month: "long", day: "numeric" });
const ymd = new Intl.DateTimeFormat("zh-CN", { timeZone: tz, year: "numeric", month: "long", day: "numeric" });
const wk = new Intl.DateTimeFormat("zh-CN", { timeZone: tz, weekday: "short" });
const ym = new Intl.DateTimeFormat("zh-CN", { timeZone: tz, year: "numeric", month: "long" });
const yy = new Intl.DateTimeFormat("zh-CN", { timeZone: tz, year: "numeric" });
// 发布时间只精确到月或年时，按该精度展示。
const coarse = (item, date) => (item.precision === "year" ? yy.format(date) : item.precision === "month" ? ym.format(date) : null);

export const dayKey = (date) => dayKeyFmt.format(date);
export function dayLabel(date, now = Date.now()) {
  const today = dayKey(now);
  const yesterday = dayKey(now - 864e5);
  const key = dayKey(date);
  const name = key === today ? "今天" : key === yesterday ? "昨天" : md.format(date);
  return { name, sub: key === today || key === yesterday ? `${md.format(date)} ${wk.format(date)}` : wk.format(date) };
}

// 按实际经过的时间计算，跨午夜也不提前算成一天。next 是下一次文案变化的时刻。
export function publicationAge(publishedAt, now = Date.now()) {
  const start = Date.parse(publishedAt);
  if (!Number.isFinite(start)) return { label: "", next: Infinity };
  const elapsed = now - start;
  if (elapsed < 0) return { label: "", next: start };
  const [unit, name] = elapsed < 3_600_000 ? [60_000, "分钟"]
    : elapsed < 86_400_000 ? [3_600_000, "小时"] : [86_400_000, "天"];
  const count = Math.floor(elapsed / unit);
  return { label: count ? `${count} ${name}前` : "刚刚", next: start + (count + 1) * unit };
}

// 紧凑的播放队列保留最近一小时的相对时间，信息流署名行始终显示绝对时间。
export function shortTime(item, { relative = true } = {}) {
  const date = new Date(item.displayTime);
  if (Number.isNaN(date.getTime())) return "";
  if (coarse(item, date)) return coarse(item, date);
  if (item.dateOnly) return md.format(date);
  if (relative) {
    const now = Date.now();
    if (date <= now && now - date < 3_600_000) return publicationAge(item.displayTime, now).label;
  }
  return hm.format(date);
}
export function fullTime(item) {
  const date = new Date(item.displayTime);
  if (Number.isNaN(date.getTime())) return "";
  if (coarse(item, date)) return coarse(item, date);
  return item.dateOnly ? ymd.format(date) : `${ymd.format(date)} ${hm.format(date)}`;
}

export function byline(item, { time = shortTime(item), showPlatform = true } = {}) {
  const row = el("div", "byline", platformBadge(item.platform));
  row.append(el("b", null, item.author || platforms.get(item.platform) || "来源未知"));
  if (showPlatform && item.author) row.append(el("span", "dot", "·"), el("span", null, platforms.get(item.platform) || ""));
  if (time) {
    const stamp = el("time", null, time);
    if (item.displayTime) stamp.dateTime = item.displayTime;
    row.append(stamp);
  }
  return row;
}

export function displayTitle(item) {
  return stripPostUrls(item.title || "") || stripPostUrls(item.preview || "").slice(0, 60) || `${platforms.get(item.platform) || ""}内容`;
}

// 内容条目：署名 → 标题 → 一段正文预览 → 距发布时长与媒体。
// 有封面时右侧放缩略图：先读 thumbnail_url，失败再试一次原图，仍失败就回到无图排版。
export function contentItem(item, onOpen, { compact = false } = {}) {
  const row = button("item", null, () => onOpen(item, row));
  row.dataset.id = item.id;
  const title = el("h3", null, displayTitle(item));
  row.append(byline(item, { time: shortTime(item, { relative: compact }) }));
  if (compact) { row.append(title); return row; }
  const main = el("div", "item-main");
  const words = el("div", "item-text", title);
  const body = stripPostUrls(item.preview || "");
  if (body && item.title?.trim() && body !== title.textContent) words.append(el("p", null, body));
  main.append(words);
  const facts = mediaFacts(item);
  const status = item.contentStatus === "missing" ? "暂无正文" : item.contentStatus === "unavailable" ? "媒体处理中" : null;
  if (item.publishedAt || facts.length || status) {
    const meta = el("div", "item-meta");
    if (item.publishedAt) {
      const age = el("time", "item-age");
      age.dateTime = item.publishedAt;
      age.setAttribute("aria-live", "off");
      meta.append(age);
    }
    for (const fact of facts) meta.append(el("span", null, fact));
    if (status) meta.append(el("span", "flag", status));
    words.append(meta);
  }
  if (item.cover) {
    const thumb = coverThumb(item, () => { thumb.remove(); row.classList.remove("has-cover"); });
    main.append(thumb);
    row.classList.add("has-cover");
  }
  row.append(main);
  return row;
}

function coverThumb(item, onGiveUp) {
  const { cover } = item;
  const box = el("span", "thumb");
  box.dataset.source = cover.source;
  const image = el("img");
  image.alt = coverLabel[cover.source] || "配图";
  image.loading = "lazy";
  image.decoding = "async";
  image.width = 120;
  image.height = 80;
  const sources = [cover.thumb, cover.url].filter(Boolean);
  let attempt = 0;
  image.addEventListener("error", () => {
    attempt += 1;
    if (attempt < sources.length) image.src = sources[attempt];
    else onGiveUp();
  });
  image.src = sources[0];
  box.append(image);
  if (cover.source === "video_poster") box.append(el("i", "badge play", icon("play")));
  else if (cover.source === "gallery" && item.imageCount > 1) box.append(el("i", "badge", `${item.imageCount} 图`));
  return box;
}

export function skeleton(rows = 4) {
  const box = el("div");
  box.setAttribute("aria-hidden", "true");
  for (let index = 0; index < rows; index++) {
    const block = el("div", "skeleton");
    for (const width of ["32%", "92%", index % 2 ? "64%" : "78%"]) {
      const line = el("i");
      line.style.width = width;
      block.append(line);
    }
    box.append(block);
  }
  return box;
}

export function stateBlock({ title, text, action, onAction, inline = false, busy = false }) {
  const box = el("div", inline ? "state inline" : "state");
  box.setAttribute("role", "status");
  if (busy) box.append(el("span", "spinner"));
  if (title) box.append(el("strong", null, title));
  if (text) box.append(el("span", null, text));
  if (action) box.append(button("btn small ghost", action, onAction));
  return box;
}

export function errorText(error) {
  if (error?.status === 401) return "访问凭据已失效，请刷新页面后重试";
  if (error?.status === 429) return "请求太频繁，请稍后再试";
  if (error?.kind === "timeout") return "网络超时，请重试";
  if (error?.status === 0) return "网络不可用，请检查连接后重试";
  if ([403, 404].includes(error?.status)) return "这篇内容暂不可访问";
  return "加载失败，请重试";
}

let toastTimer;
export function toast(message) {
  const node = document.querySelector("#toast");
  node.textContent = message;
  node.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove("show"), 2200);
}

// 底部抽屉：点遮罩或下滑把手关闭。
export function sheet(dialog, { onClose } = {}) {
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => onClose?.());
  let startY = null;
  dialog.addEventListener("touchstart", (event) => {
    if (event.target.closest(".grabber, .sheet-head")) startY = event.touches[0].clientY;
  }, { passive: true });
  dialog.addEventListener("touchend", (event) => {
    if (startY != null && event.changedTouches[0].clientY - startY > 60) dialog.close();
    startY = null;
  });
  return {
    open() { if (!dialog.open) dialog.showModal(); },
    close() { if (dialog.open) dialog.close(); },
    get isOpen() { return dialog.open; },
  };
}
