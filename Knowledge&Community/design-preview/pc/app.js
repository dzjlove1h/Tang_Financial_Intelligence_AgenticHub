// 外壳、路由与运营页面（采集总览、来源管理、任务记录、内容统计）。
import { NOW, platforms, sources, intervals, jobs, days, ingest, readability, successRate, failureReasons } from "./data.js";
import { esc, icon, toast, sampleToast, bindTips, pfIcon } from "./ui.js";
import { community } from "./community.js";

const rail = document.getElementById("rail");
const view = document.getElementById("view");
const pf = Object.fromEntries(platforms.map((p) => [p.id, p]));
const live = platforms.filter((p) => !p.planned);
const intervalText = (s) => intervals.find(([v]) => v === s)?.[1] || `每 ${Math.round(s / 60)} 分钟`;
const needsAction = sources.filter((s) => s.state === "bad" || s.state === "warn");
// 每个来源过去 24 小时的采集带：按频率排出运行时刻，失败时刻取自尝试记录，抖音从 08:00 起全部失败
function sourceBand(s) {
  if (s.state === "off") return Array(24).fill("p");
  const step = Math.max(1, Math.round(s.interval / 3600));
  const failHours = new Set((s.attempts || []).map((a) => Number.parseInt(a.time, 10)));
  return Array.from({ length: 24 }, (_, h) => {
    if (h % step) return "n";
    if (h > 14) return "q";
    if (s.state === "bad" && h >= 8) return "f";
    return s.state === "warn" && failHours.has(h) ? "f" : "s";
  });
}
const bandBlock = (s) => `<div class="insp-band"><div class="label"><span>过去 24 小时</span><span>${intervalText(s.interval)}</span></div>${band(sourceBand(s), s.name)}<div class="band-axis"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div></div>`;

export const state = {
  issue: "douyin", source: "s1", job: "j-4f21", filter: "issue", platform: "all", query: "", sort: { key: "state", dir: "desc" },
  checked: new Set(), statsRange: 14, rerender: () => route(),
};

/* 导航 */
const navItems = [
  { group: "运营", items: [["overview", "采集总览", "overview", platforms.reduce((n, p) => n + (p.failing || 0), 0)], ["sources", "来源管理", "sources"], ["jobs", "任务记录", "jobs"], ["stats", "内容统计", "stats"]] },
  { group: "内容", items: [["reading", "阅读", "read"], ["plaza", "广场", "plaza"], ["highlights", "我的划线", "highlight"]] },
];
function renderRail(page, params) {
  const link = ([id, label, ic, count]) => `<a class="nav${page === id || (id === "reading" && page === "read") ? " on" : ""}" href="#/${id}" title="${label}"${page === id ? ' aria-current="page"' : ""}>${icon(ic)}<span class="nav-label">${label}</span>${count ? `<span class="count">${count}</span>` : ""}</a>`;
  const platformLinks = platforms.map((p) => {
    const on = page === "sources" && params.get("platform") === p.id;
    const count = p.planned ? '<span class="count quiet">待接入</span>' : p.failing ? `<span class="count">${p.failing}</span>` : p.state === "off" ? '<span class="count quiet">已关闭</span>' : "";
    return `<a class="nav${on ? " on" : ""}" href="#/sources?platform=${p.id}" title="${esc(p.name)}：${esc(p.stateText)}">${pfIcon(p.id, { status: true })}<span class="nav-label">${esc(p.name)}</span>${count}</a>`;
  }).join("");
  const dark = document.documentElement.dataset.theme === "dark";
  rail.innerHTML = `
    <div class="brand"><i class="brand-mark" aria-hidden="true">领宽</i><b>领宽科技</b><span>信息广场 · 运营台</span></div>
    <div class="rail-scroll">
      ${navItems.map((g) => `<nav class="nav-group" aria-label="${g.group}"><div class="nav-title">${g.group}</div>${g.items.map(link).join("")}</nav>`).join("")}
      <nav class="nav-group" aria-label="平台"><div class="nav-title">平台</div>${platformLinks}</nav>
      <nav class="nav-group" aria-label="Tang-Bot"><a class="nav bot${page === "bot" ? " on" : ""}" href="#/bot" title="Tang-Bot">${icon("bot")}<span class="nav-label">Tang-Bot</span></a></nav>
    </div>
    <div class="rail-foot"><span class="who">管理员 · 示例数据</span>
      <button class="icon-btn" id="theme" aria-label="${dark ? "切换到浅色" : "切换到深色"}" title="${dark ? "浅色" : "深色"}">${icon(dark ? "sun" : "moon")}</button></div>`;
  rail.querySelector("#theme").onclick = () => {
    const next = dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("lk.pc.theme", next);
    route();
  };
}

/* 24 小时采集带 */
const bandWord = { s: "成功", f: "失败", q: "已排队", p: "暂停", n: "未安排" };
function band(cells, name) {
  if (!cells) return '<span class="sample">接入后显示</span>';
  const now = `<span class="now" style="left:calc(${(NOW.hour / 24) * 100}% - 1px)"></span>`;
  return `<div class="band" role="img" aria-label="${esc(name)}过去 24 小时：失败 ${cells.filter((c) => c === "f").length} 次">${cells.map((c, h) =>
    `<i class="${c === "s" ? "" : c}" data-tip="<b>${String(h).padStart(2, "0")}:00</b> ${bandWord[c]}"></i>`).join("")}${now}</div>`;
}
const bandLegend = `<div class="legend"><span class="k"><span class="sw" style="background:var(--tick-ok);height:6px"></span>成功</span>
  <span class="k"><span class="sw" style="background:var(--danger)"></span>失败</span>
  <span class="k"><span class="sw" style="box-shadow:inset 0 0 0 1px var(--tick-q)"></span>已排队</span>
  <span class="k"><span class="sw" style="background:repeating-linear-gradient(135deg,var(--hatch) 0 2px,transparent 2px 5px)"></span>暂停</span>
  <span class="k"><span class="sw" style="background:var(--ink);width:1.5px"></span>现在 ${NOW.time}</span></div>`;

/* 采集总览 */
const issues = [
  { id: "douyin", kind: "bad", title: "抖音 9 个来源：主页列表不可用", text: "从 08:00 起每次采集都在发现阶段失败，今天没有新内容入库。", meta: "失败 27 次", sources: sources.filter((s) => s.platform === "douyin" && s.state === "bad") },
  { id: "s4", kind: "warn", title: "港股研究所：主页快照过期", text: "需要在本机微信重新打开该公众号主页后重试。", meta: "失败 2 次", source: "s4" },
  { id: "s5", kind: "warn", title: "债市观察手记：最近更新未确认", text: "只有主页快照，无法核对最近更新时间。", meta: "失败 1 次", source: "s5" },
  { id: "x", kind: "off", title: "X 平台开关已关闭", text: "6 个来源暂停派发，已有内容保留。打开后按各来源频率恢复。", meta: "关闭 5 天" },
];
function overview() {
  view.className = "view split";
  const rows = platforms.map((p) => `
    <tr class="${p.planned ? "planned" : ""}" ${p.planned ? "" : `data-go="#/sources?platform=${p.id}"`} tabindex="${p.planned ? -1 : 0}">
      <td class="main"><span class="with-pf">${pfIcon(p.id, { size: "lg" })}<span>${esc(p.name)}<small>${esc(p.kind)}</small></span></span></td>
      <td>${p.planned ? '<button class="switch" role="switch" aria-checked="false" disabled aria-label="待接入"></button>' :
        `<button class="switch" role="switch" data-platform="${p.id}" aria-checked="${p.enabled}" aria-label="${esc(p.name)}平台开关"></button>`}</td>
      <td class="num">${p.planned ? "—" : p.sources}</td>
      <td class="num">${p.planned ? "—" : p.today}</td>
      <td>${band(p.band, p.name)}</td>
      <td><span class="tag ${p.state}">${esc(p.stateText)}</span><small class="dim">${esc(p.note)}</small></td>
    </tr>`).join("");
  const issueList = issues.map((it) => `
    <button class="issue ${it.kind}" data-issue="${it.id}" aria-selected="${state.issue === it.id}">
      <span class="glyph">${icon(it.kind === "off" ? "pause" : "alert")}</span>
      <span><b>${esc(it.title)}</b><p>${esc(it.text)}</p></span><span class="meta">${esc(it.meta)}</span>
    </button>`).join("");
  view.innerHTML = `
    <section class="pane">
      <div class="head"><div>
        <h1 class="lead-line">今天<span class="bad">抖音整条线停了</span>，公众号有 <span class="warn">2 个来源</span>需要核对；小红书正常，X 平台未开启。</h1>
        <p class="sub">${NOW.date}，数据截至 ${NOW.time}。示例数据。</p></div></div>
      <div class="ov-wide"><div class="ov-issues"><div class="section-head"><h2>需要处理</h2><span class="note">同一原因的来源合并显示</span>
        <div class="tools"><a class="btn small ghost" href="#/sources?filter=issue">在来源管理里查看 ${icon("right")}</a></div></div>
      <div class="issues">${issueList}</div></div>
      <div class="section ov-platforms"><div class="section-head"><h2>平台</h2><span class="note">平台开关只有管理员能改，关闭后到期任务不再派发</span></div>
        <div class="table-wrap"><table class="grid compact t-platforms">
          <thead><tr><th>平台</th><th>开关</th><th class="num">来源</th><th class="num">今日入库</th><th>过去 24 小时<div class="band-axis"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div></th><th>状态</th></tr></thead>
          <tbody>${rows}</tbody></table></div>
        <div style="margin-top:10px">${bandLegend}</div></div></div>
    </section>
    <aside class="inspector" aria-label="异常详情">${issueInspector()}</aside>`;
  view.querySelectorAll("[data-issue]").forEach((b) => (b.onclick = () => { state.issue = b.dataset.issue; overview(); }));
  bindRows();
  bindSwitches();
}
function issueInspector() {
  const it = issues.find((i) => i.id === state.issue);
  if (it.source) return sourceInspector(sources.find((s) => s.id === it.source));
  if (it.id === "x") return `
    <div class="insp-head"><h3>X 平台</h3><p class="sub">6 个来源 · 每次只取公开索引里最新的一条</p></div>
    <div class="callout off"><b>平台开关已关闭</b>12 月 9 日由管理员关闭。关闭期间已运行的尝试会保存结果，新的到期任务不再派发。</div>
    <dl class="facts"><dt>上次入库</dt><dd>12 月 9 日 10:30</dd><dt>本机内容</dt><dd>暂无 X 内容</dd><dt>关注来源</dt><dd>@macro_notes、@rates_desk 等 6 个</dd></dl>
    <div class="insp-actions"><a class="btn" href="#/sources?platform=x">查看来源</a><button class="btn primary" data-act="enable-x">打开平台开关</button></div>`;
  return `
    <div class="insp-head"><h3>抖音 9 个来源</h3><p class="sub">同一原因：主页列表不可用</p></div>
    <div class="callout"><b>发现阶段读不到作品列表</b>从 08:00 起每次采集都失败，判定为可重试。上次成功是昨天 22:10。</div>
    <div><div class="label"><span>受影响的来源</span><span>连续失败</span></div>
      <ul class="attempts">${it.sources.map((s) => `<li><span class="no">${s.fails}</span><span>${esc(s.name)}<small>${intervalText(s.interval)} · 下次 ${s.next}</small></span><a class="btn small ghost" href="#/sources?platform=douyin&source=${s.id}">查看</a></li>`).join("")}
      <li><span class="no">…</span><span>另 6 个来源同样失败<small>原型只列出 3 个</small></span></li></ul></div>
    <div><div class="label"><span>最近一次尝试的阶段耗时</span><span>财经老周 13:00</span></div>${stages(sources[0].stages)}</div>
    <div class="insp-actions"><a class="btn" href="#/sources?platform=douyin">逐个查看</a><button class="btn primary" data-act="retry-all">${icon("retry")}全部重试</button></div>`;
}
function stages(list) {
  const max = Math.max(...list.map(([, v]) => v || 0));
  return `<div class="stages">${list.map(([name, v, bad]) => `<div class="stage"><span>${name}</span><span class="track"><i class="${bad ? "f" : ""}" style="width:${v ? Math.max(4, (v / max) * 100) : 0}%"></i></span><span>${v == null ? "未执行" : `${v} 秒`}</span></div>`).join("")}</div>`;
}

/* 来源管理 */
const stateRank = { bad: 3, warn: 2, ok: 1, off: 0 };
function sourceRows() {
  let list = sources.filter((s) => (state.platform === "all" || s.platform === state.platform)
    && (state.filter === "all" || (state.filter === "issue" ? stateRank[s.state] >= 2 : s.state === "off"))
    && (!state.query || s.name.toLowerCase().includes(state.query.toLowerCase())));
  const { key, dir } = state.sort;
  const val = (s) => (key === "state" ? stateRank[s.state] * 10 + s.fails : key === "name" ? s.name : s[key]);
  list = list.sort((a, b) => (val(a) > val(b) ? 1 : val(a) < val(b) ? -1 : 0) * (dir === "asc" ? 1 : -1));
  return list;
}
const here = () => new URLSearchParams(location.hash.split("?")[1] || "");
function sourcesPage(params, fresh = false) {
  state.platform = params.get("platform") || "all";
  if (fresh) state.filter = params.get("filter") || (params.get("platform") || params.get("source") ? "all" : "issue");
  if (fresh && params.get("source")) state.source = params.get("source");
  view.className = "view split";
  const p = pf[state.platform];
  const list = sourceRows();
  if (!list.some((s) => s.id === state.source) && list[0]) state.source = list[0].id;
  const scoped = sources.filter((s) => state.platform === "all" || s.platform === state.platform);
  const counts = { issue: scoped.filter((s) => stateRank[s.state] >= 2).length, all: scoped.length, off: scoped.filter((s) => s.state === "off").length };
  const th = (key, label, cls = "") => `<th class="${cls}" aria-sort="${state.sort.key === key ? (state.sort.dir === "asc" ? "ascending" : "descending") : "none"}"><button data-sort="${key}">${label}</button></th>`;
  const body = p?.planned
    ? `<div class="empty"><b>${esc(p.name)}还没有接入</b>采集器开发完成后，可以在这里添加来源、设置频率。快讯类来源通常需要分钟级频率。</div>`
    : list.length ? `<div class="table-wrap"><table class="grid t-sources">
      <thead><tr><th style="width:36px"><input type="checkbox" aria-label="全选" id="all" ${list.every((s) => state.checked.has(s.id)) ? "checked" : ""}></th>${th("name", "来源")}${th("state", "状态")}<th>采集频率</th><th>过去 24 小时</th>${th("today", "今日新增", "num")}${th("fails", "连续失败", "num")}</tr></thead>
      <tbody>${list.map((s) => `<tr data-source="${s.id}" aria-selected="${state.source === s.id}" tabindex="0">
        <td><input type="checkbox" data-check="${s.id}" aria-label="选择${esc(s.name)}" ${state.checked.has(s.id) ? "checked" : ""}></td>
        <td class="main">${esc(s.name)}<small class="pf-line">${pfIcon(s.platform, { size: "xs" })}${esc(pf[s.platform].name)} · ${s.scope}</small></td>
        <td><span class="state ${s.state === "ok" ? "" : s.state}">${esc(s.stateText)}</span></td>
        <td>${intervalText(s.interval)}</td><td>${band(sourceBand(s), s.name)}</td><td class="num">${s.today}</td><td class="num">${s.fails}</td></tr>`).join("")}</tbody></table></div>`
    : `<div class="empty"><b>没有符合条件的来源</b><button class="btn small" data-clear>清除筛选</button></div>`;
  view.innerHTML = `
    <section class="pane">
      <div class="head"><div><h1>${p ? `${esc(p.name)}来源` : "来源管理"}</h1>
        <p class="sub">${p && !p.planned ? `${p.sources} 个来源，默认${p.interval}。示例数据只列出部分来源。` : "频率按来源设置，可设 1 分钟到 7 天。示例数据。"}</p></div>
        <div class="tools"><button class="btn" data-act="import">导入关注清单</button><button class="btn primary" data-act="add">添加来源</button></div></div>
      <div class="section-head" style="margin-bottom:12px">
        <div class="chips" role="group" aria-label="状态筛选">
          <button class="chip" data-filter="issue" aria-pressed="${state.filter === "issue"}">需要处理<span class="n">${counts.issue}</span></button>
          <button class="chip" data-filter="all" aria-pressed="${state.filter === "all"}">全部<span class="n">${counts.all}</span></button>
          <button class="chip" data-filter="off" aria-pressed="${state.filter === "off"}">已暂停<span class="n">${counts.off}</span></button></div>
        <div class="tools">
          <select class="select" id="pf" aria-label="平台"><option value="all">全部平台</option>${platforms.map((x) => `<option value="${x.id}" ${state.platform === x.id ? "selected" : ""}>${esc(x.name)}${x.planned ? "（待接入）" : ""}</option>`).join("")}</select>
          <label class="field">${icon("search")}<input id="q" placeholder="搜索来源名称" value="${esc(state.query)}"></label></div></div>
      ${body}
      ${state.checked.size ? `<div class="bulk" role="region" aria-label="批量操作"><b>已选 ${state.checked.size} 个来源</b>
        <select class="select" id="bulk-int" aria-label="批量设置频率">${intervals.map(([v, l]) => `<option value="${v}" ${v === 3600 ? "selected" : ""}>${l}</option>`).join("")}</select>
        <button class="btn ghost" data-act="bulk-cancel">取消选择</button><button class="btn primary" data-act="bulk-apply">应用到所选来源</button></div>` : ""}
    </section>
    <aside class="inspector" aria-label="来源详情">${p?.planned ? plannedInspector(p) : sourceInspector(sources.find((s) => s.id === state.source))}</aside>`;
  view.querySelectorAll("[data-filter]").forEach((b) => (b.onclick = () => { state.filter = b.dataset.filter; sourcesPage(here()); }));
  view.querySelectorAll("[data-sort]").forEach((b) => (b.onclick = () => {
    const k = b.dataset.sort; state.sort = { key: k, dir: state.sort.key === k && state.sort.dir === "desc" ? "asc" : "desc" }; sourcesPage(here());
  }));
  view.querySelector("#pf").onchange = (e) => { state.platform = e.target.value; go(e.target.value === "all" ? "#/sources" : `#/sources?platform=${e.target.value}`); };
  const q = view.querySelector("#q");
  q.oninput = () => { state.query = q.value; sourcesPage(here()); const n = view.querySelector("#q"); n.focus(); n.setSelectionRange(n.value.length, n.value.length); };
  view.querySelector("[data-clear]")?.addEventListener("click", () => { state.query = ""; state.filter = "all"; sourcesPage(here()); });
  view.querySelectorAll("[data-source]").forEach((tr) => {
    const pick = (e) => { if (e.target.closest("input")) return; state.source = tr.dataset.source; sourcesPage(here()); };
    tr.onclick = pick; tr.onkeydown = (e) => e.key === "Enter" && pick(e);
  });
  view.querySelectorAll("[data-check]").forEach((c) => (c.onchange = () => { c.checked ? state.checked.add(c.dataset.check) : state.checked.delete(c.dataset.check); sourcesPage(here()); }));
  view.querySelector("#all")?.addEventListener("change", (e) => { list.forEach((s) => (e.target.checked ? state.checked.add(s.id) : state.checked.delete(s.id))); sourcesPage(here()); });
}
const go = (hash) => (location.hash === hash ? route() : (location.hash = hash));
function plannedInspector(p) {
  return `<div class="insp-head"><h3>${esc(p.name)}</h3><p class="sub">${esc(p.kind)} · 待接入</p></div>
    <div class="callout off"><b>采集器开发中</b>接入后会出现在平台列表、采集带和统计里，不需要改页面结构。</div>
    <dl class="facts"><dt>内容类型</dt><dd>短快讯，通常一条一两百字</dd><dt>建议频率</dt><dd>每 1 到 5 分钟</dd><dt>阅读方式</dt><dd>按时间流展示，可划线和转发</dd></dl>`;
}
export function sourceInspector(s) {
  if (!s) return '<div class="empty"><b>选择一个来源</b>右侧会显示它的采集情况</div>';
  const p = pf[s.platform];
  const callout = s.state === "bad" || s.state === "warn"
    ? `<div class="callout ${s.state === "warn" ? "warn" : ""}"><b>${esc(s.stateText)}，已连续失败 ${s.fails} 次</b>${esc(s.reason)}上次成功是${s.lastOk}。</div>`
    : s.state === "off" ? `<div class="callout off"><b>${esc(p.name)}平台开关已关闭</b>这个来源暂停派发，打开平台开关后恢复。</div>` : "";
  return `
    <div class="insp-head"><h3>${esc(s.name)}</h3><p class="sub pf-line">${pfIcon(s.platform, { size: "xs" })}${esc(p.name)} · ${s.scope}来源 · ${s.followers} 人关注</p></div>
    ${bandBlock(s)}
    ${callout}
    ${s.attempts ? `<div><div class="label"><span>今天的尝试</span><a href="#/jobs" class="sample">全部任务</a></div><ol class="attempts">${s.attempts.map((a) => `<li><span class="no${a.ok ? " ok" : ""}">${a.no}</span><span>${esc(a.text)}<small>${esc(a.sub)}</small></span><time>${a.time}</time></li>`).join("")}</ol></div>` : ""}
    ${s.stages ? `<div><div class="label"><span>最近一次的阶段耗时</span></div>${stages(s.stages)}</div>` : ""}
    <div><div class="label"><span>采集频率</span></div>
      <div class="freq-row"><select class="select" data-interval="${s.id}" aria-label="采集频率">${intervals.map(([v, l]) => `<option value="${v}" ${v === s.interval ? "selected" : ""}>${l}</option>`).join("")}</select>
      <button class="switch" role="switch" data-sched="${s.id}" aria-checked="${s.state !== "off"}" aria-label="定时采集"></button><span>定时采集</span></div>
      <p class="hint">下次排队 ${s.next}。${p.name}平台开关由管理员控制。</p></div>
    <dl class="facts"><dt>上次成功</dt><dd>${s.lastOk}</dd><dt>下次排队</dt><dd>${s.next}</dd><dt>今日新增</dt><dd>${s.today} 篇</dd><dt>范围</dt><dd>${s.scope === "个人" ? "个人来源，只有你可见" : "企业公共来源，同组织成员可见"}</dd></dl>
    <div class="insp-actions"><button class="btn" data-act="collect">${icon("play")}立即采集一次</button>${s.fails ? `<button class="btn primary" data-act="retry">${icon("retry")}重试失败任务</button>` : `<a class="btn primary" href="#/reading">查看内容</a>`}</div>`;
}

/* 任务记录 */
const jobWord = { succeeded: ["成功", ""], failed: ["失败", "bad"], retrying: ["重试中", "warn"], queued: ["排队中", "off"], running: ["运行中", "warn"] };
function jobsPage() {
  view.className = "view split";
  const f = state.jobFilter || "all";
  const list = jobs.filter((j) => f === "all" || j.status === f);
  const cnt = (k) => jobs.filter((j) => j.status === k).length;
  const sel = jobs.find((j) => j.id === state.job) || list[0];
  const src = sources.find((s) => s.id === sel.source);
  view.innerHTML = `
    <section class="pane">
      <div class="head"><div><h1>任务记录</h1><p class="sub">今天 ${jobs.length} 个任务。临时故障最多尝试 3 次，前两次分别等 5 秒、10 秒。示例数据。</p></div></div>
      <div class="chips" style="margin-bottom:12px" role="group" aria-label="任务状态">${[["all", "全部", jobs.length], ["failed", "失败", cnt("failed")], ["retrying", "重试中", cnt("retrying")], ["succeeded", "成功", cnt("succeeded")], ["queued", "排队中", cnt("queued")]]
        .map(([k, l, n]) => `<button class="chip" data-jf="${k}" aria-pressed="${f === k}">${l}<span class="n">${n}</span></button>`).join("")}</div>
      <div class="table-wrap"><table class="grid t-jobs"><thead><tr><th>来源</th><th>触发</th><th>状态</th><th class="num">尝试</th><th>创建</th><th class="num">耗时</th><th class="num">新增</th></tr></thead>
      <tbody>${list.map((j) => { const s = sources.find((x) => x.id === j.source); const [w, c] = jobWord[j.status];
        return `<tr data-job="${j.id}" aria-selected="${sel.id === j.id}" tabindex="0"><td class="main">${esc(s.name)}<small class="pf-line">${pfIcon(s.platform, { size: "xs" })}${esc(pf[s.platform].name)} · ${j.id}</small></td><td>${j.trigger}</td><td><span class="state ${c}">${w}</span></td><td class="num">${j.attempts}</td><td>${j.created}</td><td class="num">${j.elapsed}</td><td class="num">${j.added}</td></tr>`; }).join("")}</tbody></table></div>
    </section>
    <aside class="inspector" aria-label="任务详情">
      <div class="insp-head"><h3>${esc(src.name)} ${sel.created}</h3><p class="sub">${esc(pf[src.platform].name)} · ${sel.trigger}任务 · ${sel.id}</p></div>
      ${bandBlock(src)}
      ${sel.status === "failed" ? `<div class="callout"><b>${esc(src.stateText)}</b>${esc(src.reason)}</div>` : sel.status === "succeeded" ? `<div class="callout ai" style="background:var(--ok-soft)"><b style="color:var(--ok)">成功，新增 ${sel.added} 条</b>本次没有发现缺口。</div>` : `<div class="callout off"><b>${jobWord[sel.status][0]}</b>完成后这里显示结果。</div>`}
      ${src.attempts && sel.status !== "succeeded" ? `<div><div class="label"><span>尝试记录</span></div><ol class="attempts">${src.attempts.map((a) => `<li><span class="no">${a.no}</span><span>${esc(a.text)}<small>${esc(a.sub)}</small></span><time>${a.time}</time></li>`).join("")}</ol></div>` : ""}
      ${src.stages && sel.status !== "succeeded" ? `<div><div class="label"><span>阶段耗时</span></div>${stages(src.stages)}</div>` : `<div><div class="label"><span>阶段耗时</span></div>${stages([["排队", 0.3], ["发现", 6.2], ["补充详情", 24.8], ["媒体归档", 6.9]])}</div>`}
      <dl class="facts"><dt>总耗时</dt><dd>${sel.elapsed}</dd><dt>尝试</dt><dd>${sel.attempts}</dd></dl>
      <div class="insp-actions"><a class="btn" href="#/sources?source=${src.id}&platform=${src.platform}">查看来源</a>${sel.status === "failed" ? `<button class="btn primary" data-act="retry">${icon("retry")}重试这次任务</button>` : ""}</div>
    </aside>`;
  view.querySelectorAll("[data-jf]").forEach((b) => (b.onclick = () => { state.jobFilter = b.dataset.jf; jobsPage(); }));
  view.querySelectorAll("[data-job]").forEach((tr) => { const pick = () => { state.job = tr.dataset.job; jobsPage(); }; tr.onclick = pick; tr.onkeydown = (e) => e.key === "Enter" && pick(); });
}

/* 内容统计 */
function statsPage() {
  view.className = "view";
  const n = state.statsRange;
  const from = 14 - n;
  const max = Math.max(...live.flatMap((p) => ingest[p.id].slice(from)));
  const rows = platforms.map((p) => {
    if (p.planned) return `<div class="mrow planned"><span class="name with-pf">${pfIcon(p.id, { size: "sm" })}${esc(p.name)}</span><span class="bars" style="display:flex;align-items:center">待接入</span><span class="total">—</span><span class="chg"></span></div>`;
    const vals = ingest[p.id].slice(from);
    const total = vals.reduce((a, b) => a + b, 0);
    return `<div class="mrow"><span class="name with-pf">${pfIcon(p.id, { size: "sm" })}${esc(p.name)}</span><span class="bars">${vals.map((v, i) => `<i class="${v ? "" : "zero"}" style="height:${v ? Math.max(4, (v / max) * 100) : 4}%" tabindex="0" data-tip="<b>${days[from + i]}</b> ${esc(p.name)} ${v} 篇"></i>`).join("")}</span>
      <span class="total">${total}</span><span class="chg">日均 ${Math.round(total / n)}</span></div>`;
  }).join("");
  const table = `<table class="plain"><thead><tr><th>平台</th>${days.slice(from).map((d) => `<th>${d}</th>`).join("")}</tr></thead><tbody>${live.map((p) => `<tr><td>${p.name}</td>${ingest[p.id].slice(from).map((v) => `<td>${v}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  const states = ["可读", "部分媒体不可读", "只有暂不可读的媒体", "缺正文"];
  const stack = live.map((p) => {
    const v = readability[p.id]; const sum = v.reduce((a, b) => a + b, 0);
    return `<div class="stack-row"><span class="with-pf">${pfIcon(p.id, { size: "sm" })}${esc(p.name)}</span><span class="stack" role="img" aria-label="${esc(p.name)}：${states.map((s, i) => `${s} ${v[i]}`).join("，")}">${v.map((x, i) => x ? `<i class="s${i + 1}" style="flex:${x}" data-tip="<b>${esc(p.name)}</b> ${states[i]} ${x} 篇（${Math.round((x / sum) * 100)}%）"></i>` : "").join("")}</span><span class="n">${Math.round((v[0] / sum) * 100)}% 可读</span></div>`;
  }).join("");
  const rate = live.map((p) => { const r = successRate[p.id];
    return `<div class="rate-row"><span class="with-pf">${pfIcon(p.id, { size: "sm" })}${esc(p.name)}</span><span class="rate-track">${r == null ? "" : `<i style="width:${r * 100}%"></i>`}</span><span class="v ${r != null && r < 0.8 ? "low" : ""}">${r == null ? '<span class="sample">已关闭</span>' : `${Math.round(r * 100)}%`}</span></div>`; }).join("");
  const fmax = failureReasons[0].count;
  const reasons = failureReasons.map((f) => `<div class="hbar-row"><div><div class="lbl"><span>${esc(f.reason)}</span><small>${esc(f.platform)}</small></div><div class="hbar" style="width:${(f.count / fmax) * 100}%"></div></div><span class="v">${f.count}</span></div>`).join("");
  view.innerHTML = `<section class="pane">
    <div class="head"><div><h1>内容统计</h1><p class="sub">12 月 ${15 - n} 日至 14 日。数字来自采集任务和内容列表，示例数据。</p></div>
      <div class="tools"><div class="chips" role="group" aria-label="时间范围">${[7, 14].map((d) => `<button class="chip" data-range="${d}" aria-pressed="${n === d}">近 ${d} 天</button>`).join("")}</div></div></div>
    <div class="stat-grid">
      <div class="stat-col"><div class="panel"><h2>每日入库</h2><p class="note">抖音从 12 月 13 日起归零，X 在 12 月 10 日平台关闭后没有新内容</p>
        <div class="tools"><button class="btn small ghost" data-act="table" aria-pressed="${!!state.statsTable}">${state.statsTable ? "看图" : "看表格"}</button></div>
        ${state.statsTable ? table : `<div class="multiples">${rows}</div><div class="axis-days"><span></span><span><span>${days[from]}</span><span>${days[13]}</span></span><span style="text-align:right">合计</span><span></span></div>`}</div>
        <div class="panel"><h2>失败原因</h2><p class="note">近 7 天的失败尝试，按次数排列</p>${reasons}</div></div>
      <div class="stat-col"><div class="panel"><h2>内容可读性</h2><p class="note">按当前版本统计，抖音视频大多只登记了引用</p>
        <div class="legend" style="margin-bottom:10px">${states.map((s, i) => `<span class="k"><span class="sw s${i + 1}"></span>${s}</span>`).join("")}</div>${stack}</div>
        <div class="panel"><h2>采集成功率</h2><p class="note">近 7 天成功的任务占全部任务的比例</p>${rate}</div></div>
      <div class="panel" style="grid-column:1 / -1"><h2>阅读与社区</h2><p class="note">划线、见解、转发和评论的统计</p>
        <div class="empty"><b>知识社区后端接入后才有数据</b>届时这里会显示被划线最多的段落、见解数、转发到广场的文章和讨论最多的话题。</div></div>
    </div></section>`;
  view.querySelectorAll("[data-range]").forEach((b) => (b.onclick = () => { state.statsRange = Number(b.dataset.range); statsPage(); }));
  view.querySelector('[data-act="table"]').onclick = () => { state.statsTable = !state.statsTable; statsPage(); };
}

/* 公共绑定 */
function bindRows() {
  view.querySelectorAll("tr[data-go]").forEach((tr) => {
    tr.onclick = (e) => { if (!e.target.closest("button")) location.hash = tr.dataset.go; };
    tr.onkeydown = (e) => { if (e.key === "Enter" && !e.target.closest("button")) location.hash = tr.dataset.go; };
  });
}
function bindSwitches() {
  view.querySelectorAll("[data-platform]").forEach((sw) => (sw.onclick = (e) => {
    e.stopPropagation();
    const on = sw.getAttribute("aria-checked") !== "true";
    sw.setAttribute("aria-checked", on);
    sampleToast(`${pf[sw.dataset.platform].name}平台开关已${on ? "打开" : "关闭"}`);
  }));
}
view.addEventListener("click", (e) => {
  const act = e.target.closest("[data-act]")?.dataset.act;
  const sched = e.target.closest("[data-sched]");
  if (sched) { sched.setAttribute("aria-checked", sched.getAttribute("aria-checked") !== "true"); return sampleToast("定时采集已切换"); }
  const words = { "retry-all": "已为 9 个来源提交重试", retry: "已提交重试", collect: "已提交一次即时采集", "enable-x": "X 平台开关已打开", import: "导入关注清单会先预览逐行结果", add: "添加来源时需选择个人或企业公共范围" };
  if (act === "bulk-apply") { const v = view.querySelector("#bulk-int").value; sampleToast(`已把 ${state.checked.size} 个来源改为${intervalText(Number(v))}`); state.checked.clear(); return route(); }
  if (act === "bulk-cancel") { state.checked.clear(); return route(); }
  if (words[act]) sampleToast(words[act]);
});
view.addEventListener("change", (e) => {
  if (e.target.dataset.interval) { const s = sources.find((x) => x.id === e.target.dataset.interval); s.interval = Number(e.target.value); sampleToast(`${s.name}改为${intervalText(s.interval)}`); }
});
bindTips(document.body);

/* 路由 */
function route() {
  const [path, query = ""] = (location.hash.slice(2) || "overview").split("?");
  const [page, arg] = path.split("/");
  const params = new URLSearchParams(query);
  renderRail(page, params);
  const pages = { overview, sources: () => sourcesPage(params, true), jobs: jobsPage, stats: statsPage };
  if (pages[page]) pages[page]();
  else community(page, arg, params, view);
  document.title = `${document.querySelector(".nav.on")?.textContent.replace(/\d+$/, "").trim() || "运营台"} · 领宽科技 信息广场（设计原型）`;
}
addEventListener("hashchange", () => { view.scrollTop = 0; route(); });
route();
if (!sessionStorage.getItem("lk.pc.hello")) { sessionStorage.setItem("lk.pc.hello", 1); toast("这是设计原型：数据为示例，按钮不会发送请求"); }
