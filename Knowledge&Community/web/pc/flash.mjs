// 实时快讯管理页：财联社电报（cls）、金十数据（jin10）、方程式新闻（eqn）。入口 #/sources?platform=cls|jin10|eqn。
// 只做采集管理：开关、启停、参数、同步与补采、运行状态、任务记录和异常。快讯阅读在客户端底栏，这里不读正文。
// 快讯由中台常驻进程采集，不进文章任务队列，也不调用 /pc/workers；关闭本页不影响采集。
// 三路共用这一页和同一组接口，各自的配置与状态独立；方程式新闻轮询公开 REST 接口，另有三路频道健康，不展示页面观察（DOM）指标。
// 契约见 Data_Platform/docs/008-财经快讯API.md「管理和监控」与 015-方程式新闻加密货币专栏设计.md。
import { api, invalidate } from "./api.mjs";
import {
  PLATFORMS, FAILURE_STATUS, platformOf, flashStatus, flashActions, flashOptionsFor, flashOptionErrors, flashOptionsDiff, flashModeText, eqnChannels,
  flashStatsOf, flashRunOf, flashReason, flashStage, failureRetryable, backfillError, hourly, ms, percent, officialLatency, liveAdded, when, whenSec, duration, uuid, time,
} from "./model.mjs";
import { esc, icon, pfIcon, toast, confirmAction, errorText, errorBlock, loading } from "./ui.mjs";

const TONE = { ok: "ok", busy: "warn", bad: "bad", off: "off" };
const RUN_TONE = { succeeded: "", running: "warn", queued: "warn", retrying: "warn", failed: "bad" };
const RUN_STATUS = { queued: "排队中", running: "进行中", retrying: "重试中", succeeded: "成功", failed: "失败" };
const RANGES = [["today", "今天"], ["24h", "近 24 小时"], ["7d", "近 7 天"]];
const EXPECT = { start: "running", resume: "running", restart: "running", pause: "paused", stop: "stopped" };

// 每个平台各自的页面状态，切换平台时互不干扰。
const memo = new Map();
const stateOf = (pid) => memo.get(pid) ?? memo.set(pid, { range: "today", unresolved: true, offset: 0, runs: null, last: null }).get(pid);
let mount = 0;
let pollTimer = null;

// 统一错误说明：401/403 身份与权限，409 状态冲突，422 参数，其余带请求 ID。
function failText(error) {
  const base = errorText(error);
  const extra = error?.status === 422 && error.detail ? `：${error.detail}` : error?.status === 409 && error.detail ? `（${error.detail}）` : "";
  return `${base}${extra}${error?.requestId ? `，请求 ID ${error.requestId}` : ""}`;
}
const transient = (error) => error && (error.status === 0 || error.status === 502 || error.status >= 500);

// 方程式新闻三路频道：每路一张卡片，健康、degraded 的原因、检查与入库时间、失败、重试与补缺口。时间精确到秒。
function channelsBlock(s) {
  const channels = eqnChannels(s);
  if (!channels.length) return '<div class="callout off eqn-channels"><b>读不到三路频道状态</b>中台设置里没有 checkpoint.channels。</div>';
  const at = (iso) => (iso ? esc(whenSec(iso)) : "—");
  const reply = (c) => (c.httpStatus === 304 ? "<small>304 无变化</small>" : c.httpStatus ? `<small>HTTP ${c.httpStatus}</small>` : "");
  const gap = (c) => (c.recovering ? "正在补缺口" : c.gap ? `缺口自编号 ${esc(c.gap.from ?? "—")} 起${c.gap.reason ? `<small>${esc(flashReason(c.gap.reason))}</small>` : ""}` : "无");
  const n = (v) => v.toLocaleString("zh-CN");
  return `<div class="eqn-channels" role="list" aria-label="三路频道健康">${channels.map((c) => `
    <section class="eqn-channel" role="listitem" data-channel="${c.key}" aria-label="${esc(c.label)}频道">
      <header><b>${esc(c.label)}</b><span class="tag ${TONE[c.tone]}">${esc(c.text)}</span>${c.native ? `<small>上游「${esc(c.native)}」</small>` : ""}</header>
      ${c.why.length ? `<p class="why">${esc(c.why.join("、"))}</p>` : ""}
      <dl class="facts">
        <dt>最近检查</dt><dd>${at(c.lastCheck)}${reply(c)}</dd>
        <dt>最近成功</dt><dd>${at(c.lastSuccess)}</dd>
        <dt>最新发布</dt><dd>${at(c.publishedAt)}${c.latestId ? `<small>编号 ${esc(c.latestId)}</small>` : ""}</dd>
        <dt>最近入库</dt><dd>${at(c.lastStored)}</dd>
        <dt>检查</dt><dd>${n(c.checks)} 次<small>304 无变化 ${n(c.notModified)} 次</small></dd>
        <dt>连续失败</dt><dd>${n(c.failures)}</dd>
        <dt>最近错误</dt><dd>${c.lastError ? `${esc(flashReason(c.lastError))}<code>${esc(c.lastError)}</code>` : "无"}</dd>
        <dt>下次重试</dt><dd>${at(c.nextRetry)}</dd>
        <dt>补缺口</dt><dd>${gap(c)}</dd>
      </dl></section>`).join("")}</div>`;
}

export function flashPage(view, p) {
  const mine = ++mount;
  clearTimeout(pollTimer);
  const st = stateOf(p.id);
  // 方程式新闻轮询公开 REST 接口：没有页面可开，文案与指标按接口轮询说明。
  const rest = p.rest === true;
  view.className = "view split";
  view.innerHTML = `
    <section class="pane flash-page" aria-label="${esc(p.name)}采集管理">
      <div class="head"><div>
        <h1 class="with-pf">${pfIcon(p.id, { size: "lg" })}${esc(p.name)}</h1>
        <p class="sub">${rest ? `${esc(p.desc)}，中台常驻进程轮询三路公开接口独立采集，不进文章任务队列；关闭运营台不影响采集。阅读请用客户端「财经电报 › 加密货币」。`
          : "实时快讯，中台常驻进程独立采集，不进文章任务队列；关闭运营台不影响采集。阅读请用客户端底部「财经电报」。"}</p></div>
        <div class="tools">
          <select class="select" id="pf" aria-label="平台">${PLATFORMS.map((x) => `<option value="${x.id}" ${x.id === p.id ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select>
          <button class="btn small ghost" data-refresh>${icon("retry")}刷新</button></div></div>
      <div data-block="status">${loading(4)}</div>
      <div class="section" data-block="stats">${loading(3)}</div>
      <div class="section" data-block="recover">${loading(2)}</div>
      <div class="section" data-block="runs">${loading(3)}</div>
      <div class="section" data-block="failures">${loading(3)}</div>
    </section>
    <aside class="inspector" aria-label="采集参数" data-block="config">${loading(6)}</aside>`;
  const alive = () => mine === mount && view.isConnected;
  const block = (name) => view.querySelector(`[data-block="${name}"]`);
  view.querySelector("#pf").onchange = (e) => { location.hash = `#/sources?platform=${e.target.value}`; };
  view.querySelector("[data-refresh]").onclick = () => { invalidate("flash:", "settings", "monitoring"); st.runs = null; loadAll(); };

  let settings = null;
  // 设置决定按钮可用性，先读；其余区块各自加载，某块失败不影响其他块。
  async function loadSettings({ quiet = false } = {}) {
    try { settings = await api.flashSettings(p.id); }
    catch (error) { settings = { error }; }
    if (!alive()) return;
    renderStatus();
    if (!quiet) { renderRecover(); renderConfig(); }
  }
  function loadAll() {
    loadSettings().then(() => { if (alive()) { loadStats(); loadRuns(); loadFailures(); } });
  }

  // ── 运行状态与启停 ──
  function renderStatus() {
    const box = block("status");
    const s = settings;
    if (s?.error) { box.innerHTML = errorBlock(s.error); bindReload(box); return; }
    const status = flashStatus(s);
    const actions = flashActions(s).filter((a) => a.action !== "sync");
    const fact = (label, value) => `<dt>${label}</dt><dd>${value}</dd>`;
    const at = (iso) => (iso ? `${when(iso)}` : "—");
    box.innerHTML = `
      <div class="flash-status">
        <div class="flash-now"><span class="tag ${TONE[status.tone]}">${esc(status.text)}</span><p>${esc(status.detail)}</p>
          ${s.manageable ? "" : '<p class="hint">当前身份没有管理权限，只能查看。修改需要采集组织（DP_FLASH_ORG_ID）的管理员。</p>'}</div>
        <div class="flash-switches">
          <label class="flash-switch"><button class="switch" role="switch" data-enable aria-checked="${!!s.enabled}" ${s.manageable ? "" : "disabled"} aria-label="${esc(p.name)}平台开关"></button>
            <span><b>平台开关</b><small>总开关，关闭后采集进程待命</small></span></label>
          <label class="flash-switch"><button class="switch" role="switch" data-collector aria-checked="${s.options?.collector_enabled !== false}" ${s.manageable ? "" : "disabled"} aria-label="${esc(p.name)}采集器开关"></button>
            <span><b>采集器开关</b><small>二级开关，两个都开才会运行</small></span></label></div>
        <div class="flash-actions" role="group" aria-label="启停">${actions.map((a) => `<button class="btn small${a.danger ? " danger-line" : ""}" data-cmd="${a.action}" ${a.enabled ? "" : `disabled title="${esc(a.why)}"`}>${esc(a.label)}</button>`).join("")}</div>
      </div>
      <dl class="facts flash-facts">
        ${fact("期望", esc({ running: "运行", paused: "暂停", stopped: "停止" }[s.desired] ?? s.desired ?? "—"))}
        ${fact("实际", esc({ running: "运行中", paused: "已暂停", stopped: "已停止", connecting: "连接中", retrying: rest ? "重试中" : "重连中", blocked: "已阻断" }[s.state] ?? s.state ?? "—"))}
        ${fact("健康", esc({ running: "正常", heartbeat_timeout: "心跳超时", stopped: "停止", paused: "暂停", blocked: "阻断", retrying: "重试中", connecting: "连接中",
          degraded: "部分频道异常", rate_limited: "上游限流" }[s.health] ?? s.health ?? "—"))}
        ${fact("最近心跳", at(s.heartbeat_at))}${fact("最近接收", at(s.received_at))}${fact(rest ? "开始轮询" : "连接时间", at(s.connected_at))}
        ${fact("进程启动", at(s.worker_started_at))}${fact("已运行", s.uptime_seconds == null ? "—" : duration(s.uptime_seconds * 1000))}
        ${fact("下次重试", at(s.next_retry_at))}${fact("连续失败", s.failures ?? "—")}
        ${fact("最近错误", s.last_error ? `${esc(flashReason(s.last_error))}<code>${esc(s.last_error)}</code>` : "无")}
        ${rest ? `${fact("基线起点", at(s.checkpoint?.since))}${fact("限流至", s.checkpoint?.limited_until ? at(s.checkpoint.limited_until) : "未限流")}`
          : fact("断点", s.checkpoint?.published_at ? `${when(s.checkpoint.published_at)}` : "—")}${fact("代数", s.generation ?? "—")}
      </dl>
      ${rest ? channelsBlock(s) : ""}
      <p class="hint">${rest ? "没有新异动不代表掉线：三路频道各按轮询间隔检查，304 或空结果也是一次正常检查。健康以每路的最近检查、最近成功与连续失败为准，不按最新一条的发布时间判断；期望运行但超过 3 个心跳没有回报才显示心跳超时。"
        : "没有新快讯不代表掉线，以心跳为准。期望运行但超过 3 个心跳没有回报才显示心跳超时。"}</p>`;
    box.querySelector("[data-enable]")?.addEventListener("click", () => toggle("enabled"));
    box.querySelector("[data-collector]")?.addEventListener("click", () => toggle("collector"));
    box.querySelectorAll("[data-cmd]").forEach((b) => (b.onclick = () => command(b.dataset.cmd, b)));
  }
  const bindReload = (box) => box.querySelector('[data-act="reload"]')?.addEventListener("click", (e) => { e.stopPropagation(); loadAll(); });

  async function toggle(which) {
    const s = settings;
    const on = which === "enabled" ? !s.enabled : s.options?.collector_enabled === false;
    const what = which === "enabled" ? "平台开关" : "采集器开关";
    const ok = await confirmAction({
      title: `${on ? "打开" : "关闭"}${p.name}${what}`, confirm: on ? "打开" : "关闭", danger: !on,
      body: `<p>只影响${esc(p.name)}，其他平台不受影响。</p>${on ? "<p>两个开关都打开且期望为运行时才会采集；之前暂停或停止过的，需要再点恢复或启动。</p>"
        : rest ? "<p>关闭后停止轮询，采集进程待命，已入库的异动保留。</p>" : "<p>关闭后采集进程关闭页面待命，已入库的快讯保留。</p>"}`,
    });
    if (!ok) return;
    try {
      await api.setPlatform(p.id, which === "enabled" ? on : s.enabled, which === "enabled" ? undefined : { collector_enabled: on });
      toast(esc(`${p.name}${what}已${on ? "打开" : "关闭"}`));
    } catch (error) {
      toast(`${esc(what)}没有改成：${esc(failText(error))}`, { tone: "bad" });
    }
    await loadSettings();
  }

  // 启停：确认目标平台 → 提交中禁用按钮防重复 → 202 后跟踪实际状态，不把受理当成功。
  let busy = false;
  async function command(action, button) {
    if (busy) return;
    const label = button.textContent;
    const danger = action === "stop";
    const body = (rest ? {
      start: "<p>请求采集进程开始轮询价格异动、OI 异动、重大行情三路公开接口。</p>",
      pause: "<p>暂停后停止轮询，进程待命，已入库的异动保留；之后用恢复继续。</p>",
      resume: "<p>恢复轮询，进程会从三路频道各自的断点核对。</p>",
      restart: "<p>清除退避并递增代数，采集进程会重新开始轮询。期间可能短暂中断，各频道断点之后的异动会核对补入。</p>",
      stop: "<p>停止后不再采集，需要手动启动。已入库的异动保留。</p><p class=\"hint\">只是想临时停一下，用暂停更合适。</p>",
    } : {
      start: "<p>请求采集进程连接页面并开始常驻采集。</p>",
      pause: "<p>暂停后采集进程关闭页面待命，已入库的快讯保留；之后用恢复继续。</p>",
      resume: "<p>恢复常驻采集，进程会重新连接页面并从断点核对。</p>",
      restart: "<p>清除退避并递增代数，采集进程会重新打开页面。期间可能短暂中断，断点之后的快讯会核对补入。</p>",
      stop: "<p>停止后不再采集，需要手动启动。已入库的快讯保留。</p><p class=\"hint\">只是想临时停一下，用暂停更合适。</p>",
    })[action];
    if (!(await confirmAction({ title: `${label}${p.name}`, body: `${body}<p class="hint">只作用于${esc(p.name)}，其他平台不受影响。</p>`, confirm: label, danger }))) return;
    busy = true;
    const buttons = block("status").querySelectorAll("[data-cmd]");
    buttons.forEach((b) => (b.disabled = true));
    button.textContent = "提交中…";
    const before = settings;
    try {
      await api.flashCommand(p.id, { action });
      toast(esc(`${label}已受理，正在等采集进程执行`));
      const after = await follow((s) => s.desired === EXPECT[action] && (action !== "restart" || s.generation !== before.generation) && (s.state === EXPECT[action] || s.state === "connecting"));
      toast(esc(after ? `${p.name}已${label}` : `${label}已受理，采集进程还没执行完，稍后刷新查看`), { tone: after ? "" : "bad" });
    } catch (error) {
      toast(`${esc(label)}没有成功：${esc(failText(error))}`, { tone: "bad" });
    } finally {
      busy = false;
      if (alive()) { await loadSettings(); loadStats(); loadRuns(); }
    }
  }

  // 每 1.5 秒重读设置，最多 20 秒，直到满足条件。
  async function follow(done, limitMs = 20000) {
    const until = Date.now() + limitMs;
    while (alive() && Date.now() < until) {
      try { settings = await api.flashSettings(p.id); if (alive()) renderStatus(); if (done(settings)) return settings; } catch { /* 下一轮再读 */ }
      await new Promise((r) => setTimeout(r, 1500));
    }
    return null;
  }

  // ── 统计：今天 / 近 24 小时 / 近 7 天；按本地入库时间 ──
  async function loadStats() {
    const box = block("stats");
    const now = Date.now();
    const range = st.range === "24h" ? { start: new Date(now - 86400000).toISOString(), end: new Date(now).toISOString() }
      : st.range === "7d" ? { start: new Date(now - 7 * 86400000).toISOString(), end: new Date(now).toISOString() } : {};
    box.innerHTML = statsHead() + loading(3);
    bindRange(box);
    try {
      const raw = await api.flashStats({ platform: p.id, ...range });
      if (!alive()) return;
      const s = flashStatsOf(raw, p.id);
      box.innerHTML = statsHead() + (s ? statsBody(s) : '<div class="empty"><b>中台没有返回这个平台的统计</b></div>');
    } catch (error) {
      if (!alive()) return;
      box.innerHTML = statsHead() + errorBlock(error);
      bindReload(box);
    }
    bindRange(box);
  }
  const statsHead = () => `<div class="section-head"><h2>采集统计</h2><span class="note">按本地入库时间统计</span>
    <div class="tools"><div class="chips" role="group" aria-label="统计区间">${RANGES.map(([k, l]) => `<button class="chip" data-range="${k}" aria-pressed="${st.range === k}">${l}</button>`).join("")}</div></div></div>`;
  const bindRange = (box) => box.querySelectorAll("[data-range]").forEach((b) => (b.onclick = () => { st.range = b.dataset.range; loadStats(); }));
  function statsBody(s) {
    const tile = (label, value, note = "") => `<div class="flash-tile"><span>${label}</span><b>${value}</b>${note ? `<small>${note}</small>` : ""}</div>`;
    const n = (v) => (v == null ? "—" : v.toLocaleString("zh-CN"));
    const bars = st.range === "7d" ? null : hourly(s, { hours: 24 });
    const peak = bars ? Math.max(1, ...bars.map((b) => b.added)) : 1;
    const chart = bars ? `<div class="flash-hours" role="img" aria-label="过去 24 小时每小时新增">${bars.map((b) => `<i style="--h:${Math.round((b.added / peak) * 100)}" class="${b.added ? "" : "zero"}" title="${esc(when(new Date(b.at).toISOString()))} 起 1 小时新增 ${b.added} 条"></i>`).join("")}</div>
        <div class="flash-hours-axis"><span>24 小时前</span><span>现在</span></div>` : "";
    // 方程式新闻：没有重点标记和页面观察指标；新增拆成实时与补采，实时延迟只看实时样本。
    if (rest) {
      const latency = officialLatency(s);
      return `<div class="flash-tiles">
          ${tile("新增", n(s.added), `实时 ${n(liveAdded(s))} · 补采 ${n(s.compensated)}`)}
          ${tile("实时延迟", latency.text, latency.skew ? `上游时间比本机快，实时样本 ${n(latency.samples)} 个` : latency.samples ? `官方发布至入库，实时样本 ${n(latency.samples)} 个` : "补采与启动基线不计入")}
          ${tile("更正", n(s.updates), `撤回 ${n(s.withdrawn)}，两者不相加`)}
          ${tile("入库耗时 P95", ms(s.p95_ms), `P50 ${ms(s.p50_ms)} · 最大 ${ms(s.max_ms)}`)}
          ${tile("重复", n(s.duplicates), `拒收 ${n(s.rejected)}`)}
          ${tile("失败", n(s.failures), `未结 ${n(s.unresolved)}`)}
        </div>
        <dl class="facts flash-facts">
          <dt>补采</dt><dd>${n(s.compensated)} 条（含启动基线），不提醒、不计入实时延迟</dd><dt>实时样本</dt><dd>${n(s.live_official_samples)} 个</dd>
          <dt>重试</dt><dd>安排 ${n(s.retries)} 次</dd>
          <dt>耗时样本</dt><dd>${n(s.measured)} 个，P99 ${ms(s.p99_ms)}</dd>
          <dt>超限</dt><dd>${n(s.delay_alerts)} 次超过 ${ms(s.delay_alert_ms)}（接收至提交）</dd>
          <dt>重点</dt><dd>上游不提供</dd>
        </dl>
        ${chart}
        <p class="hint">实时延迟是上游官方发布到入库，只统计实时入库的样本；入库耗时是采集进程接收到事务提交。304 与空结果是正常检查，不计入任何条数。方程式新闻是接口轮询，没有页面观察指标。</p>`;
    }
    return `<div class="flash-tiles">
        ${tile("新增", n(s.added), st.range === "today" ? "北京时间今天" : `今天 ${n(s.today)}`)}
        ${tile("重点", n(s.important), `占新增 ${percent(s.important_ratio)}`)}
        ${tile("更正", n(s.updates), `撤回 ${n(s.withdrawn)}，两者不相加`)}
        ${tile("入库耗时 P95", ms(s.p95_ms), `P50 ${ms(s.p50_ms)} · 最大 ${ms(s.max_ms)}`)}
        ${tile("失败", n(s.failures), `未结 ${n(s.unresolved)}`)}
        ${tile("断开", n(s.disconnects), `安排重试 ${n(s.retries)}`)}
      </div>
      <dl class="facts flash-facts">
        <dt>补偿</dt><dd>${n(s.compensated)} 条</dd><dt>重复</dt><dd>${n(s.duplicates)} 条</dd><dt>拒收</dt><dd>${n(s.rejected)} 条</dd>
        <dt>耗时样本</dt><dd>${n(s.measured)} 个，P99 ${ms(s.p99_ms)}</dd>
        <dt>超限</dt><dd>${n(s.delay_alerts)} 次超过 ${ms(s.delay_alert_ms)}（接收至提交）</dd>
        <dt>页面至入库</dt><dd>P95 ${ms(s.p95_dom_ingest_ms)}，超限 ${n(s.dom_delay_alerts)} 次</dd>
      </dl>
      ${bars ? `<div class="flash-hours" role="img" aria-label="过去 24 小时每小时新增">${bars.map((b) => `<i style="--h:${Math.round((b.added / peak) * 100)}" class="${b.added ? "" : "zero"}" title="${esc(when(new Date(b.at).toISOString()))} 起 1 小时新增 ${b.added} 条"></i>`).join("")}</div>
        <div class="flash-hours-axis"><span>24 小时前</span><span>现在</span></div>` : ""}
      <p class="hint">入库耗时是采集进程接收到事务提交，不是上游发布延迟。重点只计首次入库时已标重点的条数，和客户端重点频道的当前数量可能不同。</p>`;
  }

  // ── 同步当前列表与区间补采 ──
  function renderRecover() {
    const box = block("recover");
    const s = settings;
    if (s?.error) { box.innerHTML = ""; return; }
    const sync = flashActions(s).find((a) => a.action === "sync");
    const recovery = s.options?.recovery_seconds ?? 3600;
    const local = (ms) => { const d = new Date(ms - new Date(ms).getTimezoneOffset() * 60000); return d.toISOString().slice(0, 16); };
    const end = Math.floor(Date.now() / 60000) * 60000;
    const start = end - Math.min(recovery, 1800) * 1000;
    const disabled = sync.enabled ? "" : `disabled title="${esc(sync.why)}"`;
    box.innerHTML = `<div class="section-head"><h2>同步与补采</h2><span class="note">${rest ? "按三路接口分页核对，找不回的缺口会保留为异常" : "只能核对页面当前可见的窗口，找不回的缺口会保留为异常"}</span></div>
      <div class="flash-recover">
        <div><b>${rest ? "同步三路频道" : "同步当前列表"}</b><p class="hint">${rest ? "立即重新请求价格异动、OI 异动、重大行情三路接口的最新一页，补入漏掉的。" : "重新核对页面上现在能看到的快讯，补入漏掉的。"}</p>
          <button class="btn small" data-sync ${disabled}>${icon("retry")}${rest ? "同步三路频道" : "同步当前列表"}</button></div>
        <form data-backfill novalidate><b>区间补采</b><p class="hint">按本机时间填写，单次跨度不超过 ${esc(duration(recovery * 1000))}。</p>
          <div class="flash-range"><label>开始<input type="datetime-local" class="select" name="start" value="${local(start)}" ${disabled}></label>
            <label>结束<input type="datetime-local" class="select" name="end" value="${local(end)}" ${disabled}></label>
            <button class="btn small" ${disabled}>补采这段</button></div>
          <p class="field-error" data-range-error role="alert"></p></form>
      </div>
      <div data-last>${lastRequest()}</div>`;
    box.querySelector("[data-sync]").onclick = () => recover({ action: "sync" });
    const form = box.querySelector("[data-backfill]");
    form.onsubmit = (e) => {
      e.preventDefault();
      const value = (name) => (form.elements[name].value ? new Date(form.elements[name].value).toISOString() : null);
      const range = { start: value("start"), end: value("end") };
      const why = backfillError({ ...range, recovery });
      form.querySelector("[data-range-error]").textContent = why ?? "";
      if (!why) recover({ action: "backfill", start_time: range.start, end_time: range.end });
    };
    bindLast(box);
  }

  // 一次新请求生成新的 operation_id；「重试同一请求」原样复用，避免重复补采。
  async function recover(params, { reuse = null } = {}) {
    if (busy) return;
    const body = reuse ?? { ...params, operation_id: uuid() };
    const label = body.action === "sync" ? (rest ? "同步三路频道" : "同步当前列表") : "区间补采";
    if (!reuse) {
      const range = body.action === "backfill" ? `<p>区间 ${esc(when(body.start_time))} 至 ${esc(when(body.end_time))}。</p>` : "";
      if (!(await confirmAction({ title: `${p.name}${label}`, confirm: label,
        body: `${range}<p>${rest ? "按三路接口分页核对" : "只核对当前可见窗口"}，结果在下方和任务记录里跟踪。</p><p class="hint">只作用于${esc(p.name)}，其他平台不受影响。</p>` }))) return;
    }
    busy = true;
    st.last = { body, label, status: "sending" };
    renderLast();
    try {
      const run = await api.flashCommand(p.id, body);
      st.last = { body, label, status: "accepted", run: run?.id ? flashRunOf(run) : null };
      renderLast();
      if (run?.id) await track(run.id);
    } catch (error) {
      st.last = { body, label, status: "error", error: failText(error), retry: transient(error) };
      renderLast();
      if (error?.status === 409) await loadSettings({ quiet: true });
    } finally {
      busy = false;
    }
  }

  // 按任务 ID 跟踪结果：每 2 秒读一次任务列表，最多 90 秒。
  async function track(id) {
    const until = Date.now() + 90000;
    while (alive() && Date.now() < until) {
      await new Promise((r) => setTimeout(r, 2000));
      try {
        const page = await api.flashJobs({ platform: p.id, limit: 20 });
        const run = page.items?.find((x) => x.id === id);
        if (run && st.last?.run?.id === id) { st.last.run = flashRunOf(run); renderLast(); if (st.last.run.done) break; }
      } catch { /* 下一轮再读 */ }
    }
    if (alive()) { st.runs = null; loadRuns(); loadStats(); loadFailures(); }
  }

  function lastRequest() {
    const l = st.last;
    if (!l) return "";
    if (l.status === "sending") return `<div class="callout off"><b>${esc(l.label)}提交中</b>请稍候。</div>`;
    if (l.status === "error") return `<div class="callout"><b>${esc(l.label)}没有提交成功</b>${esc(l.error)}
      ${l.retry ? `<div style="margin-top:8px"><button class="btn small" data-again>${icon("retry")}重试同一请求</button><small class="code">操作 ID ${esc(l.body.operation_id)}</small></div>` : ""}</div>`;
    const r = l.run;
    if (!r) return `<div class="callout off"><b>${esc(l.label)}已受理</b>中台没有返回任务号，请在任务记录里查看。</div>`;
    const tone = r.status === "succeeded" ? "ok" : r.status === "failed" ? "" : "off";
    return `<div class="callout ${tone}"><b>${esc(l.label)}：${esc(RUN_STATUS[r.status] ?? r.status)}</b>
      ${r.done ? `新增 ${r.inserted}，更新 ${r.updated}，重复 ${r.duplicates}，拒收 ${r.rejected}，补偿 ${r.compensated}，耗时 ${duration(r.elapsed)}。${r.status === "failed" ? "区间两端无法覆盖时，即使补入了一部分也会标失败，缺口见下方异常。" : ""}`
        : "已受理，采集进程处理中。受理不等于完成，结果出来后这里会更新。"}
      <small class="code">任务 ${esc(r.id)}</small></div>`;
  }
  const renderLast = () => { const box = block("recover")?.querySelector("[data-last]"); if (box && alive()) { box.innerHTML = lastRequest(); bindLast(block("recover")); } };
  const bindLast = (box) => box.querySelector("[data-again]")?.addEventListener("click", () => recover(null, { reuse: st.last.body }));

  // ── 任务记录：next_cursor 翻页 ──
  async function loadRuns({ more = false } = {}) {
    const box = block("runs");
    try {
      if (!st.runs || more) {
        const data = await api.flashJobs({ platform: p.id, cursor: more ? st.runs?.cursor : undefined, limit: 50 });
        const items = (data.items ?? []).map(flashRunOf);
        st.runs = { items: more ? [...st.runs.items, ...items] : items, cursor: data.next_cursor ?? null };
      }
      if (!alive()) return;
      const rows = st.runs.items;
      box.innerHTML = `<div class="section-head"><h2>采集任务记录</h2><span class="note">${rest ? "常驻轮询" : "常驻连接"}、手动同步和区间补采，按创建时间倒序</span></div>
        ${rows.length ? `<div class="table-wrap"><table class="grid compact flash-runs"><thead><tr><th>触发</th><th>状态</th><th>创建</th><th>区间</th><th class="num">新增</th><th class="num">更新</th><th class="num">重复</th><th class="num">拒收</th><th class="num">补偿</th><th class="num">耗时</th></tr></thead>
          <tbody>${rows.map((r) => `<tr><td class="main">${esc(r.triggerText)}<small>${esc(r.id.slice(0, 8))}${r.attempts > 1 ? ` · 第 ${r.attempts} 次` : ""}</small></td>
            <td><span class="state ${RUN_TONE[r.status] ?? "off"}">${esc(RUN_STATUS[r.status] ?? r.status)}</span></td><td>${when(r.created_at)}</td>
            <td>${r.start_time ? `${esc(when(r.start_time))} 至 ${esc(when(r.end_time))}` : '<span class="sample">—</span>'}</td>
            <td class="num">${r.inserted}</td><td class="num">${r.updated}</td><td class="num">${r.duplicates}</td><td class="num">${r.rejected}</td><td class="num">${r.compensated}</td>
            <td class="num">${r.status === "running" ? `已 ${duration(r.elapsed)}` : duration(r.elapsed)}</td></tr>`).join("")}</tbody></table></div>
          ${st.runs.cursor ? '<div class="more"><button class="btn small" data-more-runs>加载更多</button></div>' : ""}` : `<div class="empty"><b>还没有任务记录</b>启动后${rest ? "常驻轮询" : "常驻连接"}会出现在这里</div>`}`;
      box.querySelector("[data-more-runs]")?.addEventListener("click", (e) => { e.target.disabled = true; loadRuns({ more: true }); });
    } catch (error) {
      if (!alive()) return;
      box.innerHTML = `<div class="section-head"><h2>采集任务记录</h2></div>${errorBlock(error)}`;
      bindReload(box);
    }
  }

  // ── 异常：offset 翻页；重试只给允许且可重试的；关闭需确认，不等于数据已补齐 ──
  async function loadFailures() {
    const box = block("failures");
    const head = () => `<div class="section-head"><h2>异常</h2><span class="note">按发生时间倒序</span>
      <div class="tools"><div class="chips" role="group" aria-label="异常范围"><button class="chip" data-unres="1" aria-pressed="${st.unresolved}">未结</button><button class="chip" data-unres="0" aria-pressed="${!st.unresolved}">全部</button></div></div></div>`;
    const bindHead = () => box.querySelectorAll("[data-unres]").forEach((b) => (b.onclick = () => { st.unresolved = b.dataset.unres === "1"; st.offset = 0; loadFailures(); }));
    box.innerHTML = head() + loading(2);
    bindHead();
    const limit = 50;
    try {
      const list = await api.flashFailures({ platform: p.id, unresolved: st.unresolved, offset: st.offset, limit });
      if (!alive()) return;
      const can = settings?.manageable === true;
      box.innerHTML = head() + (list.length ? `<div class="table-wrap"><table class="grid compact flash-failures"><thead><tr><th>发生</th><th>阶段</th><th>原因</th><th>可能缺口</th><th>状态</th><th><span class="sr-only">操作</span></th></tr></thead>
        <tbody>${list.map((f) => `<tr><td>${when(f.occurred_at)}</td><td>${esc(flashStage(f.stage))}</td>
          <td class="main wrap">${esc(flashReason(f.reason))}<small>${esc(f.reason)}${f.message_key ? ` · ${esc(f.message_key)}` : ""}</small></td>
          <td>${f.range_start ? `${esc(when(f.range_start))} 至 ${esc(when(f.range_end))}` : '<span class="sample">—</span>'}</td>
          <td><span class="state ${f.status === "recovered" ? "" : f.status === "closed" ? "off" : "bad"}">${esc(FAILURE_STATUS[f.status] ?? f.status)}</span>
            <small class="dim">重试 ${f.retries ?? 0} 次${f.next_retry_at ? `，下次 ${esc(when(f.next_retry_at))}` : ""}${f.resolved_at ? `，${esc(when(f.resolved_at))} 结单` : ""}</small></td>
          <td class="row-actions">${failureRetryable(f) ? `<button class="btn small" data-retry="${esc(f.id)}" ${can ? "" : "disabled"}>重试</button>` : ""}
            ${["open", "retrying"].includes(f.status) ? `<button class="btn small ghost" data-close="${esc(f.id)}" ${can ? "" : "disabled"}>关闭</button>` : ""}</td></tr>`).join("")}</tbody></table></div>
        <div class="more">${st.offset ? '<button class="btn small" data-page="-1">上一页</button>' : ""}${list.length === limit ? '<button class="btn small" data-page="1">下一页</button>' : ""}</div>`
        : `<div class="callout ok"><b>${st.unresolved ? "没有未结异常" : "没有异常记录"}</b>断线、解析失败或补采没能覆盖的区间会记在这里。</div>`);
      bindHead();
      box.querySelectorAll("[data-page]").forEach((b) => (b.onclick = () => { st.offset = Math.max(0, st.offset + Number(b.dataset.page) * limit); loadFailures(); }));
      box.querySelectorAll("[data-retry]").forEach((b) => (b.onclick = () => resolve(list.find((f) => f.id === b.dataset.retry), "retry")));
      box.querySelectorAll("[data-close]").forEach((b) => (b.onclick = () => resolve(list.find((f) => f.id === b.dataset.close), "close")));
    } catch (error) {
      if (!alive()) return;
      box.innerHTML = head() + errorBlock(error);
      bindHead(); bindReload(box);
    }
  }

  async function resolve(f, action) {
    if (!f || busy) return;
    const reason = flashReason(f.reason);
    const ok = await confirmAction(action === "retry"
      ? { title: `重试${p.name}异常`, confirm: "重试", body: `<p>重新处理「${esc(reason)}」（${esc(when(f.occurred_at))}）。</p>` }
      : { title: `关闭${p.name}异常`, confirm: "关闭异常", cancel: "保留", danger: true,
        body: `<p>只是结单，<b>不代表数据已经补齐</b>。${f.range_start ? `${esc(when(f.range_start))} 至 ${esc(when(f.range_end))} 的缺口仍可能存在。` : ""}</p><p class="hint">确认已人工核对或无法找回时再关闭。</p>` });
    if (!ok) return;
    busy = true;
    try {
      await api.flashCommand(p.id, { action, failure_id: f.id });
      toast(esc(action === "retry" ? "重试已受理，结果以异常状态为准" : "异常已关闭"));
    } catch (error) {
      toast(`${action === "retry" ? "重试" : "关闭"}没有成功：${esc(failText(error))}`, { tone: "bad" });
    } finally {
      busy = false;
      if (alive()) { loadFailures(); loadSettings({ quiet: true }); }
    }
  }

  // ── 采集参数：只提交改动项，保存后重读实际配置 ──
  function renderConfig() {
    const box = block("config");
    const s = settings;
    if (s?.error) { box.innerHTML = errorBlock(s.error); bindReload(box); return; }
    const o = s.options ?? {};
    const ro = s.manageable ? "" : "disabled";
    // 只列这个平台适用的参数：方程式新闻有轮询间隔，没有页面类参数；两路页面快讯反之。
    const OPTIONS = flashOptionsFor(p.id);
    box.innerHTML = `<div class="insp-head"><h3>采集参数</h3><p class="sub">${pfIcon(p.id, { size: "xs" })} ${esc(p.name)} · 模式 ${esc(flashModeText(o.mode))}</p></div>
      <form class="flash-config" data-config novalidate>
        ${OPTIONS.map((x) => `<label class="flash-opt"><span>${esc(x.label)}<small>${x.min}–${x.max} ${esc(x.unit)}${x.hint ? `。${esc(x.hint)}` : ""}</small></span>
          <span class="flash-input"><input type="number" class="select" name="${x.key}" min="${x.min}" max="${x.max}" step="1" value="${o[x.key] ?? x.def}" ${ro}><em>${esc(x.unit)}</em></span>
          <i class="field-error" data-err="${x.key}"></i></label>`).join("")}
        <div class="flash-save"><button class="btn primary" data-save disabled>保存参数</button><button type="button" class="btn ghost" data-reset disabled>撤销改动</button></div>
        <p class="hint" data-save-note>${s.manageable ? "未改动" : "没有管理权限，只能查看"}</p>
      </form>
      ${s.restart_required?.length ? `<div class="callout off"><b>以下环境配置需重建采集进程</b>${s.restart_required.map((k) => `<code>${esc(k)}</code>`).join(" ")}<small>由中台部署管理，运营台不修改。</small></div>` : ""}`;
    const form = box.querySelector("[data-config]");
    const draft = () => Object.fromEntries(OPTIONS.map((x) => [x.key, form.elements[x.key].value === "" ? NaN : Number(form.elements[x.key].value)]));
    const check = () => {
      const d = draft();
      const errors = flashOptionErrors(d, p.id);
      OPTIONS.forEach((x) => { form.querySelector(`[data-err="${x.key}"]`).textContent = errors[x.key] ?? ""; form.elements[x.key].setAttribute("aria-invalid", errors[x.key] ? "true" : "false"); });
      const changed = flashOptionsDiff(o, d, p.id);
      const n = Object.keys(changed).length;
      form.querySelector("[data-save]").disabled = !s.manageable || !n || Object.keys(errors).length > 0;
      form.querySelector("[data-reset]").disabled = !n;
      form.querySelector("[data-save-note]").textContent = !s.manageable ? "没有管理权限，只能查看" : Object.keys(errors).length ? "有参数不在允许范围内" : n ? `改了 ${n} 项，保存时只提交这些` : "未改动";
      return { changed, errors };
    };
    form.oninput = check;
    form.querySelector("[data-reset]").onclick = () => renderConfig();
    form.onsubmit = async (e) => {
      e.preventDefault();
      const { changed, errors } = check();
      if (Object.keys(errors).length || !Object.keys(changed).length) return;
      const lines = Object.entries(changed).map(([k, v]) => { const x = OPTIONS.find((y) => y.key === k); return `<li>${esc(x.label)}：${esc(o[k])} → <b>${esc(v)}</b> ${esc(x.unit)}</li>`; }).join("");
      const shrink = changed.retention_days != null && changed.retention_days < (o.retention_days ?? 0);
      if (!(await confirmAction({ title: `保存${p.name}采集参数`, confirm: "保存", danger: shrink,
        body: `<ul class="dlg-list">${lines}</ul>${shrink ? '<p class="hint"><b>缩短了业务记录保留天数</b>，下一次清理会永久删除更早的快讯，请先备份。</p>' : ""}<p class="hint">${rest ? "采集进程读到新参数后生效，轮询间隔从下一轮检查开始。" : "已有连接的连接参数会重建连接，其他参数在下一次相应动作生效。"}</p>` }))) return;
      const save = form.querySelector("[data-save]");
      save.disabled = true; save.textContent = "保存中…";
      try {
        await api.setPlatform(p.id, s.enabled, changed);
        toast(esc(`${p.name}采集参数已保存`));
      } catch (error) {
        toast(`参数没有保存：${esc(failText(error))}`, { tone: "bad" });
      }
      await loadSettings();
    };
    check();
  }

  // 状态区每 10 秒静默刷新；离开本页或切换平台即停止。
  const poll = () => { if (!alive()) return; pollTimer = setTimeout(async () => { if (!busy) await loadSettings({ quiet: true }); poll(); }, 10000); };
  loadAll();
  poll();
}
