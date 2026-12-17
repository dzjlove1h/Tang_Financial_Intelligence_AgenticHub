// 外壳与路由：左侧栏、页面切换、主题、全局的重新加载按钮。
import { PLATFORMS } from "./model.mjs";
import { invalidate } from "./api.mjs";
import { esc, icon, pfIcon, bindTips } from "./ui.mjs";
import { overview, sourcesPage, jobsPage, statsPage, railStatus, resetJobs } from "./ops.mjs";
import { readingList, reader, reading } from "./reading.mjs";
import { highlightsPage, plazaPage, botPage } from "./pending.mjs";

const rail = document.getElementById("rail");
const view = document.getElementById("view");
const NAV = [
  { group: "运营", items: [["overview", "采集总览", "overview", true], ["sources", "来源管理", "sources"], ["jobs", "任务记录", "jobs"], ["stats", "内容统计", "stats"]] },
  { group: "内容", items: [["reading", "阅读", "read"], ["plaza", "广场", "plaza"], ["highlights", "观点池", "highlight"]] },
];
let status = null;

function renderRail(page, params) {
  const link = ([id, label, ic, counted]) => {
    const on = page === id || (id === "reading" && page === "read");
    const count = counted && status?.failing ? `<span class="count">${status.failing}</span>` : ["plaza", "highlights"].includes(id) ? '<span class="count quiet">待开放</span>' : "";
    return `<a class="nav${on ? " on" : ""}" href="#/${id}" title="${label}"${on ? ' aria-current="page"' : ""}>${icon(ic)}<span class="nav-label">${label}</span>${count}</a>`;
  };
  const platformLinks = PLATFORMS.map((p) => {
    const on = page === "sources" && params.get("platform") === p.id;
    const s = status?.platforms.get(p.id);
    // 快讯平台按实际运行状态点灯：异常红、运行中绿、其余灰。
    const fs = p.flash ? s?.flashStatus : null;
    const dot = p.planned ? "" : !s ? "" : fs ? (fs.tone === "bad" ? "bad" : fs.tone === "ok" ? "" : "off") : s.failing ? "bad" : s.enabled ? "" : "off";
    const count = p.planned ? '<span class="count quiet">待接入</span>' : fs ? (fs.tone === "ok" ? "" : `<span class="count${fs.tone === "bad" ? "" : " quiet"}">${esc(fs.short ?? fs.text)}</span>`)
      : s?.failing ? `<span class="count">${s.failing}</span>` : s && !s.enabled ? '<span class="count quiet">已关闭</span>' : "";
    const word = p.planned ? "待接入" : !s ? "" : fs ? fs.text : s.failing ? `${s.failing} 个来源失败` : s.enabled ? "开着" : "平台开关关闭";
    return `<a class="nav${on ? " on" : ""}" href="#/sources?platform=${p.id}" title="${esc(p.name)}${word ? `：${word}` : ""}">${pfIcon(p.id, { dot: p.planned ? "" : dot || "ok" })}<span class="nav-label">${esc(p.name)}</span>${count}</a>`;
  }).join("");
  const dark = document.documentElement.dataset.theme === "dark";
  rail.innerHTML = `
    <div class="brand"><i class="brand-mark" aria-hidden="true"></i><div class="brand-text"><b>领宽科技</b><span>信息广场 · 运营台</span></div></div>
    <div class="rail-scroll">
      ${NAV.map((g) => `<nav class="nav-group" aria-label="${g.group}"><div class="nav-title">${g.group}</div>${g.items.map(link).join("")}</nav>`).join("")}
      <nav class="nav-group" aria-label="平台"><div class="nav-title">平台</div>${platformLinks}</nav>
    </div>
    <nav class="nav-group rail-pin" aria-label="Tang-Bot"><a class="nav bot${page === "bot" ? " on" : ""}" href="#/bot" title="Tang-Bot">${icon("bot")}<span class="nav-label">Tang-Bot</span></a></nav>
    <div class="rail-foot"><span class="who" title="未配置成员令牌时，使用中台本机开发模式指定的成员">中台本机开发身份</span>
      <button class="icon-btn" id="theme" aria-label="${dark ? "切换到浅色" : "切换到深色"}" title="${dark ? "浅色" : "深色"}">${icon(dark ? "sun" : "moon")}</button></div>`;
  rail.querySelector("#theme").onclick = () => {
    const next = dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("lk.pc.theme", next);
    renderRail(page, params);
  };
}

const TITLES = { overview: "采集总览", sources: "来源管理", jobs: "任务记录", stats: "内容统计", reading: "阅读", plaza: "广场", highlights: "观点池", bot: "Tang-Bot" };
function route({ fresh = true } = {}) {
  const [path, query = ""] = (location.hash.slice(2) || "overview").split("?");
  const [page, arg] = path.split("/");
  const params = new URLSearchParams(query);
  renderRail(page, params);
  const again = () => route({ fresh: false });
  const pages = {
    overview: () => overview(view, again), sources: () => sourcesPage(view, again, params, fresh), jobs: () => jobsPage(view, again),
    stats: () => statsPage(view, again), reading: () => readingList(view, again), read: () => reader(view, arg),
    plaza: () => plazaPage(view), highlights: () => highlightsPage(view), bot: () => botPage(view, again),
  };
  (pages[page] ?? pages.overview)();
  if (page !== "read") document.title = `${TITLES[page] ?? "运营台"} · 领宽科技 信息广场`;
  railStatus().then((next) => { if (next) { status = next; renderRail(page, params); } });
}

// 全局：重新加载按钮清缓存后重绘。
view.addEventListener("click", (e) => {
  if (!e.target.closest('[data-act="reload"]')) return;
  invalidate();
  resetJobs();
  reading.list = null;
  route({ fresh: false });
});
addEventListener("hashchange", () => { view.scrollTop = 0; view.querySelector(".pane")?.scrollTo(0, 0); route(); });
bindTips(document.body);
route();
