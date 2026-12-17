// 共用的界面小件：转义、图标、平台 App 图标、提示条、确认框、悬停提示、采集带与阶段耗时。
import { platformOf, duration, stagesOf } from "./model.mjs";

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
  plus: '<path d="M12 5v14M5 12h14"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
  alert: '<path d="M12 4l9 16H3z"/><path d="M12 10v4.5M12 17.5v.01"/>',
  pause: '<path d="M9 6v12M15 6v12"/>',
  out: '<path d="M14 4h6v6M20 4l-8.5 8.5M18 14v6H4V6h6"/>',
  share: '<path d="M4 13v7h16v-7M12 3.5v12M7.5 8L12 3.5 16.5 8"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  x: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  right: '<path d="M9.5 6l6 6-6 6"/>',
  left: '<path d="M14.5 6l-6 6 6 6"/>',
  send: '<path d="M4.5 11.5L20 4.5l-5.5 15.5-3-6.5z"/>',
  tool: '<path d="M14.5 5.5a4 4 0 0 0-5 5l-5.5 5.5 2 2 5.5-5.5a4 4 0 0 0 5-5l-2.2 2.2-2-2z"/>',
  version: '<path d="M6 4v16M6 8h8a4 4 0 0 1 0 8H6"/>',
  plug: '<path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0zM12 16v5"/>',
  image: '<rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M3.5 16l5-5 4 4 3-3 5 5"/>',
};
export const icon = (name, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${paths[name] || ""}</svg>`;

// 平台 App 图标。没有官方图标文件的平台显示字标占位；dot 为状态色调时在右下角叠加状态点。
export function pfIcon(id, { size = "", dot = "" } = {}) {
  const p = platformOf(id);
  const face = p.icon ? `<img src="${p.icon}" alt="" draggable="false">` : `<b style="--tone:${p.tone}">${esc(p.mark)}</b>`;
  return `<span class="pf-icon ${size}${p.planned ? " planned" : ""}" aria-hidden="true">${face}${dot ? `<i class="pf-dot ${dot}"></i>` : ""}</span>`;
}

let toastTimer;
export function toast(html, { tone = "" } = {}) {
  document.querySelector(".toast")?.remove();
  const node = document.createElement("div");
  node.className = `toast ${tone}`;
  node.setAttribute("role", tone === "bad" ? "alert" : "status");
  node.innerHTML = html;
  document.body.append(node);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.remove(), tone === "bad" ? 6000 : 3600);
}

// 确认框：真实写操作前必须经过这里。返回 true 表示用户确认。
export function confirmAction({ title, body, confirm = "确认", cancel = "取消", danger = false }) {
  const dialog = document.getElementById("dialog");
  dialog.innerHTML = `<form method="dialog" class="dlg">
      <h2>${esc(title)}</h2><div class="dlg-body">${body}</div>
      <div class="actions"><button class="btn" value="cancel" autofocus>${esc(cancel)}</button><button class="btn primary${danger ? " danger" : ""}" value="ok">${esc(confirm)}</button></div>
    </form>`;
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
    dialog.returnValue = "";
    dialog.showModal();
  });
}

export function errorText(error) {
  if (!error) return "出错了";
  if (error.status === 0) return error.kind === "timeout" ? "中台响应超时" : "连不上数据中台";
  if (error.status === 401) return "中台要求登录：请配置成员令牌或打开本机开发模式";
  if (error.status === 403) return error.code === "same_origin_required" ? "只能从运营台页面发起操作" : "没有权限：这项操作需要管理员";
  // 运营台服务（serve-pc.mjs）白名单之外的路径：它自己回 404 not_found，不带中台的请求 ID。
  // 多半是服务启动后代码更新过、进程还是旧版本，和账号权限无关；中台的 404 都带请求 ID。
  if (error.status === 404 && error.code === "not_found" && !error.requestId) return "运营台服务还是旧版本，没放行这个接口：重启 scripts/serve-pc.mjs 后再试";
  if (error.status === 404) return "找不到，或你没有权限查看";
  if (error.code === "collector_runtime_missing") return "找不到中台的 Python 环境（Data_Platform/.venv）";
  if (error.status === 409) return "状态已变化，刷新后再试";
  if (error.status === 422) return "参数不符合中台要求";
  if (error.status === 502) return "连不上数据中台";
  return `中台返回错误（${error.status}）`;
}
export const errorBlock = (error, { retry = true } = {}) => `<div class="empty error"><b>${esc(errorText(error))}</b>
  ${error?.requestId ? `<small>请求 ID ${esc(error.requestId)}</small>` : ""}${retry ? '<button class="btn small" data-act="reload">重新加载</button>' : ""}</div>`;
export const loading = (rows = 5) => `<div class="skeleton" aria-busy="true" aria-label="正在加载">${'<i></i>'.repeat(rows)}</div>`;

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

// ── 24 小时采集带 ──
const BAND_WORD = { s: "成功", f: "失败", q: "进行中", p: "平台关闭", n: "没有任务" };
export function band({ cells, startHour, failed }, name) {
  const hours = cells.length;
  return `<div class="band" role="img" aria-label="${esc(name)}过去 ${hours} 小时：失败 ${failed} 个小时">${cells.map((c, i) =>
    `<i class="${c === "s" ? "" : c}" data-tip="<b>${String((startHour + i) % 24).padStart(2, "0")}:00</b> ${BAND_WORD[c]}"></i>`).join("")}<span class="now" style="left:calc(100% - 1px)"></span></div>`;
}
export function bandAxis(startHour) {
  const marks = [0, 6, 12, 18, 24].map((o) => String((startHour + o) % 24).padStart(2, "0"));
  return `<div class="band-axis">${marks.map((m) => `<span>${m}</span>`).join("")}</div>`;
}
export const bandLegend = `<div class="legend"><span class="k"><span class="sw" style="background:var(--tick-ok);height:6px"></span>成功</span>
  <span class="k"><span class="sw" style="background:var(--danger)"></span>失败</span>
  <span class="k"><span class="sw" style="box-shadow:inset 0 0 0 1px var(--tick-q)"></span>进行中</span>
  <span class="k"><span class="sw" style="background:repeating-linear-gradient(135deg,var(--hatch) 0 2px,transparent 2px 5px)"></span>平台关闭</span>
  <span class="k"><span class="sw" style="background:var(--ink);width:1.5px"></span>现在</span></div>`;

// ── 阶段耗时 ──
export function stages(durations, { failedStage } = {}) {
  const list = stagesOf(durations);
  if (!list.length) return '<p class="hint">这次尝试没有记录阶段耗时</p>';
  const max = Math.max(...list.map((s) => s.ms), 1);
  return `<div class="stages">${list.map((s) => `<div class="stage"><span>${esc(s.label)}</span><span class="track"><i class="${s.stage === failedStage ? "f" : ""}" style="width:${Math.max(4, (s.ms / max) * 100)}%"></i></span><span>${duration(s.ms)}</span></div>`).join("")}</div>`;
}
