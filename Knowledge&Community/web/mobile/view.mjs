import { platforms } from "./contents-api.mjs";

const marks = new Map([["wechat", "微"], ["x", "𝕏"], ["xiaohongshu", "红"], ["douyin", "抖"]]);

export function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

export function sourceMeta({ platform, author }) {
  const label = platforms.get(platform) || platform || "来源未知";
  const meta = element("span", "meta");
  const mark = marks.get(platform);
  if (mark) {
    const badge = element("span", "platform platform-mark", mark);
    badge.dataset.platform = platform;
    badge.setAttribute("aria-hidden", "true");
    meta.append(badge);
  }
  meta.append([label, author].filter(Boolean).join(" · "));
  return meta;
}

export function errorMessage(error) {
  if (error?.status === 429) {
    const after = error.retryAfter;
    const seconds = /^\d+$/.test(after ?? "") ? Number(after) : Math.ceil((Date.parse(after) - Date.now()) / 1000);
    return seconds > 0 ? `请求过于频繁，请在 ${seconds} 秒后重试。` : "请求过于频繁，请稍后重试。";
  }
  if (error?.kind === "timeout") return "请求超时，请重试。";
  return "加载失败，请重试。";
}
