// 共用的小工具：转义、图标、平台 App 图标、提示条和悬停提示。
import { platforms } from "./data.js";
export const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const paths = {
  overview: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
  sources: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  jobs: '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
  stats: '<path d="M5 20V11M12 20V4M19 20v-7"/>',
  read: '<path d="M3 5h6a3 3 0 0 1 3 3v12a2.5 2.5 0 0 0-2.5-2H3zM21 5h-6a3 3 0 0 0-3 3v12a2.5 2.5 0 0 1 2.5-2H21z"/>',
  plaza: '<path d="M4 5h16v11H10l-6 4z"/>',
  highlight: '<path d="M14.5 4.5l5 5L11 18H6v-5zM4 21h16"/>',
  bot: '<path d="M12 3.5l1.9 4.6 4.6 1.9-4.6 1.9L12 16.5l-1.9-4.6L5.5 10l4.6-1.9z"/><path d="M18.5 15l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>',
  moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
  retry: '<path d="M20 12a8 8 0 1 1-2.4-5.7"/><path d="M20 4v5h-5"/>',
  play: '<path d="M8 5.5l10 6.5-10 6.5z"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
  alert: '<path d="M12 4l9 16H3z"/><path d="M12 10v4.5M12 17.5v.01"/>',
  pause: '<path d="M9 6v12M15 6v12"/>',
  out: '<path d="M14 4h6v6M20 4l-8.5 8.5M18 14v6H4V6h6"/>',
  note: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  share: '<path d="M4 13v7h16v-7M12 3.5v12M7.5 8L12 3.5 16.5 8"/>',
  trash: '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13"/>',
  heart: '<path d="M12 19.5s-7-4.4-7-9.6A3.9 3.9 0 0 1 12 7.6a3.9 3.9 0 0 1 7 2.3c0 5.2-7 9.6-7 9.6z"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  x: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  right: '<path d="M9.5 6l6 6-6 6"/>',
  send: '<path d="M4.5 11.5L20 4.5l-5.5 15.5-3-6.5z"/>',
  book: '<path d="M6 4h12v16l-6-4-6 4z"/>',
  tool: '<path d="M14.5 5.5a4 4 0 0 0-5 5l-5.5 5.5 2 2 5.5-5.5a4 4 0 0 0 5-5l-2.2 2.2-2-2z"/>',
  version: '<path d="M6 4v16M6 8h8a4 4 0 0 1 0 8H6"/>',
  plug: '<path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0zM12 16v5"/>',
};
export const icon = (name, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${paths[name] || ""}</svg>`;

const byKey = new Map(platforms.flatMap((p) => [[p.id, p], [p.name, p]]));
// 平台 App 图标。没有官方图标文件的平台显示字标占位；status 为 true 时在右下角叠加采集状态点。
export function pfIcon(key, { size = "", status = false } = {}) {
  const p = byKey.get(key);
  if (!p) return "";
  const face = p.icon ? `<img src="${p.icon}" alt="" draggable="false">` : `<b style="--tone:${p.tone}">${esc(p.mark)}</b>`;
  return `<span class="pf-icon ${size}${p.planned ? " planned" : ""}" aria-hidden="true">${face}${status ? `<i class="pf-dot ${p.state}"></i>` : ""}</span>`;
}

let toastTimer;
export function toast(html) {
  document.querySelector(".toast")?.remove();
  const node = document.createElement("div");
  node.className = "toast";
  node.setAttribute("role", "status");
  node.innerHTML = html;
  document.body.append(node);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.remove(), 3600);
}
export const sampleToast = (what) => toast(`${esc(what)}<span style="opacity:.7">示例原型，未发送请求</span>`);

const tip = () => document.getElementById("tip");
export function bindTips(root) {
  root.addEventListener("pointerover", (e) => {
    const t = e.target.closest("[data-tip]");
    if (!t) return;
    const box = t.getBoundingClientRect();
    const node = tip();
    node.innerHTML = t.dataset.tip;
    node.hidden = false;
    node.style.left = `${box.left + box.width / 2}px`;
    node.style.top = `${box.top}px`;
  });
  root.addEventListener("pointerout", (e) => { if (e.target.closest("[data-tip]")) tip().hidden = true; });
  root.addEventListener("focusin", (e) => { const t = e.target.closest("[data-tip]"); if (t) t.dispatchEvent(new PointerEvent("pointerover", { bubbles: true })); });
  root.addEventListener("focusout", () => { tip().hidden = true; });
}

export const store = {
  get(key, fallback) { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; } },
  set(key, value) { localStorage.setItem(key, JSON.stringify(value)); },
};
