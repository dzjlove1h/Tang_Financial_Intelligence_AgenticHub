// 运营页面：采集总览、来源管理、任务记录、内容统计。数据全部来自数据中台接口。
import { api, invalidate } from "./api.mjs";
import {
  PLATFORMS, LIVE, INTERVALS, JOB_STATUS, TRIGGER, READABILITY, platformOf, nameSp, intervalText, reasonText, stageText,
  sourceOf, sourceState, latestJobBySource, failureByJob, issuesOf, issueReadKey, readMarkOf, splitIssues, pruneReadMarks, reasonRanking, bandOf, platformSummary, leadSentence,
  dailyIngest, readability, successRate, when, duration, time, dayKeys, clock,
  scheduleSummary, isCustom, isScheduled, isFollowing, batchTargets, queueEstimate,
  FLASH, flashStatus, flashStatsOf, hourly, ms, percent,
  BATCH_PLATFORMS, batchView, batchCounts, batchResult, showBatch, batchPlan, batchFailuresOf, batchErrorText, batchWorkerState, skipText, uuid,
} from "./model.mjs";
import { flashPage } from "./flash.mjs";
import { esc, icon, pfIcon, toast, confirmAction, errorText, errorBlock, loading, band, bandAxis, bandLegend, stages } from "./ui.mjs";

export const ui = { issue: null, showRead: false, source: null, job: null, filter: null, platform: "all", query: "", sort: { key: "state", dir: "desc" },
  checked: new Set(), jobStatus: "", jobPlatform: "", statsRange: 14, statsTable: false };

const TONE_CLASS = { bad: "bad", busy: "warn", off: "off", idle: "off", ok: "" };
const COLLECTOR = { weixinmp_v1: "原版采集器", weixinmp_v2: "新版采集器" };
const DAY = 86400000;

// ── 运营数据：来源、平台开关、未解决失败、近 24 小时任务 ──
export async function loadOps() {
  const since = new Date(Date.now() - DAY).toISOString();
  const [rawSources, settings, failures, recent, schedules, flash] = await Promise.all([
    api.sources(), api.settings(), api.failures({ unresolved: true }), api.jobsSince(since),
    api.sources().then((raw) => api.schedules(raw.map((x) => x.id))),
    // 快讯统计：今天（北京时间零点起）给数字，近 24 小时给逐小时新增。读不到时快讯行显示「—」，不影响文章平台。
    Promise.all([api.flashStats().catch(() => null),
      api.flashStats({ start: new Date(Date.now() - DAY).toISOString(), end: new Date().toISOString() }).catch(() => null)]),
  ]);
  const sources = rawSources.map(sourceOf);
  const byId = new Map(sources.map((s) => [s.id, s]));
  const jobs = recent.items;
  const latest = latestJobBySource(jobs);
  // 取消关注的来源不再采集，它们留下的失败不算待处理问题。
  const live = failures.filter((f) => byId.get(f.source_id)?.subscribed !== false);
  const failed = failureByJob(live);
  const issues = issuesOf(live);
  const enabledOf = (platform) => settings.get(platform)?.enabled === true;
  const jobsBySource = new Map();
  for (const job of jobs) (jobsBySource.get(job.source_id) ?? jobsBySource.set(job.source_id, []).get(job.source_id)).push(job);
  // 未解决失败对应的任务可能早于 24 小时，单独记在来源上。
  const failureOfSource = new Map();
  for (const f of failed.values()) if (!failureOfSource.has(f.source_id)) failureOfSource.set(f.source_id, f);
  for (const s of sources) {
    s.schedule = schedules.get(s.id) ?? null;
    const job = latest.get(s.id) ?? (failureOfSource.has(s.id) ? { status: "failed", id: failureOfSource.get(s.id).job_id } : null);
    s.job = job;
    s.failure = job?.status === "failed" ? (failed.get(job.id) ?? failureOfSource.get(s.id)) : null;
    s.state = sourceState(s, { job, failure: s.failure, platformEnabled: enabledOf(s.platform) });
    s.band = bandOf(jobsBySource.get(s.id) ?? [], { paused: !enabledOf(s.platform) && !(jobsBySource.get(s.id)?.length) });
  }
  const summaries = PLATFORMS.map((p) => p.planned ? { ...p, sources: 0 } : {
    ...platformSummary(p, { settings: settings.get(p.id)?.error ? null : settings.get(p.id), sources, jobs, issues }),
    settingsError: settings.get(p.id)?.error ?? null,
    schedule: scheduleSummary(sources.filter((s) => s.platform === p.id), schedules),
    band: bandOf(jobs.filter((j) => j.platform === p.id), { paused: !enabledOf(p.id) }),
  });
  for (const p of summaries.filter((x) => x.flash)) {
    const s = settings.get(p.id);
    p.flashStatus = flashStatus(s?.error ? null : s);
    p.stats = flashStatsOf(flash[0], p.id);
    p.stats24 = flashStatsOf(flash[1], p.id);
  }
  return { sources, byId, settings, schedules, flash, failures: live, issues, jobs, jobsComplete: recent.complete, summaries, loadedAt: Date.now() };
}

// ── 页面骨架与异步加载 ──
let token = 0;
async function page(view, { split = true, skeleton = loading() } = {}, load, render) {
  const mine = ++token;
  view.className = split ? "view split" : "view";
  view.innerHTML = `<section class="pane">${skeleton}</section>${split ? `<aside class="inspector">${loading(3)}</aside>` : ""}`;
  try {
    const data = await load();
    if (mine !== token) return;
    render(data);
  } catch (error) {
    if (mine !== token) return;
    view.className = "view";
    view.innerHTML = `<section class="pane"><div class="head"><div><h1>暂时读不到中台数据</h1><p class="sub">${esc(errorText(error))}</p></div></div>${errorBlock(error)}</section>`;
  }
}
const stale = (mine) => mine !== token;
const here = () => new URLSearchParams(location.hash.split("?")[1] || "");

// 写操作的统一外壳：确认 → 调用 → 提示 → 重绘。
async function act({ title, body, confirm, cancel, danger, run, done, after }) {
  if (!(await confirmAction({ title, body, confirm, cancel, danger }))) return false;
  try {
    const result = await run();
    toast(esc(done(result)));
    after?.();
    return true;
  } catch (error) {
    toast(`${esc(title)}没有成功：${esc(errorText(error))}`, { tone: "bad" });
    return false;
  }
}

// ── 采集总览 ──
export function overview(view, rerender) {
  page(view, {}, loadOverview, (d) => {
    initBatches(view, d, rerender);
    const lead = [...leadSentence(d.summaries.filter((p) => !p.flash)), ...flashLead(d.summaries)].map((p) => `<span class="${p.tone === "ok" ? "" : p.tone === "bad" ? "bad" : "dim"}">${esc(p.text)}</span>`).join("；");
    const marks = readMarks(d);
    pickIssue(d, marks);
    const rows = d.summaries.map((p) => {
      if (p.flash) {
        const s = d.settings.get(p.id);
        return `<tr data-go="#/sources?platform=${p.id}" tabindex="0">
          <td class="main"><span class="with-pf">${pfIcon(p.id, { size: "lg" })}<span>${esc(p.name)}<small>${esc(p.desc ?? "实时快讯")}</small></span></span></td>
          <td><button class="switch" role="switch" data-platform="${p.id}" aria-checked="${p.enabled}" ${s?.manageable ? "" : "disabled"} aria-label="${esc(p.name)}平台开关"></button></td>
          <td class="num"><span class="sample">—</span></td><td class="num"><span class="sample">常驻</span></td>
          <td>${p.stats24 ? hourBand(p.stats24, p.name) : '<span class="sample">读不到统计</span>'}</td>
          <td><span class="tag ${TAG_TONE[p.flashStatus.tone]}">${esc(p.flashStatus.text)}</span><small class="dim">最近心跳 ${s?.heartbeat_at ? when(s.heartbeat_at) : "—"}</small></td>
          <td><a class="btn small ghost" href="#/sources?platform=${p.id}">管理</a></td></tr>`;
      }
      if (p.planned) return `<tr class="planned"><td class="main"><span class="with-pf">${pfIcon(p.id, { size: "lg" })}<span>${esc(p.name)}<small>${esc(p.kind)}</small></span></span></td>
        <td><button class="switch" role="switch" aria-checked="false" disabled aria-label="${esc(p.name)}待接入"></button></td><td class="num">—</td><td class="num">—</td>
        <td><span class="sample">接入后显示</span></td><td><span class="tag planned">待接入</span><small class="dim">采集器开发中</small></td><td></td></tr>`;
      const tag = p.settingsError ? `<span class="tag off">读不到开关</span>` : p.failing ? `<span class="tag bad">${p.failing} 个来源失败</span>`
        : p.enabled ? `<span class="tag ok">开着</span>` : `<span class="tag off">开关关闭</span>`;
      const note = [COLLECTOR[p.collectorType], p.lastSuccess ? `上次成功 ${when(new Date(p.lastSuccess).toISOString())}` : "还没有成功记录"].filter(Boolean).join(" · ");
      return `<tr data-go="#/sources?platform=${p.id}" tabindex="0">
        <td class="main"><span class="with-pf">${pfIcon(p.id, { size: "lg" })}<span>${esc(p.name)}<small>${esc(p.kind)}</small></span></span></td>
        <td><button class="switch" role="switch" data-platform="${p.id}" aria-checked="${p.enabled}" ${p.settingsError ? "disabled" : ""} aria-label="${esc(p.name)}平台开关"></button></td>
        <td class="num">${p.sources}</td><td class="num">${p.manualOnly ? '<span class="sample">仅手动</span>' : `${p.scheduled}${p.schedule?.unified && p.scheduled ? `<small class="dim">${esc(intervalText(p.schedule.unified))}</small>` : ""}`}</td>
        <td>${band(p.band, p.name)}</td><td data-batch-status="${p.id}">${batchStatus(p.id, { tag, note: `<small class="dim">${esc(note)}</small>` })}</td>
        <td data-batch-btn="${p.id}">${batchButton(p)}</td></tr>`;
    }).join("");

    view.innerHTML = `
      <section class="pane">
        <div class="head"><div>
          <h1 class="lead-line">${lead}。</h1>
          <p class="sub">数据截至 ${when(new Date(d.loadedAt).toISOString())}，来自数据中台。<button class="btn small ghost" data-act="reload">${icon("retry")}刷新</button></p></div></div>
        <div class="ov-wide"><div class="ov-issues" data-issues>${issuesBlock(d, marks)}</div>
        <div class="section ov-platforms"><div class="section-head"><h2>平台</h2><span class="note">平台开关按组织设置，关闭后到期任务不再派发</span>
          <div class="tools"><button class="btn small" data-collect-all ${allButtonAttrs()}>${allButtonFace()}</button></div></div>
          <div class="table-wrap"><table class="grid compact t-platforms">
            <thead><tr><th>平台</th><th>开关</th><th class="num">来源</th><th class="num">定时采集</th><th>过去 24 小时${bandAxis(d.summaries.find((p) => p.band)?.band.startHour ?? 0)}</th><th>状态</th><th><span class="sr-only">一键采集</span></th></tr></thead>
            <tbody>${rows}</tbody></table></div>
          <div style="margin-top:10px">${bandLegend}</div>
          ${flashSection(d)}
          <div class="workers" data-batch-worker-box><div class="section-head"><h2>一键采集程序</h2><span class="note">平台表里的「一键采集」由它执行，四个平台共用一个；在 Data_Platform 启动，这里只显示在不在</span></div>
            <div class="worker-list">${batchWorkerRow()}</div></div>
          <div class="workers" data-workers><div class="section-head"><h2>定时采集程序</h2><span class="note">负责到点的定时采集和来源管理里的「立即采集」，按平台在这里启动；没启动时任务只会排队</span></div>
            <div class="worker-list">${loading(2)}</div></div></div></div>
      </section>
      <aside class="inspector" aria-label="详情">${issueInspector(d)}</aside>`;

    bindIssues(view, d, rerender);
    bindRows(view);
    view.querySelectorAll("[data-platform]").forEach((sw) => (sw.onclick = (e) => {
      e.stopPropagation();
      const p = d.summaries.find((x) => x.id === sw.dataset.platform);
      const on = !p.enabled;
      act({
        title: `${on ? "打开" : "关闭"}${nameSp(p.name)}平台开关`, confirm: on ? "打开" : "关闭",
        body: p.flash ? `<p>将${on ? "启用" : "关闭"}独立快讯采集。已保存的快讯仍可查询，暂停状态会保留。</p>` : on ? `<p>打开后，${nameSp(p.name)}已设定时采集的 ${p.scheduled} 个来源会按各自频率派发任务；本机需要运行对应的采集程序才会真正执行。</p><p class="hint">这项操作需要管理员权限。</p>`
          : `<p>关闭后，${nameSp(p.name)}的到期任务不再派发，已经在运行的尝试会继续保存结果。已入库的内容不受影响。</p><p class="hint">这项操作需要管理员权限。</p>`,
        run: () => api.setPlatform(p.id, on), done: () => `${nameSp(p.name)}平台开关已${on ? "打开" : "关闭"}`, after: rerender,
      });
    }));
    view.querySelector('[data-act="retry-group"]')?.addEventListener("click", () => retryGroup(d, rerender));
    bindBatches(view);
    fillQuality(view);
    watchWorkers(view, d);
  });
}

// ── 本机采集程序：每 5 秒刷新一次这块，不重绘整页 ──
const WORKER_TEXT = { running: "运行中", starting: "正在启动", external: "在其他终端运行", crashed: "反复退出，已停止", stopped: "未运行" };
let workerTimer = null;
function watchWorkers(view, d) {
  clearTimeout(workerTimer);
  const box = view.querySelector("[data-workers] .worker-list");
  if (!box) return;
  let n = 0;
  const tick = async () => {
    if (!box.isConnected) return;
    if (n++ % 3 === 2) refreshBatchWorker();
    try { renderWorkers(box, d, await api.workers()); }
    catch (error) { box.innerHTML = `<p class="hint">${error.status === 404 ? "运营台服务是旧版本：重启 scripts/serve-pc.mjs 后可以在这里管理定时采集程序。" : "读不到定时采集程序的状态。"}</p>`; }
    if (box.isConnected) workerTimer = setTimeout(tick, 5000);
  };
  tick();
}

function renderWorkers(box, d, data) {
  if (box.querySelector(":focus")) return; // 正在操作按钮时不打断
  const rows = d.summaries.filter((p) => !p.planned && p.sources > 0).map((p) => {
    const w = data.items.find((x) => x.platform === p.id) ?? { status: "stopped", counts: {}, lines: [] };
    const waiting = d.jobs.filter((j) => j.platform === p.id && ["queued", "retrying"].includes(j.status)).length;
    const facts = w.status === "running" ? [`已运行 ${duration(Date.now() - w.startedAt)}`, w.counts.succeeded || w.counts.failed || w.counts.retrying ? `本次成功 ${w.counts.succeeded}、失败 ${w.counts.failed}、待重试 ${w.counts.retrying}` : "等待领取任务"]
      : w.status === "external" ? [w.allPlatforms ? "跑全部平台，要停请回到那个终端" : `进程 ${w.pid}`]
      : w.status === "crashed" ? ["3 分钟内退出 5 次，看最后一行输出"]
      : waiting ? [`${waiting} 个任务在排队等它`] : [];
    const tone = w.status === "running" || w.status === "external" ? "ok" : w.status === "crashed" || (w.status === "stopped" && waiting) ? "bad" : "off";
    const canStop = w.status === "running" || (w.status === "external" && !w.allPlatforms);
    const last = w.lines?.at(-1)?.text;
    return `<div class="worker-row" data-worker="${p.id}">
      <span class="with-pf">${pfIcon(p.id, { size: "xs" })}<b>${esc(p.name)}</b></span>
      <span class="worker-state"><span class="state ${TONE_CLASS[tone === "ok" ? "ok" : tone === "bad" ? "bad" : "off"]}">${WORKER_TEXT[w.status]}</span>${facts.length ? `<small>${esc(facts.join("，"))}</small>` : ""}</span>
      <span class="worker-log" title="${esc(last ?? "")}">${last ? esc(last) : ""}</span>
      <span>${canStop ? `<button class="btn small ghost" data-worker-act="stop">停止</button>`
        : w.status === "starting" ? '<button class="btn small ghost" disabled>启动中</button>'
        : `<button class="btn small" data-worker-act="start" ${p.enabled ? "" : 'disabled title="平台开关关着，启动了也领不到任务"'}>${icon("play")}启动</button>`}</span></div>`;
  });
  box.innerHTML = rows.join("") || '<p class="hint">还没有可以采集的平台。</p>';
  box.querySelectorAll("[data-worker-act]").forEach((b) => (b.onclick = () => workerAction(box, d, b.closest("[data-worker]").dataset.worker, b.dataset.workerAct)));
}

async function workerAction(box, d, pid, action) {
  const p = d.summaries.find((x) => x.id === pid);
  const ok = await confirmAction(action === "start"
    ? { title: `启动${nameSp(p.name)}定时采集程序`, confirm: "启动",
        body: `<p>启动后它会一直运行，自动领取${nameSp(p.name)}的排队任务和到期的定时任务，一次一个。</p>${pid === "wechat" ? "<p class=\"hint\">需要电脑微信：没打开会自动打开，登录请在手机上确认。原版采集器会把微信切到前台、用鼠标逐个点开公众号，采集期间鼠标会被占用。</p>" : ""}<p class="hint">关掉运营台服务时，它启动的采集程序会一起停止。</p>` }
    : { title: `停止${nameSp(p.name)}定时采集程序`, confirm: "停止", cancel: "继续运行", danger: true,
        body: "<p>正在采的这一个会被中断，中台约 15 分钟后把它标为租约过期并自动重试。排队中的任务留在队列里，下次启动继续。</p>" });
  if (!ok) return;
  try {
    const w = await api.worker(pid, action);
    toast(esc(action === "stop" ? `${nameSp(p.name)}定时采集程序已停止` : `${nameSp(p.name)}定时采集程序${w.status === "external" ? "已在其他终端运行" : "已启动"}${w.weixin === "started" ? "，已打开电脑微信" : w.weixin === "missing" ? "，但没找到电脑微信" : ""}`));
  } catch (error) { toast(esc(`操作没有成功：${errorText(error)}`), { tone: "bad" }); }
  try { renderWorkers(box, d, await api.workers()); } catch { /* 下一轮刷新 */ }
}

// ── 一键采集：全关注采集批次（Data_Platform/docs/008「全关注采集批次」）──
// 每个平台行只有右侧一个「一键采集」按钮，确认后发起本平台的一批：POST /v1/collectors/{platform}/batches。
// 表头的「全部平台一键采集」按平台逐个调用同一个接口，开关关着、没有关注或已有一批在进行的平台跳过，原因写在确认框和这一行的状态里。
// 进度和结果显示在这一行的「状态」列；失败原因在右侧详情栏查看。进度以中台为准：打开总览时读每个平台最近一批
// （刷新后据此恢复），进行中的每 4 秒查一次 GET /v1/collection-batches/{id}。
const BATCH_POLL = 4000;
const batches = {
  gen: 0, view: null, d: null, rerender: null, allRunning: false,
  latest: new Map(), // 平台 → 最近一批（batchView）
  base: new Map(), // 平台 → 没有批次可显示时，状态列原本的标签和说明
  notes: new Map(), // 平台 → 这次会话里的说明：跳过原因、发起失败
  inspect: null, // 右侧详情栏正在看哪个平台的批次
  submitting: new Set(), loading: new Set(), details: new Map(), timers: new Map(), pollErrors: new Map(), painted: new Map(),
  loadErrors: new Map(), // 平台 → 读最近一批时的错误
  workerSeen: new Map(), // 平台 → { online, at }：一键采集程序在不在（来自批次数据的 worker_online 或发起被拒）
  watching: new Set(), // 在这个页面里看到过进行中的批次 ID：结束时提示一次结果
};
const SPIN = '<i class="batch-spin" aria-hidden="true"></i>';
const BATCH_TAG = { ok: "ok", busy: "warn", warn: "warn", bad: "bad", off: "off" };
const articleRows = () => (batches.d?.summaries ?? []).filter((p) => BATCH_PLATFORMS.includes(p.id));
const detailKey = (b) => `${b.id}:${b.failed}:${b.retrying}:${b.skipped}`;

async function loadOverview() {
  const [d, latest] = await Promise.all([loadOps(),
    Promise.all(BATCH_PLATFORMS.map((pf) => api.latestBatch(pf).then(batchView, (error) => ({ error }))))]);
  return { ...d, batches: new Map(BATCH_PLATFORMS.map((pf, i) => [pf, latest[i]])) };
}

function initBatches(view, d, rerender) {
  batches.gen += 1;
  for (const t of batches.timers.values()) clearTimeout(t);
  batches.timers.clear();
  batches.painted.clear();
  Object.assign(batches, { view, d, rerender });
  for (const pf of BATCH_PLATFORMS) {
    const b = d.batches?.get(pf);
    if (b?.error) { batches.loadErrors.set(pf, b.error); continue; } // 读不到时保留这次会话里已知的状态
    batches.loadErrors.delete(pf);
    if (b) batches.latest.set(pf, b); else batches.latest.delete(pf);
    if (b) seeWorker(pf, b.workerOnline);
  }
  for (const [pf, b] of batches.latest) if (b.active) { batches.watching.add(b.id); poll(pf, b.id); }
}

function batchButton(p) {
  const b = batches.latest.get(p.id);
  if (batches.submitting.has(p.id)) return `<button class="btn small ghost" data-collect="${p.id}" disabled aria-busy="true">${SPIN}提交中…</button>`;
  if (b?.active) return `<button class="btn small ghost" data-collect="${p.id}" disabled aria-busy="true" aria-label="${esc(p.name)}一键采集进行中">${SPIN}采集中</button>`;
  const { skip } = batchPlan(p, batches.d.sources, b);
  const busy = batches.allRunning;
  return `<button class="btn small ghost" data-collect="${p.id}" ${skip || busy ? "disabled" : ""} ${skip ? `title="${esc(skip)}"` : ""} aria-label="${esc(p.name)}一键采集${skip ? `：${esc(skip)}` : ""}">${icon("play")}一键采集</button>`;
}

function allPlans() {
  return articleRows().map((p) => ({ p, plan: batchPlan(p, batches.d.sources, batches.latest.get(p.id)) }));
}
function allButtonAttrs() {
  const plans = allPlans();
  const ready = plans.filter((x) => !x.plan.skip);
  const skipped = plans.filter((x) => x.plan.skip).map((x) => `${x.p.name}：${x.plan.skip}`).join("；");
  const title = !ready.length ? `没有可以发起的平台。${skipped}` : skipped ? `会跳过 ${skipped}` : "";
  return `${!ready.length || batches.allRunning || batches.submitting.size ? "disabled" : ""} ${title ? `title="${esc(title)}"` : ""}`;
}
const allButtonFace = () => (batches.allRunning ? `${SPIN}正在逐个发起…` : `${icon("play")}全部平台一键采集`);
function paintAllButton() {
  const btn = batches.view?.querySelector("[data-collect-all]");
  if (!btn) return;
  const holder = document.createElement("div");
  holder.innerHTML = `<button ${allButtonAttrs()}></button>`;
  const fresh = holder.firstChild;
  btn.disabled = fresh.disabled;
  if (fresh.title) btn.title = fresh.title; else btn.removeAttribute("title");
  btn.innerHTML = allButtonFace();
}

// ── 一键采集程序：总览下方一行，显示它在不在（中台只在批次数据里给出）──
function seeWorker(pid, online) {
  batches.workerSeen.set(pid, { online, at: Date.now() });
  paintBatchWorker();
}
function batchWorkerRow() {
  const names = Object.fromEntries(articleRows().map((p) => [p.id, p.name]));
  const w = batchWorkerState(batches.workerSeen, names);
  const tone = TONE_CLASS[w.tone === "ok" ? "ok" : w.tone === "bad" ? "bad" : "off"];
  const icons = BATCH_PLATFORMS.map((pf) => `<span class="${w.offline.includes(pf) || w.unknown.includes(pf) ? "dim-pf" : ""}">${pfIcon(pf, { size: "xs" })}</span>`).join("");
  const how = w.tone === "ok" ? "" : "在 Data_Platform 目录启动 scripts.run_collection_batches 后，这里会自动变成运行中";
  return `<div class="worker-row batch-worker" data-batch-worker="${w.tone}">
    <span class="with-pf batch-worker-pfs" aria-label="公众号、小红书、抖音、X">${icons}</span>
    <span class="worker-state"><span class="state ${tone}">${esc(w.text)}</span><small>${esc(w.note)}</small></span>
    <span class="worker-log" title="${esc(how)}">${esc(how)}</span><span></span></div>`;
}
function paintBatchWorker() {
  const box = batches.view?.querySelector("[data-batch-worker-box] .worker-list");
  if (box) box.innerHTML = batchWorkerRow();
}
// 每 15 秒读一次各平台最近一批（api.latestBatch 有 3 秒缓存），只更新在不在，不动状态列。
async function refreshBatchWorker() {
  const gen = batches.gen;
  invalidate("batches:");
  await Promise.all(BATCH_PLATFORMS.map(async (pf) => {
    try {
      const b = batchView(await api.latestBatch(pf));
      if (gen === batches.gen && b) batches.workerSeen.set(pf, { online: b.workerOnline, at: Date.now() });
    } catch { /* 读不到时保留上次看到的 */ }
  }));
  if (gen === batches.gen) paintBatchWorker();
}

function batchHint(b) {
  if (b.status === "paused") return "平台开关关着，这一批暂停，打开开关后自动继续";
  if (b.status === "worker_offline") return "一键采集程序离线，恢复后自动继续";
  if (b.retrying && b.nextReadyAt) return `下次重试 ${clock(time(b.nextReadyAt))}`;
  return "";
}

// 状态列：进行中显示进度条数；结束 24 小时内显示结果；没有批次时保持原来的标签和说明。
function batchStatus(pid, base) {
  if (base) batches.base.set(pid, base);
  const { tag, note: baseNote } = batches.base.get(pid) ?? { tag: "", note: "" };
  const b = batches.latest.get(pid);
  const shown = b && showBatch(b);
  const note = batches.notes.get(pid);
  const loadError = batches.loadErrors.get(pid);
  const detailable = shown && (b.failed || b.retrying || b.skipped);
  const link = detailable ? `<button class="link-btn" data-batch-open="${pid}" aria-expanded="${batches.inspect === pid}">${b.failed ? `失败原因` : b.retrying ? "重试中的账号" : "跳过的账号"} ›</button>` : "";
  // 按「·」分段，每段内不折行，窄屏时只在段与段之间换行。
  const small = (parts, cls = "dim") => `<small class="${cls} batch-line">${[...parts.filter(Boolean).map((x) => `<span class="seg">${esc(x)}</span>`), ...(link ? [`<span class="seg">${link}</span>`] : [])].join(" · ")}</small>`;
  const resultTag = shown ? `<span class="tag ${BATCH_TAG[b.tone] ?? ""}">${b.active ? `${SPIN}采集中 ${b.done}/${b.total}` : esc(b.text)}</span>` : "";
  if (shown && b.active) {
    const pollError = batches.pollErrors.get(pid);
    return resultTag + small([...batchCounts(b), batchHint(b), pollError ? "进度暂时读不到，稍后自动再试" : ""], b.tone === "bad" ? "bad" : "dim");
  }
  if (note) return (resultTag || tag) + `<small class="batch-line ${note.tone || "dim"}">${esc(note.text)}</small>`;
  if (shown) {
    const what = b.status === "succeeded" ? [`新内容 ${b.stored}，无变化 ${b.unchanged}`] : !b.total ? ["没有关注账号"] : [`成功 ${b.succeeded}`, `失败 ${b.failed}`, b.skipped ? `跳过 ${b.skipped}` : ""];
    return resultTag + small([`一键采集 ${when(b.createdAt)}`, ...what]);
  }
  if (loadError) return tag + `<small class="dim batch-line">读不到最近的一键采集记录：${esc(batchErrorText(loadError) ?? errorText(loadError))}</small>`;
  return tag + baseNote;
}

// 右侧详情栏：这一批的计数、失败的账号和原因、跳过的账号。
function batchInspector(pid) {
  const p = platformOf(pid);
  const b = batches.latest.get(pid);
  if (!b) return `<div data-batch-inspector="${pid}"><div class="insp-head"><h3>${esc(p.name)} · 一键采集</h3><p class="sub">没有找到这一批</p></div></div>`;
  const det = batches.details.get(pid);
  const nameOf = (sid) => batches.d?.byId.get(sid)?.name ?? "未命名来源";
  let list = '<p class="hint">正在从中台读取明细…</p>';
  if (det?.state === "error") list = `<p class="hint">读不到明细：${esc(errorText(det.error))} <button class="btn small ghost" data-batch-reload="${pid}">重新读取</button></p>`;
  else if (det?.state === "ok") {
    const fail = det.rows.map((r) => {
      const facts = [r.stage ? `${stageText(r.stage)}阶段` : "",
        r.status === "failed" ? `已尝试 ${r.attempts} 次` : `等待重试${r.nextRetryAt ? ` ${clock(time(r.nextRetryAt))}` : ""}`,
        r.retryable === true ? "临时故障" : r.retryable === false ? "条件不变时再采也会失败" : ""].filter(Boolean).join(" · ");
      return `<li><b title="${esc(r.name)}">${esc(r.name)}</b><span class="${r.status === "failed" ? "bad" : "warn"}">${esc(r.reason ? reasonText(r.reason) : "原因没有记录")}</span><small>${esc(facts)}${r.reason ? ` · <code>${esc(r.reason)}</code>` : ""}</small></li>`;
    }).join("");
    const skip = det.skipped.map((s) => `<li><b title="${esc(nameOf(s.sourceId))}">${esc(nameOf(s.sourceId))}</b><span>${esc(skipText(s.reason))}</span></li>`).join("");
    list = `${fail ? `<div><div class="label"><span>${b.active ? "失败和重试中的账号" : "失败的账号"} ${det.rows.length} 个</span><span>原因</span></div><ul class="batch-list">${fail}</ul></div>` : ""}
      ${skip ? `<div><div class="label"><span>跳过的账号 ${det.skipped.length} 个</span><span>原因</span></div><ul class="batch-list">${skip}</ul></div>` : ""}
      ${!fail && !skip ? '<p class="hint">没有失败或跳过的账号。</p>' : ""}
      ${det.more ? '<p class="hint">只列出前 200 条，完整记录看「任务记录」。</p>' : ""}`;
  }
  const tone = b.tone === "ok" ? "ok" : b.tone === "bad" ? "" : "warn";
  const hint = batchHint(b);
  return `<div data-batch-inspector="${pid}" class="batch-inspector">
    <div class="insp-head"><h3>${esc(p.name)} · 一键采集</h3><p class="sub">${esc([`${when(b.createdAt)} 发起`, b.elapsedMs != null ? `${b.active ? "已用" : "用时"} ${duration(b.elapsedMs)}` : "", b.collectorType ? COLLECTOR[b.collectorType] ?? "" : ""].filter(Boolean).join(" · "))}</p></div>
    <div class="callout ${tone}"><b>${esc(b.text)}</b>${esc(batchResult(b))}${hint ? `。${esc(hint)}` : ""}</div>
    <dl class="facts"><dt>账号</dt><dd>${b.total} 个</dd>${b.active ? `<dt>排队</dt><dd>${b.queued}</dd><dt>运行</dt><dd>${b.running}</dd>${b.retrying ? `<dt>等待重试</dt><dd>${b.retrying}</dd>` : ""}` : ""}
      <dt>成功</dt><dd>${b.succeeded}${b.succeeded ? `（新内容 ${b.stored}，无变化 ${b.unchanged}）` : ""}</dd><dt>失败</dt><dd>${b.failed}</dd>${b.skipped ? `<dt>跳过</dt><dd>${b.skipped}</dd>` : ""}</dl>
    ${list}
    <p class="hint">失败原因多半要先在中台或本机处理（例如平台登录会话），之后再点这一行的「一键采集」，会对全部关注账号重新采一次。</p></div>`;
}

async function loadDetail(pid) {
  const b = batches.latest.get(pid);
  if (!b) return;
  const key = detailKey(b);
  const cur = batches.details.get(pid);
  if ((cur?.key === key && cur.state !== "error") || batches.loading.has(pid)) return;
  batches.loading.add(pid);
  if (!cur || cur.state === "error" || cur.key.split(":")[0] !== b.id) batches.details.set(pid, { key, state: "loading" });
  paintBatch(pid, true);
  try {
    const [jobs, failures, full] = await Promise.all([
      b.failed ? api.batchJobs(b.id, { status: "failed" }) : { items: [] },
      b.failed || b.retrying ? api.batchFailures(b.id) : [],
      b.skipped && !b.skippedSources ? api.batch(b.id) : null,
    ]);
    const list = Array.isArray(failures) ? failures : [];
    batches.details.set(pid, { key, state: "ok", rows: batchFailuresOf(jobs.items ?? [], list),
      skipped: (full ? batchView(full)?.skippedSources : b.skippedSources) ?? [], more: Boolean(jobs.next_cursor) || list.length >= 200 });
  } catch (error) {
    batches.details.set(pid, { key, state: "error", error });
  } finally {
    batches.loading.delete(pid);
  }
  paintBatch(pid, true);
}

// 右侧详情栏是否还在显示这个平台的批次（点了「需要处理」的卡片后会被换掉）。
function inspecting(pid) {
  if (batches.inspect !== pid) return null;
  const insp = batches.view?.querySelector(".inspector");
  if (insp?.querySelector(`[data-batch-inspector="${pid}"]`)) return insp;
  batches.inspect = null;
  return null;
}

function openInspector(pid) {
  const insp = batches.view?.querySelector(".inspector");
  if (!insp) return;
  batches.inspect = pid;
  ui.issue = null;
  batches.view.querySelectorAll("[data-issue]").forEach((x) => x.setAttribute("aria-selected", "false"));
  insp.innerHTML = batchInspector(pid);
  BATCH_PLATFORMS.forEach((pf) => paintBatch(pf));
  loadDetail(pid);
}

// 只重画这一行的按钮、状态和右侧详情；内容没变时不动 DOM，保住焦点和滚动。
function paintBatch(pid, force = false) {
  const { view, d } = batches;
  const btnCell = view?.querySelector(`[data-batch-btn="${pid}"]`);
  const statusCell = view?.querySelector(`[data-batch-status="${pid}"]`);
  if (!btnCell || !statusCell) return;
  const p = d.summaries.find((x) => x.id === pid);
  const insp = inspecting(pid);
  const button = batchButton(p);
  const status = batchStatus(pid);
  const side = insp ? batchInspector(pid) : "";
  const sig = button + status + side;
  if (!force && batches.painted.get(pid) === sig) return;
  batches.painted.set(pid, sig);
  const active = document.activeElement;
  const keep = active && [btnCell, statusCell, insp].some((n) => n?.contains(active))
    ? ["data-collect", "data-batch-open", "data-batch-reload"].find((a) => active.hasAttribute(a)) : null;
  btnCell.innerHTML = button;
  statusCell.innerHTML = status;
  if (insp) {
    const scroll = insp.scrollTop;
    insp.innerHTML = side;
    insp.scrollTop = scroll;
  }
  if (keep) {
    const next = view.querySelector(`[${keep}="${pid}"]`);
    if (next && !next.disabled) next.focus();
  }
  const b = batches.latest.get(pid);
  if (insp && b && batches.details.get(pid)?.key !== detailKey(b)) loadDetail(pid);
  paintAllButton();
}
const paintAll = () => BATCH_PLATFORMS.forEach((pf) => paintBatch(pf));

function poll(pid, id, delay = BATCH_POLL) {
  clearTimeout(batches.timers.get(pid));
  const gen = batches.gen;
  batches.timers.set(pid, setTimeout(async () => {
    if (gen !== batches.gen || !batches.view?.querySelector(`[data-batch-status="${pid}"]`)) return;
    let next = BATCH_POLL;
    try {
      const b = batchView(await api.batch(id));
      if (gen !== batches.gen || !b) return;
      batches.pollErrors.delete(pid);
      batches.latest.set(pid, b);
      seeWorker(pid, b.workerOnline);
      paintBatch(pid);
      if (!b.active) return finished(pid, b);
    } catch (error) {
      if (gen !== batches.gen) return;
      if (error.status === 404) { batches.latest.delete(pid); paintBatch(pid); return; }
      batches.pollErrors.set(pid, error);
      paintBatch(pid);
      next = Math.min(delay * 2, 30000);
    }
    poll(pid, id, next);
  }, delay));
}

function finished(pid, b) {
  if (!batches.watching.delete(b.id)) return;
  toast(esc(`${nameSp(platformOf(pid).name)}一键采集结束：${batchResult(b)}`), { tone: b.failed ? "bad" : "" });
  invalidate("jobs:", "failures:", "sources", "monitoring", "sjobs:", "batches:");
  // 没有别的批次在跑时整页重读一次，让平台状态、采集带和「需要处理」跟上中台。
  if (![...batches.latest.values()].some((x) => x.active) && !batches.submitting.size && !batches.allRunning) batches.rerender?.();
}

function adopt(pid, b) {
  if (!b) return;
  batches.latest.set(pid, b);
  seeWorker(pid, b.workerOnline);
  batches.details.delete(pid);
  batches.pollErrors.delete(pid);
  if (b.active) { batches.watching.add(b.id); poll(pid, b.id); }
}

// 发起一个平台的一批。每次调用生成新的 operation_id，网络重发由 api.startBatch 沿用同一个值。
async function submitBatch(p) {
  const pid = p.id;
  batches.submitting.add(pid);
  batches.notes.delete(pid);
  paintBatch(pid);
  try {
    const b = batchView(await api.startBatch(pid, uuid()));
    adopt(pid, b);
    return { ok: true, b };
  } catch (error) {
    if (error.code === "batch_in_progress" && error.batchId) {
      try { const b = batchView(await api.batch(error.batchId)); adopt(pid, b); return { ok: true, b, existing: true }; } catch { /* 下面按失败处理 */ }
    }
    if (error.code === "collection_worker_offline") seeWorker(pid, false);
    const text = batchErrorText(error) ?? errorText(error);
    batches.notes.set(pid, { tone: "bad", text: `发起没有成功：${text}` });
    return { ok: false, error, text };
  } finally {
    batches.submitting.delete(pid);
    paintBatch(pid, true);
  }
}

function batchBody(plans) {
  const ready = plans.filter((x) => !x.plan.skip);
  const extras = ({ p, plan }) => [plan.inactive ? `其中 ${plan.inactive} 个已暂停或归档，中台会跳过` : "", plan.busy ? `${plan.busy} 个最近一次任务还没结束，中台会跳过` : "",
    p.id === "douyin" ? "抖音每个账号只尝试一次" : "", p.id === "wechat" && COLLECTOR[p.collectorType] ? `用平台设置的${COLLECTOR[p.collectorType]}` : ""].filter(Boolean);
  const line = (x) => x.plan.skip
    ? `<li class="skip"><b>${esc(x.p.name)}</b>跳过：${esc(x.plan.skip)}</li>`
    : `<li><b>${esc(x.p.name)}</b>${x.plan.followed} 个关注账号${extras(x).map((e) => `；${esc(e)}`).join("")}</li>`;
  const single = plans.length === 1 ? plans[0] : null;
  const wechat = ready.find((x) => x.p.id === "wechat");
  return `<p>${single ? `将对${nameSp(single.p.name)}的 <b>${single.plan.followed} 个关注账号</b>发起一次增量采集` : `按平台逐个发起，每个平台一批，共 <b>${ready.reduce((n, x) => n + x.plan.followed, 0)} 个关注账号</b>`}，每个账号只取最新一条。</p>
    ${single && !extras(single).length ? "" : `<ul class="dlg-list">${single ? extras(single).map((e) => `<li>${esc(e)}</li>`).join("") : plans.map(line).join("")}</ul>`}
    ${wechat ? `<p class="hint"><b>公众号需要电脑微信已登录。</b>${wechat.p.collectorType === "weixinmp_v2" ? "新版采集器在后台只读，不操作微信窗口。" : "原版采集器不占用鼠标，但可能显示微信窗口或抢走焦点。"}</p>` : ""}
    <p class="hint">由一键采集程序执行：同一平台逐个采，不同平台可以同时进行。不改定时设置，不触发 AI 摘要。进度显示在这一行的状态里，刷新页面后从中台恢复。</p>`;
}

async function startOne(pid) {
  const p = batches.d.summaries.find((x) => x.id === pid);
  const plan = batchPlan(p, batches.d.sources, batches.latest.get(pid));
  if (plan.skip) return toast(esc(`${nameSp(p.name)}不能一键采集：${plan.skip}`), { tone: "bad" });
  if (!(await confirmAction({ title: `${nameSp(p.name)}一键采集`, confirm: "开始采集", body: batchBody([{ p, plan }]) }))) return;
  const r = await submitBatch(p);
  if (!r.ok) return toast(esc(`${nameSp(p.name)}一键采集没有发起：${r.text}`), { tone: "bad" });
  toast(esc(r.existing ? `${nameSp(p.name)}已有一批正在进行，显示它的进度` : r.b.active ? `已发起${nameSp(p.name)}一键采集：${r.b.total} 个账号进入名单${r.b.skipped ? `，${r.b.skipped} 个跳过` : ""}` : `${nameSp(p.name)}一键采集：${batchResult(r.b)}`));
}

async function startAll() {
  const plans = allPlans();
  const ready = plans.filter((x) => !x.plan.skip);
  if (!ready.length) return;
  const total = ready.reduce((n, x) => n + x.plan.followed, 0);
  if (!(await confirmAction({ title: `全部平台一键采集，共 ${total} 个关注账号`, confirm: `发起 ${ready.length} 个平台`, body: batchBody(plans) }))) return;
  batches.allRunning = true;
  for (const { p, plan } of plans) if (plan.skip) batches.notes.set(p.id, { tone: "", text: `全部平台一键采集时跳过：${plan.skip}` });
  paintAll();
  const started = [], failed = [];
  try {
    for (const { p } of ready) {
      const r = await submitBatch(p);
      if (r.ok) started.push(`${p.name} ${r.b.total} 个`);
      else failed.push(`${p.name}（${r.text}）`);
    }
  } finally {
    batches.allRunning = false;
    paintAll();
  }
  const skipped = plans.filter((x) => x.plan.skip).map((x) => `${x.p.name}（${x.plan.skip}）`);
  toast(esc([started.length ? `已发起 ${started.length} 个平台：${started.join("、")}` : "没有发起任何平台", skipped.length ? `跳过 ${skipped.join("、")}` : "", failed.length ? `没有成功 ${failed.join("、")}` : ""].filter(Boolean).join("；")),
    { tone: failed.length ? "bad" : "" });
}

// 平台表和右侧详情栏里的按钮都走事件委托：重画后不用重新绑定。
function bindBatches(view) {
  const onClick = (e) => {
    const t = e.target.closest("button");
    if (!t || t.disabled) return;
    const pid = t.dataset.collect ?? t.dataset.batchOpen ?? t.dataset.batchReload;
    if (!pid || !BATCH_PLATFORMS.includes(pid)) return;
    e.stopPropagation();
    if (t.dataset.collect) startOne(pid);
    else if (t.dataset.batchReload) { batches.details.delete(pid); loadDetail(pid); }
    else openInspector(pid);
  };
  view.querySelector(".t-platforms")?.addEventListener("click", onClick);
  view.querySelector(".inspector")?.addEventListener("click", onClick);
  view.querySelector("[data-collect-all]")?.addEventListener("click", (e) => { if (!e.currentTarget.disabled) startAll(); });
  // 整页重绘后，之前在看的批次明细继续显示，并按中台最新计数重新读取。
  if (batches.inspect && batches.latest.has(batches.inspect)) openInspector(batches.inspect);
  else batches.inspect = null;
}

// ── 需要处理：卡片、已读与找回 ──
// 已读只存在这台电脑的浏览器里（localStorage），不调用中台任何写接口。规则见 model.mjs 的 readMarkFor。
const READ_STORE = "lk.pc.issues.read";
function readMarks(d) {
  let stored = {};
  try {
    const raw = JSON.parse(localStorage.getItem(READ_STORE) || "{}");
    if (raw && typeof raw === "object" && !Array.isArray(raw)) stored = raw;
  } catch { /* 读不到就当没有已读 */ }
  // 清掉已失效（出现了更新的失败）或卡片已不在的记录，失效的卡片因此重新出现。
  const marks = pruneReadMarks(stored, d.issues);
  if (JSON.stringify(marks) !== JSON.stringify(stored)) saveReadMarks(marks);
  return marks;
}
function saveReadMarks(marks) {
  try { localStorage.setItem(READ_STORE, JSON.stringify(marks)); } catch { /* 浏览器禁用存储时只在本次页面里生效 */ }
}

// 选中的卡片被藏起来后，改选第一张还在展示的卡片。
function pickIssue(d, marks) {
  const { shown, hidden } = splitIssues(d.issues, marks);
  const visible = ui.showRead ? [...shown, ...hidden] : shown;
  if (!visible.some((i) => i.key === ui.issue)) ui.issue = shown[0]?.key ?? null;
}

const issueTitle = (it) => {
  const many = it.sources.length > 1;
  return `${platformOf(it.platform).name}${many ? ` ${it.sources.length} 个来源` : `：${it.sources[0].name}`}${many ? "：" : " · "}${it.text}`;
};

function issueCard(it, read = false) {
  const title = issueTitle(it);
  return `<div class="issue-item${read ? " is-read" : ""}">
    <button class="issue ${it.retryable ? "warn" : ""}" data-issue="${esc(it.key)}" aria-selected="${ui.issue === it.key}">
      <span class="glyph">${icon("alert")}</span>
      <span><b>${esc(title)}</b><p>${esc(stageText(it.stage) || "采集")}阶段失败，${it.retryable ? "属于临时故障，可以重试" : "条件不变时重试也会失败"}。最近一次 ${when(new Date(it.lastAt).toISOString())}。</p></span>
      <span class="meta">${it.sources.length} 个来源</span></button>
    <button class="btn small ghost issue-read" ${read ? "data-unread" : "data-read"}="${esc(it.key)}" aria-label="${read ? "恢复展示" : "标为已读"}：${esc(title)}"
      title="${read ? "恢复到需要处理列表" : "只在这台电脑上隐藏，不影响中台；之后有更新的失败会重新出现"}">${read ? "恢复" : "已读"}</button></div>`;
}

function issuesBlock(d, marks) {
  const { shown, hidden } = splitIssues(d.issues, marks);
  const count = d.issues.length ? ` · ${shown.length} 项` : "";
  const list = shown.length ? shown.map((it) => issueCard(it)).join("")
    : hidden.length ? `<div class="callout ok issues-empty"><b>需要处理的失败都已标为已读</b>${hidden.length} 项已读，只在这台电脑上隐藏。同一原因出现更新的失败或来源变多时，会重新列在这里。</div>`
    : `<div class="callout ai" style="background:var(--ok-soft)"><b style="color:var(--ok)">没有未解决的采集失败</b>出现失败后会按原因合并列在这里。</div>`;
  const restore = hidden.length ? `<div class="issues-read">
      <button class="btn small ghost" data-act="toggle-read" aria-expanded="${ui.showRead}" aria-controls="issues-read-list">${ui.showRead ? `收起已读 ${hidden.length} 项` : `显示已读 ${hidden.length} 项`}</button>
      <button class="btn small ghost" data-act="restore-all">全部恢复</button></div>
    ${ui.showRead ? `<div class="issues read-list" id="issues-read-list" role="group" aria-label="已读的失败">${hidden.map((it) => issueCard(it, true)).join("")}</div>` : ""}` : "";
  return `<div class="section-head"><h2>需要处理</h2><span class="note" data-issue-count>未解决的失败，同平台同原因合并${count}</span>
      <div class="tools"><a class="btn small ghost" href="#/sources?filter=issue">在来源管理里查看 ${icon("right")}</a></div></div>
    <div class="issues">${list}</div>${restore}`;
}

// 局部重绘「需要处理」和右侧检查器，不重新请求中台，键盘焦点落到合理的位置。
function paintIssues(view, d, rerender, focus = []) {
  const box = view.querySelector("[data-issues]");
  if (!box) return;
  const marks = readMarks(d);
  const before = ui.issue;
  pickIssue(d, marks);
  box.innerHTML = issuesBlock(d, marks);
  const insp = view.querySelector(".inspector");
  if (insp && before !== ui.issue) {
    insp.innerHTML = issueInspector(d);
    insp.querySelector('[data-act="retry-group"]')?.addEventListener("click", () => retryGroup(d, rerender));
    fillQuality(view);
  }
  bindIssues(view, d, rerender);
  for (const sel of focus) {
    const node = typeof sel === "function" ? sel(box) : box.querySelector(sel);
    if (node) { node.focus(); break; }
  }
}

function bindIssues(view, d, rerender) {
  const box = view.querySelector("[data-issues]");
  if (!box) return;
  const byKey = (key) => d.issues.find((i) => i.key === key);
  box.querySelectorAll("[data-issue]").forEach((b) => (b.onclick = () => {
    const key = b.dataset.issue;
    if (ui.issue === key) return;
    const insp = view.querySelector(".inspector");
    ui.issue = key;
    box.querySelectorAll("[data-issue]").forEach((x) => x.setAttribute("aria-selected", String(x.dataset.issue === key)));
    if (insp) {
      insp.innerHTML = issueInspector(d);
      insp.querySelector('[data-act="retry-group"]')?.addEventListener("click", () => retryGroup(d, rerender));
    }
  }));
  box.querySelectorAll("[data-read]").forEach((b) => (b.onclick = () => {
    const it = byKey(b.dataset.read);
    if (!it) return;
    const cards = [...box.querySelectorAll(".issues:not(.read-list) [data-read]")].map((x) => x.dataset.read);
    const next = cards[cards.indexOf(it.key) + 1] ?? cards[cards.indexOf(it.key) - 1];
    const marks = readMarks(d);
    marks[issueReadKey(it)] = readMarkOf(it);
    saveReadMarks(marks);
    paintIssues(view, d, rerender, [next ? `[data-read="${CSS.escape(next)}"]` : null, '[data-act="toggle-read"]'].filter(Boolean));
    toast(esc(`已标为已读：${issueTitle(it)}。之后有更新的失败会重新出现。`));
  }));
  const restore = (items) => {
    const marks = readMarks(d);
    for (const it of items) {
      delete marks[issueReadKey(it)];
      if (it.sources.length === 1) delete marks[`${it.platform}|${it.reason ?? ""}`];
    }
    saveReadMarks(marks);
  };
  box.querySelectorAll("[data-unread]").forEach((b) => (b.onclick = () => {
    const it = byKey(b.dataset.unread);
    if (!it) return;
    restore([it]);
    paintIssues(view, d, rerender, ["[data-unread]", '[data-act="toggle-read"]', `[data-issue="${CSS.escape(it.key)}"]`]);
    toast(esc(`已恢复：${issueTitle(it)}`));
  }));
  box.querySelector('[data-act="toggle-read"]')?.addEventListener("click", () => {
    ui.showRead = !ui.showRead;
    paintIssues(view, d, rerender, ['[data-act="toggle-read"]']);
  });
  box.querySelector('[data-act="restore-all"]')?.addEventListener("click", () => {
    const { hidden } = splitIssues(d.issues, readMarks(d));
    restore(hidden);
    ui.showRead = false;
    paintIssues(view, d, rerender, ["[data-issue]"]);
    toast(esc(`已恢复 ${hidden.length} 项`));
  });
}

function issueInspector(d) {
  const it = d.issues.find((i) => i.key === ui.issue);
  if (!it) return qualityPanel(d);
  const p = platformOf(it.platform);
  const top = it.sources[0];
  return `
    <div class="insp-head"><h3>${esc(p.name)} ${it.sources.length} 个来源</h3><p class="sub">同一原因：${esc(it.text)}</p></div>
    <div class="callout ${it.retryable ? "warn" : ""}"><b>${esc(stageText(it.stage) || "采集")}阶段失败</b>${it.retryable ? "中台判定为临时故障，可以手动重试。" : "中台判定为不可自动重试：先处理原因（例如账号状态、本机登录），再重试。"}
      <small class="code">原因代码 ${esc(it.reason || "无")}</small></div>
    <div><div class="label"><span>受影响的来源</span><span>最近失败</span></div>
      <ul class="attempts">${it.sources.slice(0, 8).map((s) => `<li><span class="no">${s.attempt || 1}</span><span>${esc(s.name)}<small>第 ${s.attempt || 1} 次尝试失败</small></span>
        <a class="btn small ghost" href="#/sources?platform=${it.platform}&source=${s.id}">${when(new Date(s.at).toISOString())}</a></li>`).join("")}
      ${it.sources.length > 8 ? `<li><span class="no">…</span><span>另 ${it.sources.length - 8} 个来源同样失败<small>在来源管理里按“需要处理”查看</small></span></li>` : ""}</ul></div>
    <div><div class="label"><span>最近一次尝试的阶段耗时</span><span>${esc(top.name)}</span></div>${stages(top.stages, { failedStage: it.stage })}</div>
    <div class="insp-actions"><a class="btn" href="#/sources?platform=${it.platform}&filter=issue">逐个查看</a>
      <button class="btn primary" data-act="retry-group">${icon("retry")}重试这 ${it.sources.length} 个任务</button></div>`;
}

function qualityPanel(d) {
  return `<div class="insp-head"><h3>内容质量</h3><p class="sub">来自中台监控汇总</p></div><div data-quality>${loading(3)}</div>`;
}
async function fillQuality(view) {
  const box = view.querySelector("[data-quality]");
  if (!box) return;
  try {
    const q = (await api.monitoring()).quality ?? {};
    const pct = (v) => (v == null || !Number.isFinite(Number(v)) ? "—" : `${Math.round(Number(v) * 100)}%`);
    box.outerHTML = `<dl class="facts"><dt>内容总数</dt><dd>${q.content_count ?? "—"} 篇</dd><dt>详情成功率</dt><dd>${pct(q.detail_success_ratio)}</dd>
      <dt>有全文</dt><dd>${pct(q.full_text_ratio)}</dd><dt>AI 摘要成功</dt><dd>${pct(q.ai_success_ratio)}</dd>
      <dt>待处理发现</dt><dd>${q.pending ?? "—"}</dd><dt>最新入库</dt><dd>${q.freshest_collected_at ? when(q.freshest_collected_at) : "—"}</dd></dl>`;
  } catch (error) { box.outerHTML = errorBlock(error, { retry: false }); }
}
export const afterOverview = fillQuality;

async function retryGroup(d, rerender) {
  const it = d.issues.find((i) => i.key === ui.issue);
  if (!it) return;
  const ok = await confirmAction({ title: `重试 ${it.sources.length} 个失败任务`, confirm: "全部重试",
    body: `<p>会为下面每个来源重投最近一次失败的任务，保留原有尝试记录。${it.retryable ? "" : "<b>中台判定这类失败不会自动恢复</b>，原因没处理时重试多半还会失败。"}</p>
      <p class="hint">${it.sources.slice(0, 6).map((s) => esc(s.name)).join("、")}${it.sources.length > 6 ? ` 等 ${it.sources.length} 个` : ""}</p>` });
  if (!ok) return;
  let done = 0;
  const errors = [];
  for (const s of it.sources) {
    try { await api.retry(s.id, s.jobId); done += 1; } catch (error) { errors.push(errorText(error)); }
  }
  invalidate("failures:");
  toast(errors.length ? `已重投 ${done} 个，${errors.length} 个没有成功：${esc(errors[0])}` : `已重投 ${done} 个任务`, { tone: errors.length ? "bad" : "" });
  rerender();
}

// ── 来源管理 ──
const STATE_FILTERS = [["issue", "需要处理", (s) => ["bad", "busy"].includes(s.state.tone)], ["all", "全部", isFollowing],
  ["scheduled", "定时采集", isScheduled], ["idle", "未设定时", (s) => s.status === "active" && isFollowing(s) && !isScheduled(s)],
  ["paused", "已暂停", (s) => s.status !== "active" && isFollowing(s)], ["unfollowed", "已取消关注", (s) => !isFollowing(s)]];

export function sourcesPage(view, rerender, params, fresh) {
  if (fresh) {
    ui.platform = params.get("platform") || "all";
    ui.filter = params.get("filter") || null;
    if (params.get("source")) ui.source = params.get("source");
  }
  const p = ui.platform !== "all" ? platformOf(ui.platform) : null;
  if (p?.flash) { ++token; return flashPage(view, p); }
  page(view, {}, loadOps, (d) => {
    const scoped = d.sources.filter((s) => !p || s.platform === p.id);
    const counts = Object.fromEntries(STATE_FILTERS.map(([k, , f]) => [k, scoped.filter(f).length]));
    ui.filter ??= counts.issue ? "issue" : "all";
    const test = STATE_FILTERS.find(([k]) => k === ui.filter)?.[2] ?? (() => true);
    const q = ui.query.trim().toLowerCase();
    let list = scoped.filter((s) => test(s) && (!q || s.name.toLowerCase().includes(q) || s.handle.toLowerCase().includes(q)));
    const { key, dir } = ui.sort;
    const val = (s) => key === "state" ? s.state.rank * 1e13 + (time(s.lastSuccess) ?? 0) : key === "name" ? s.name : key === "content" ? s.contentCount : time(s.lastSuccess) ?? 0;
    list = list.sort((a, b) => (val(a) > val(b) ? 1 : val(a) < val(b) ? -1 : 0) * (dir === "asc" ? 1 : -1));
    if (!list.some((s) => s.id === ui.source)) ui.source = list[0]?.id ?? null;
    for (const id of ui.checked) if (!d.byId.has(id)) ui.checked.delete(id);

    const th = (k, label, cls = "") => `<th class="${cls}" aria-sort="${ui.sort.key === k ? (ui.sort.dir === "asc" ? "ascending" : "descending") : "none"}"><button data-sort="${k}">${label}</button></th>`;
    const summary = p && !p.planned ? d.summaries.find((x) => x.id === p.id) : null;
    const body = p?.planned
      ? `<div class="empty"><b>${esc(p.name)}还没有接入</b>采集器开发完成后，可以在这里添加来源、设置频率。快讯类来源通常需要分钟级频率。</div>`
      : list.length ? `<div class="table-wrap"><table class="grid t-sources">
        <thead><tr><th style="width:36px"><input type="checkbox" aria-label="全选当前列表" id="all" ${list.every((s) => ui.checked.has(s.id)) ? "checked" : ""}></th>${th("name", "来源")}${th("state", "状态")}<th>采集</th><th>过去 24 小时</th>${th("content", "内容", "num")}${th("last", "上次成功")}</tr></thead>
        <tbody>${list.map((s) => `<tr data-source="${s.id}" aria-selected="${ui.source === s.id}" tabindex="0">
          <td><input type="checkbox" data-check="${s.id}" aria-label="选择${esc(s.name)}" ${ui.checked.has(s.id) ? "checked" : ""}></td>
          <td class="main">${esc(s.name)}<small class="pf-line">${pfIcon(s.platform, { size: "xs" })}${esc(platformOf(s.platform).name)} · ${s.scopeText}</small></td>
          <td><span class="state ${TONE_CLASS[s.state.tone]}">${esc(s.state.text)}</span></td>
          <td>${cadenceCell(s, d)}</td><td>${band(s.band, s.name)}</td>
          <td class="num">${s.contentCount}</td><td>${s.lastSuccess ? when(s.lastSuccess) : '<span class="sample">还没有</span>'}</td></tr>`).join("")}</tbody></table></div>`
      : `<div class="empty"><b>没有符合条件的来源</b><button class="btn small" data-clear>清除筛选</button></div>`;

    view.innerHTML = `
      <section class="pane">
        <div class="head"><div><h1>${p ? `${esc(p.name)}来源` : "来源管理"}</h1>
          <p class="sub">${summary ? `${summary.sources} 个关注中的来源，${summary.scheduled} 个设了定时采集；平台开关${summary.enabled ? "开着" : "关着"}。${summary.unfollowed ? `另有 ${summary.unfollowed} 个已取消关注。` : ""}` : `关注中 ${d.sources.filter(isFollowing).length} 个来源。频率按来源设置，可设 5 分钟到 7 天。`}</p></div></div>
        <div class="section-head" style="margin-bottom:12px">
          <div class="chips" role="group" aria-label="状态筛选">${STATE_FILTERS.map(([k, label]) => `<button class="chip" data-filter="${k}" aria-pressed="${ui.filter === k}">${label}<span class="n">${counts[k]}</span></button>`).join("")}</div>
          <div class="tools">
            <select class="select" id="pf" aria-label="平台"><option value="all">全部平台</option>${PLATFORMS.map((x) => `<option value="${x.id}" ${ui.platform === x.id ? "selected" : ""}>${esc(x.name)}${x.planned ? "（待接入）" : ""}</option>`).join("")}</select>
            <label class="field">${icon("search")}<input id="q" placeholder="搜索名称或账号" value="${esc(ui.query)}" aria-label="搜索来源"></label></div></div>
        ${p?.planned ? "" : cadencePanel(d, p)}
        ${body}
        ${ui.checked.size ? `<div class="bulk" role="region" aria-label="批量操作"><b>已选 ${ui.checked.size} 个来源</b>
          <select class="select" id="bulk-int" aria-label="批量设置频率">${INTERVALS.map(([v, l]) => `<option value="${v}" ${v === 3600 ? "selected" : ""}>${l}</option>`).join("")}</select>
          <button class="btn ghost" data-act="bulk-cancel">取消选择</button>${[...ui.checked].some((id) => d.byId.get(id) && isFollowing(d.byId.get(id))) ? '<button class="btn ghost" data-act="bulk-unfollow">取消关注</button>' : ""}<button class="btn primary" data-act="bulk-apply">设为定时采集</button></div>` : ""}
      </section>
      <aside class="inspector" aria-label="来源详情" data-inspector>${p?.planned ? plannedInspector(p) : ui.source ? loading(4) : '<div class="empty"><b>选择一个来源</b>右侧会显示它的采集情况</div>'}</aside>`;

    view.querySelectorAll("[data-filter]").forEach((b) => (b.onclick = () => { ui.filter = b.dataset.filter; rerender(); }));
    view.querySelectorAll("[data-sort]").forEach((b) => (b.onclick = () => {
      const k = b.dataset.sort; ui.sort = { key: k, dir: ui.sort.key === k && ui.sort.dir === "desc" ? "asc" : "desc" }; rerender();
    }));
    view.querySelector("#pf").onchange = (e) => { ui.platform = e.target.value; location.hash = e.target.value === "all" ? "#/sources" : `#/sources?platform=${e.target.value}`; };
    const input = view.querySelector("#q");
    input.oninput = () => { ui.query = input.value; rerender(); };
    if (document.activeElement === document.body && ui.query) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
    view.querySelector("[data-clear]")?.addEventListener("click", () => { ui.query = ""; ui.filter = "all"; rerender(); });
    view.querySelectorAll("[data-source]").forEach((tr) => {
      const pick = (e) => { if (e.target.closest("input")) return; ui.source = tr.dataset.source; selectRow(view, tr); fillSource(view, d, rerender); };
      tr.onclick = pick; tr.onkeydown = (e) => e.key === "Enter" && pick(e);
    });
    view.querySelectorAll("[data-check]").forEach((c) => (c.onchange = () => { c.checked ? ui.checked.add(c.dataset.check) : ui.checked.delete(c.dataset.check); rerender(); }));
    view.querySelector("#all")?.addEventListener("change", (e) => { list.forEach((s) => (e.target.checked ? ui.checked.add(s.id) : ui.checked.delete(s.id))); rerender(); });
    view.querySelector('[data-act="bulk-cancel"]')?.addEventListener("click", () => { ui.checked.clear(); rerender(); });
    view.querySelector('[data-act="bulk-apply"]')?.addEventListener("click", () => bulkSchedule(view, d, rerender));
    view.querySelector('[data-act="bulk-unfollow"]')?.addEventListener("click", () => bulkUnfollow(d, rerender));
    bindCadence(view, d, rerender);
    if (!p?.planned && ui.source) fillSource(view, d, rerender);
  });
}

// 表格里的「采集」列：实际频率、下次排队时间、是否单独设置。
function cadenceCell(s, d) {
  if (platformOf(s.platform).manualOnly) return '<span class="sample">仅手动</span>';
  const q = s.schedule;
  if (!q || q.error) return '<span class="sample">读不到</span>';
  if (!q.enabled) return '<span class="sample">手动</span>';
  if (s.status !== "active") return `<span class="sample">${esc(intervalText(q.interval))}，来源已暂停</span>`;
  const unified = d.summaries.find((x) => x.id === s.platform)?.schedule?.unified;
  return `<span class="cad-cell">${esc(intervalText(q.interval))}${isCustom(q, unified) ? '<span class="tag custom" title="和平台统一频率不同">单独</span>' : ""}</span>
    ${q.next ? `<small class="dim">下次 ${esc(when(q.next))}</small>` : ""}`;
}

// ── 统一定时：按平台把同一个频率写到全部来源，保存后一起到期、按队列逐个采集 ──
function cadencePanel(d, p) {
  const rows = (p ? [d.summaries.find((x) => x.id === p.id)] : d.summaries.filter((x) => !x.planned && x.sources > 0)).filter(Boolean);
  if (!rows.length) return "";
  return `<section class="cadence" aria-label="统一定时">
    <div class="cad-head"><h2>统一定时</h2><p>每个平台选一个频率，一次写到这个平台的全部来源。保存后这批来源同时到期，中台按到期顺序排队，同一平台一次只跑一个任务。单个来源点开后在右侧单独改。</p></div>
    ${rows.map((x) => cadenceRow(x)).join("")}</section>`;
}

function cadenceRow(x) {
  const q = x.schedule;
  const head = `<span class="with-pf">${pfIcon(x.id)}<b>${esc(x.name)}</b></span>`;
  if (x.manualOnly) return `<div class="cad-row manual">${head}<span class="cad-now">${q.total} 个来源，只支持手动采集，中台不接受抖音定时任务。</span></div>`;
  const parts = [q.same ? `${q.same} 个${esc(intervalText(q.unified))}` : "", q.custom ? `${q.custom} 个单独设置` : "",
    q.off ? `${q.off} 个未定时` : "", q.unknown ? `${q.unknown} 个读不到设置` : "", q.inactive ? `${q.inactive} 个已暂停` : ""].filter(Boolean);
  const pick = q.unified ?? 3600;
  return `<div class="cad-row" data-cad="${x.id}">${head}
    <span class="cad-now">${q.total} 个来源：${parts.join("，") || "还没有来源"}${x.enabled ? "" : '<span class="tag off">平台开关关闭</span>'}</span>
    <span class="cad-tools">
      <select class="select" data-cad-int aria-label="${esc(x.name)}统一频率">${INTERVALS.map(([v, l]) => `<option value="${v}" ${v === pick ? "selected" : ""}>${l}</option>`).join("")}</select>
      ${q.custom ? `<label class="cad-keep"><input type="checkbox" data-cad-keep checked>保留 ${q.custom} 个单独设置的</label>` : ""}
      <button class="btn small primary" data-cad-apply></button>
      ${x.scheduled ? '<button class="btn small ghost" data-cad-off>全部停用</button>' : ""}</span></div>`;
}

function bindCadence(view, d, rerender) {
  view.querySelectorAll("[data-cad]").forEach((row) => {
    const pid = row.dataset.cad;
    const summary = d.summaries.find((x) => x.id === pid);
    const mine = d.sources.filter((s) => s.platform === pid);
    const select = row.querySelector("[data-cad-int]");
    const keep = row.querySelector("[data-cad-keep]");
    const apply = row.querySelector("[data-cad-apply]");
    const plan = () => {
      const interval = Number(select.value);
      return { interval, targets: batchTargets(mine, d.schedules, { interval, keepCustom: keep?.checked ?? true, unified: summary.schedule.unified }) };
    };
    const label = () => {
      const { targets } = plan();
      apply.disabled = !targets.length;
      apply.textContent = targets.length ? `应用到 ${targets.length} 个来源` : "已是这个频率";
    };
    select.onchange = label;
    if (keep) keep.onchange = label;
    label();
    apply.onclick = () => applyCadence(row, d, summary, plan(), rerender);
    row.querySelector("[data-cad-off]")?.addEventListener("click", () => {
      const targets = batchTargets(mine, d.schedules, { enabled: false, keepCustom: false });
      runCadence(row, {
        title: `停用${mid(summary.name)}全部定时采集`, confirm: "全部停用", danger: true,
        body: `<p>会关掉 ${targets.length} 个来源的定时采集，之后只能手动点「立即采集一次」。频率记录保留，下次统一设置时可以重新打开。</p>`,
        targets, write: (s) => api.setSchedule(s.id, { enabled: false, interval: s.schedule.interval ?? 3600 }),
        done: (n) => `已停用 ${n} 个来源的定时采集`, rerender,
      });
    });
  });
}

// 平台名夹在中文里：拉丁字母开头的前后都留空格（「32 个 X 来源」）。
const mid = (name) => (/^[A-Za-z]/.test(name) ? ` ${nameSp(name)}` : nameSp(name));

function applyCadence(row, d, summary, { interval, targets }, rerender) {
  const q = summary.schedule;
  const skipped = q.custom && row.querySelector("[data-cad-keep]")?.checked ? q.custom : 0;
  const due = Date.now() + interval * 1000;
  const dueText = interval >= 86400 ? `在${when(new Date(due).toISOString())}` : `约 ${clock(due)} `;
  const est = queueEstimate(d.jobs, summary.id, targets.length + (q.same && q.unified === interval ? q.same : 0));
  const lines = [
    `<p>会把 <b>${targets.length}</b> 个${esc(mid(summary.name))}来源改为<b>${esc(intervalText(interval))}</b>采集一次${skipped ? `，保留 ${skipped} 个单独设置的来源不动` : ""}。</p>`,
    `<p>保存后这些来源${esc(dueText)}一起到期，中台按到期顺序排队，同一平台一次只跑一个任务，跑完一个再领下一个。${est ? `按最近 ${est.sample} 次成功任务平均每个 ${esc(duration(est.avgMs))}，一轮约 ${esc(duration(est.totalMs))}。` : ""}</p>`,
    est && est.totalMs > interval * 1000 ? `<p class="hint"><b>一轮跑完的时间比频率还长</b>，排在后面的来源实际间隔会被拉长，可以考虑放宽频率。</p>` : "",
    summary.enabled ? "" : `<p class="hint">${esc(nameSp(summary.name))}平台开关关着，要打开后才会派发。</p>`,
    q.unknown ? `<p class="hint">${q.unknown} 个来源读不到当前设置，这次跳过。</p>` : "",
  ];
  runCadence(row, { title: `统一设置${mid(summary.name)}定时采集`, confirm: "全部保存", body: lines.join(""), targets,
    write: (s) => api.setSchedule(s.id, { enabled: true, interval }), done: (n) => `已把 ${n} 个来源设为${intervalText(interval)}`, rerender });
}

// 逐个写入（中台没有批量接口），按钮上显示进度；个别失败不会中断其余来源。
async function runCadence(row, { title, body, confirm, danger, targets, write, done, rerender }) {
  if (!targets.length || !(await confirmAction({ title, body, confirm, danger }))) return;
  const controls = row.querySelectorAll("select, input, button");
  controls.forEach((c) => (c.disabled = true));
  const apply = row.querySelector("[data-cad-apply]");
  let ok = 0;
  const errors = [];
  for (const [i, s] of targets.entries()) {
    if (apply) apply.textContent = `保存中 ${i + 1}/${targets.length}`;
    try { await write(s); ok += 1; } catch (error) { errors.push(`${s.name}：${errorText(error)}`); }
  }
  toast(errors.length ? `${esc(done(ok))}，${errors.length} 个没有成功。${esc(errors[0])}` : esc(done(ok)), { tone: errors.length ? "bad" : "" });
  rerender();
}

function selectRow(view, tr) {
  view.querySelectorAll("[data-source]").forEach((r) => r.setAttribute("aria-selected", r === tr));
}

// ── 实时快讯在总览里的部分；管理页在 flash.mjs ──
const TAG_TONE = { ok: "ok", busy: "warn", bad: "bad", off: "off" };

// 首屏一句话里的快讯：异常的单独说，运行中的合并说。
function flashLead(summaries) {
  const flash = summaries.filter((p) => p.flash && p.flashStatus);
  const parts = flash.filter((p) => p.flashStatus.tone === "bad").map((p) => ({ text: `${p.name}${p.flashStatus.text}`, tone: "bad" }));
  const ok = flash.filter((p) => p.flashStatus.tone === "ok");
  if (ok.length) parts.push({ text: `${ok.map((p) => p.name).join("、")}实时采集中`, tone: "ok" });
  const other = flash.filter((p) => ["off", "busy"].includes(p.flashStatus.tone));
  if (other.length) parts.push({ text: other.map((p) => `${p.name}${p.flashStatus.text}`).join("、"), tone: "off" });
  return parts;
}

// 平台表里快讯行的「过去 24 小时」：逐小时新增条数。
function hourBand(stats, name) {
  const bars = hourly(stats, { hours: 24 });
  const peak = Math.max(1, ...bars.map((b) => b.added));
  return `<span class="flash-band" role="img" aria-label="${esc(name)}过去 24 小时共新增 ${stats.added ?? 0} 条">${bars.map((b) => `<i style="--h:${Math.round((b.added / peak) * 100)}" class="${b.added ? "" : "zero"}" data-tip="${esc(clock(b.at))} 起 1 小时新增 ${b.added} 条"></i>`).join("")}</span>`;
}

// 三路快讯的运行指标：今日新增、重点与占比、最近接收、运行状态、入库耗时、失败及异常。方程式新闻上游不提供重点，显示「不提供」而不是 0。
function flashSection(d) {
  const rows = d.summaries.filter((p) => p.flash).map((p) => {
    const s = d.settings.get(p.id);
    const t = p.stats;
    const n = (v) => (v == null ? "—" : v.toLocaleString("zh-CN"));
    return `<tr data-go="#/sources?platform=${p.id}" tabindex="0">
      <td class="main"><span class="with-pf">${pfIcon(p.id)}<span>${esc(p.name)}</span></span></td>
      <td><span class="tag ${TAG_TONE[p.flashStatus.tone]}">${esc(p.flashStatus.text)}</span></td>
      <td class="num">${n(t?.today)}</td>
      <td class="num">${p.rest ? '<span class="sample">不提供</span>' : `${n(t?.important)}<small class="dim">${percent(t?.important_ratio)}</small>`}</td>
      <td>${s?.received_at ? when(s.received_at) : "—"}</td>
      <td class="num">${ms(t?.p95_ms)}<small class="dim">P50 ${ms(t?.p50_ms)}</small></td>
      <td class="num">${t ? `${n(t.failures)}<small class="dim">未结 ${n(t.unresolved)}</small>` : "—"}</td></tr>`;
  }).join("");
  return `<div class="section flash-ov"><div class="section-head"><h2>实时快讯</h2><span class="note">中台常驻进程独立采集，不进文章任务队列，关闭运营台不影响</span></div>
    <div class="table-wrap"><table class="grid compact t-flash"><thead><tr><th>平台</th><th>运行状态</th><th class="num">今日新增</th><th class="num">重点及占比</th><th>最近接收</th><th class="num">入库耗时 P95</th><th class="num">今日失败</th></tr></thead>
    <tbody>${rows}</tbody></table></div></div>`;
}

function plannedInspector(p) {
  return `<div class="insp-head"><h3>${esc(p.name)}</h3><p class="sub">${esc(p.kind)} · 待接入</p></div>
    <div class="callout off"><b>采集器开发中</b>接入后会出现在平台列表、采集带和统计里，不需要改页面结构。</div>
    <dl class="facts"><dt>内容类型</dt><dd>短快讯，通常一条一两百字</dd><dt>建议频率</dt><dd>每 1 到 5 分钟</dd></dl>`;
}

let sourceToken = 0;
async function fillSource(view, d, rerender) {
  const box = view.querySelector("[data-inspector]");
  const s = d.byId.get(ui.source);
  if (!box || !s) return;
  const mine = ++sourceToken;
  const p = platformOf(s.platform);
  const platformOn = d.settings.get(s.platform)?.enabled === true;
  box.innerHTML = `<div class="insp-head"><h3>${esc(s.name)}</h3><p class="sub pf-line">${pfIcon(s.platform, { size: "xs" })}${esc(p.name)} · ${s.scopeText}来源${s.handle ? ` · @${esc(s.handle)}` : ""}</p></div>${loading(4)}`;
  let schedule, jobs, detail;
  try {
    [schedule, jobs] = await Promise.all([api.schedule(s.id), api.sourceJobs(s.id)]);
    const last = jobs[0];
    if (last) detail = await api.job(s.id, last.id).catch(() => null);
  } catch (error) {
    if (mine === sourceToken) box.innerHTML = `<div class="insp-head"><h3>${esc(s.name)}</h3></div>${errorBlock(error, { retry: false })}`;
    return;
  }
  if (mine !== sourceToken || view.querySelector("[data-inspector]") !== box) return;
  const last = jobs[0];
  const attempt = detail?.attempt_history?.at(-1);
  const err = attempt?.errors?.[0];
  const interval = schedule.interval_seconds;
  const manualOnly = p.manualOnly === true;
  const following = isFollowing(s);
  const unified = d.summaries.find((x) => x.id === s.platform)?.schedule?.unified;
  const custom = isCustom({ enabled: schedule.enabled, interval }, unified);
  const options = INTERVALS.some(([v]) => v === interval) || !interval ? INTERVALS : [[interval, intervalText(interval)], ...INTERVALS];
  const callout = !following ? `<div class="callout off"><b>已取消关注</b>不再采集这个来源，已采集的 ${s.contentCount} 篇内容保留，阅读里还能看到。重新关注后按原来的频率继续。</div>`
    : s.status !== "active" ? `<div class="callout off"><b>${esc(s.state.text)}</b>暂停或归档的来源不会派发任务。</div>`
    : last?.status === "failed" ? `<div class="callout ${err?.retryable ? "warn" : ""}"><b>${esc(err ? reasonText(err.reason) : "最近一次采集失败")}</b>${esc(stageText(err?.stage) || "采集")}阶段失败，共尝试 ${last.attempts} 次。${s.lastSuccess ? `上次成功是${when(s.lastSuccess)}。` : "还没有成功过。"}<small class="code">${esc(err?.reason || "")}</small></div>`
    : !platformOn ? `<div class="callout off"><b>${esc(nameSp(p.name))}平台开关关着</b>定时任务不会派发，打开平台开关后按频率恢复。</div>` : "";

  box.innerHTML = `
    <div class="insp-head"><h3>${esc(s.name)}</h3><p class="sub pf-line">${pfIcon(s.platform, { size: "xs" })}${esc(p.name)} · ${s.scopeText}来源${s.handle ? ` · @${esc(s.handle)}` : ""}</p></div>
    <div class="insp-band"><div class="label"><span>过去 24 小时</span><span>${schedule.enabled ? intervalText(interval) : "未设定时"}</span></div>${band(s.band, s.name)}${bandAxis(s.band.startHour)}</div>
    ${callout}
    <div><div class="label"><span>最近的任务</span><a href="#/jobs" class="sample">全部任务</a></div>
      ${jobs.length ? `<ol class="attempts">${jobs.slice(0, 4).map((j) => `<li><span class="no${j.status === "succeeded" ? " ok" : ""}">${j.attempts}</span>
        <span>${esc(JOB_STATUS[j.status] ?? j.status)} · ${esc(TRIGGER[j.trigger] ?? j.trigger)}<small>${j.elapsed_ms != null ? `耗时 ${duration(j.elapsed_ms)}` : "未完成"}</small></span><time>${when(j.created_at)}</time></li>`).join("")}</ol>`
        : '<p class="hint">还没有采集任务</p>'}</div>
    ${attempt ? `<div><div class="label"><span>最近一次尝试的阶段耗时</span><span>${when(attempt.started_at)}</span></div>${stages(attempt.stage_durations_ms, { failedStage: err?.stage })}</div>` : ""}
    ${!following ? "" : manualOnly ? `<div><div class="label"><span>定时采集</span></div><p class="hint">抖音只支持手动采集，中台不接受定时任务。需要更新时点下面的「立即采集一次」。</p></div>`
    : `<div><div class="label"><span>定时采集</span>${custom ? '<span class="tag custom">单独设置</span>' : ""}</div>
      <div class="freq-row"><select class="select" id="interval" aria-label="采集频率">${options.map(([v, l]) => `<option value="${v}" ${v === (interval || 3600) ? "selected" : ""}>${l}</option>`).join("")}</select>
      <button class="switch" role="switch" id="sched" aria-checked="${schedule.enabled}" aria-label="定时采集"></button><span>定时</span></div>
      <p class="hint">${schedule.enabled && schedule.next_run_at ? `下次排队 ${when(schedule.next_run_at)}。` : schedule.enabled ? "等待排队。" : "现在只能手动采集。"}${esc(nameSp(p.name))}平台开关${platformOn ? "开着" : "关着"}。${custom ? `和平台统一的${esc(intervalText(unified))}不同，统一设置时默认保留。` : unified ? `平台统一频率是${esc(intervalText(unified))}，在这里改只影响这个来源。` : ""}</p>
      <div class="freq-save" hidden><button class="btn small primary" data-act="save-schedule">保存频率</button><button class="btn small ghost" data-act="reset-schedule">还原</button></div></div>`}
    <dl class="facts"><dt>上次成功</dt><dd>${s.lastSuccess ? when(s.lastSuccess) : "还没有"}</dd><dt>内容</dt><dd>${s.contentCount} 篇</dd>
      <dt>范围</dt><dd>${s.scope === "organization" ? "企业公共来源，同组织成员可见" : "个人来源，只有你可见"}</dd>
      ${s.homeUrl ? `<dt>主页</dt><dd><a href="${esc(s.homeUrl)}" target="_blank" rel="noopener noreferrer">打开原平台 ${icon("out")}</a></dd>` : ""}</dl>
    <div class="insp-actions">${!following ? `<button class="btn primary" data-act="follow">${icon("plus")}重新关注</button>` : `<button class="btn" data-act="collect" ${s.status !== "active" || !platformOn ? `disabled title="${s.status !== "active" ? "来源未启用" : "平台开关关着，任务不会被领取"}"` : ""}>${icon("play")}立即采集一次</button>`}
      ${!following ? (s.latest ? `<a class="btn" href="#/read/${s.latest.id}">看最新内容</a>` : "") : last?.status === "failed" ? `<button class="btn primary" data-act="retry">${icon("retry")}重试失败任务</button>` : s.latest ? `<a class="btn primary" href="#/read/${s.latest.id}">看最新内容</a>` : ""}</div>
    ${following ? `<div class="insp-quiet"><button class="link-btn danger" data-act="unfollow">取消关注这个来源</button></div>` : ""}`;

  const select = box.querySelector("#interval");
  const sw = box.querySelector("#sched");
  const save = box.querySelector(".freq-save");
  if (select) {
  const dirty = () => { save.hidden = Number(select.value) === (interval || 3600) && (sw.getAttribute("aria-checked") === "true") === schedule.enabled; };
  select.onchange = dirty;
  sw.onclick = () => { sw.setAttribute("aria-checked", sw.getAttribute("aria-checked") !== "true"); dirty(); };
  box.querySelector('[data-act="reset-schedule"]').onclick = () => fillSource(view, d, rerender);
  box.querySelector('[data-act="save-schedule"]').onclick = () => {
    const enabled = sw.getAttribute("aria-checked") === "true";
    const value = Number(select.value);
    act({ title: `修改「${s.name}」的定时采集`, confirm: "保存",
      body: enabled ? `<p>改为<b>${esc(intervalText(value))}</b>采集一次。${platformOn ? "保存后按新频率排队。" : `${esc(nameSp(p.name))}平台开关关着，打开后才会派发。`}</p>`
        : "<p>关闭定时采集后，这个来源只在手动点「立即采集一次」时采集。</p>",
      run: () => api.setSchedule(s.id, { enabled, interval: value }), done: () => `已保存：${enabled ? intervalText(value) : "关闭定时采集"}`, after: rerender });
  };
  }
  box.querySelector('[data-act="unfollow"]')?.addEventListener("click", () => act({ title: `取消关注「${s.name}」`, confirm: "取消关注", cancel: "保留关注", danger: true,
    body: unfollowBody([s]), run: () => api.follow(s.id, false), done: () => `已取消关注「${s.name}」`, after: rerender }));
  box.querySelector('[data-act="follow"]')?.addEventListener("click", () => act({ title: `重新关注「${s.name}」`, confirm: "重新关注",
    body: `<p>重新关注后，这个来源回到关注列表${schedule.enabled && !manualOnly ? `，按原来的${esc(intervalText(interval))}继续定时采集` : "，需要时手动采集或设置定时"}。</p>`,
    run: () => api.follow(s.id, true), done: () => `已重新关注「${s.name}」`, after: rerender }));
  box.querySelector('[data-act="collect"]')?.addEventListener("click", () => act({ title: `立即采集「${s.name}」`, confirm: "开始采集",
    body: `<p>会马上派发一次${esc(nameSp(p.name))}采集任务，由这台电脑上的定时采集程序领取执行。${s.platform === "x" ? "X 每个来源只取最新一帖。" : ""}</p><p class="hint">同一来源已有排队或运行中的任务时，中台会拒绝重复提交。</p>`,
    run: () => api.collectNow(s.id), done: () => "已提交采集任务，可在任务记录里看进度", after: rerender }));
  box.querySelector('[data-act="retry"]')?.addEventListener("click", () => act({ title: `重试「${s.name}」的失败任务`, confirm: "重试",
    body: `<p>重投最近一次失败的任务，保留原有尝试记录。${err && !err.retryable ? "<b>这类失败中台判定为不会自动恢复</b>，原因没处理时重试多半还会失败。" : ""}</p>`,
    run: () => api.retry(s.id, last.id), done: () => "已重投任务", after: rerender }));
}

// 取消关注的说明：只影响当前成员；内容保留；可以重新关注。
function unfollowBody(list) {
  const org = list.some((s) => s.scope === "organization");
  const docs = list.reduce((n, s) => n + s.contentCount, 0);
  return `<p>取消关注后不再采集${list.length > 1 ? `这 ${list.length} 个来源` : "这个来源"}，排队中的任务会停掉。${docs ? `已采集的 ${docs} 篇内容保留，阅读里还能看到。` : "目前还没有采集到内容。"}</p>
    ${org ? "<p>企业公共来源只是你不再关注；同组织还有人关注的话，中台会继续采集。</p>" : ""}
    <p class="hint">之后可以在「已取消关注」里找到${list.length > 1 ? "它们" : "它"}，随时重新关注。</p>
    ${list.length > 1 ? `<p class="hint">${list.slice(0, 6).map((s) => esc(s.name)).join("、")}${list.length > 6 ? ` 等 ${list.length} 个` : ""}</p>` : ""}`;
}

async function bulkUnfollow(d, rerender) {
  const list = [...ui.checked].map((id) => d.byId.get(id)).filter((s) => s && isFollowing(s));
  if (!list.length || !(await confirmAction({ title: `取消关注 ${list.length} 个来源`, body: unfollowBody(list), confirm: "取消关注", cancel: "保留关注", danger: true }))) return;
  let done = 0;
  const errors = [];
  for (const s of list) {
    try { await api.follow(s.id, false); done += 1; } catch (error) { errors.push(`${s.name}：${errorText(error)}`); }
  }
  ui.checked.clear();
  toast(errors.length ? `已取消关注 ${done} 个，${errors.length} 个没有成功。${esc(errors[0])}` : `已取消关注 ${done} 个来源`, { tone: errors.length ? "bad" : "" });
  rerender();
}

async function bulkSchedule(view, d, rerender) {
  const value = Number(view.querySelector("#bulk-int").value);
  const ids = [...ui.checked].filter((id) => !platformOf(d.byId.get(id)?.platform).manualOnly && isFollowing(d.byId.get(id) ?? {}));
  const manual = ui.checked.size - ids.length;
  if (!ids.length) { toast("选中的来源都不能定时：抖音只支持手动采集，取消关注的要先重新关注", { tone: "bad" }); return; }
  const ok = await confirmAction({ title: `把 ${ids.length} 个来源设为${intervalText(value)}`, confirm: "全部保存",
    body: `<p>会逐个打开这些来源的定时采集，频率改为<b>${esc(intervalText(value))}</b>。平台开关关着的平台，要打开后才会派发。</p>
      ${manual ? `<p class="hint">跳过 ${manual} 个不能定时的来源（抖音只支持手动，或已取消关注）。</p>` : ""}
      <p class="hint">${ids.slice(0, 6).map((id) => esc(d.byId.get(id)?.name)).join("、")}${ids.length > 6 ? ` 等 ${ids.length} 个` : ""}</p>` });
  if (!ok) return;
  let done = 0;
  const errors = [];
  for (const id of ids) {
    try { await api.setSchedule(id, { enabled: true, interval: value }); done += 1; } catch (error) { errors.push(errorText(error)); }
  }
  ui.checked.clear();
  toast(errors.length ? `已保存 ${done} 个，${errors.length} 个没有成功：${esc(errors[0])}` : `已把 ${done} 个来源设为${esc(intervalText(value))}`, { tone: errors.length ? "bad" : "" });
  rerender();
}

// ── 任务记录 ──
const JOB_FILTERS = [["", "全部"], ["failed", "失败"], ["retrying", "等待重试"], ["running", "采集中"], ["queued", "排队中"], ["succeeded", "成功"]];
const JOB_TONE = { succeeded: "", failed: "bad", retrying: "warn", running: "warn", queued: "off" };
let jobList = { key: null, items: [], cursor: null };

export function jobsPage(view, rerender) {
  const key = `${ui.jobStatus}|${ui.jobPlatform}`;
  page(view, {}, async () => {
    if (jobList.key !== key) {
      const data = await api.jobsPage({ status: ui.jobStatus || undefined, platform: ui.jobPlatform || undefined });
      jobList = { key, items: data.items ?? [], cursor: data.next_cursor ?? null };
    }
    return jobList;
  }, (list) => {
    if (!list.items.some((j) => j.id === ui.job)) ui.job = list.items[0]?.id ?? null;
    view.innerHTML = `
      <section class="pane">
        <div class="head"><div><h1>任务记录</h1><p class="sub">按创建时间倒序。临时故障中台自动重试，最多 ${list.items[0]?.attempt_limit ?? 3} 次。</p></div>
          <div class="tools"><button class="btn small ghost" data-act="reload">${icon("retry")}刷新</button></div></div>
        <div class="section-head" style="margin-bottom:12px">
          <div class="chips" role="group" aria-label="任务状态">${JOB_FILTERS.map(([k, l]) => `<button class="chip" data-js="${k}" aria-pressed="${ui.jobStatus === k}">${l}</button>`).join("")}</div>
          <div class="tools"><span class="note">快讯任务在${FLASH.map((x) => `<a href="#/sources?platform=${x.id}">${esc(x.name)}</a>`).join("、")}管理页查看</span><select class="select" id="jpf" aria-label="平台"><option value="">全部平台</option>${LIVE.map((x) => `<option value="${x.id}" ${ui.jobPlatform === x.id ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></div></div>
        ${list.items.length ? `<div class="table-wrap"><table class="grid t-jobs"><thead><tr><th>来源</th><th>触发</th><th>状态</th><th class="num">尝试</th><th>创建</th><th class="num">总耗时</th><th class="num">执行</th></tr></thead>
          <tbody>${list.items.map((j) => `<tr data-job="${j.id}" aria-selected="${ui.job === j.id}" tabindex="0">
            <td class="main">${esc(j.display_name || "未命名来源")}<small class="pf-line">${pfIcon(j.platform, { size: "xs" })}${esc(platformOf(j.platform).name)} · ${esc(j.id.slice(0, 8))}</small></td>
            <td>${esc(TRIGGER[j.trigger] ?? j.trigger)}</td><td><span class="state ${JOB_TONE[j.status] ?? "off"}">${esc(JOB_STATUS[j.status] ?? j.status)}</span></td>
            <td class="num">${j.attempts}/${j.attempt_limit}</td><td>${when(j.created_at)}</td><td class="num">${duration(j.elapsed_ms)}</td><td class="num">${duration(j.execution_ms)}</td></tr>`).join("")}</tbody></table></div>
          ${list.cursor ? '<div style="text-align:center;margin-top:14px"><button class="btn" data-act="more-jobs">加载更多</button></div>' : ""}`
        : '<div class="empty"><b>没有符合条件的任务</b>换个状态或平台看看</div>'}
      </section>
      <aside class="inspector" aria-label="任务详情" data-inspector>${ui.job ? loading(4) : '<div class="empty"><b>选择一个任务</b></div>'}</aside>`;
    view.querySelectorAll("[data-js]").forEach((b) => (b.onclick = () => { ui.jobStatus = b.dataset.js; rerender(); }));
    view.querySelector("#jpf").onchange = (e) => { ui.jobPlatform = e.target.value; rerender(); };
    view.querySelectorAll("[data-job]").forEach((tr) => {
      const pick = () => { ui.job = tr.dataset.job; view.querySelectorAll("[data-job]").forEach((r) => r.setAttribute("aria-selected", r === tr)); fillJob(view, list, rerender); };
      tr.onclick = pick; tr.onkeydown = (e) => e.key === "Enter" && pick();
    });
    view.querySelector('[data-act="more-jobs"]')?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const data = await api.jobsPage({ status: ui.jobStatus || undefined, platform: ui.jobPlatform || undefined, cursor: list.cursor });
        jobList.items.push(...(data.items ?? []));
        jobList.cursor = data.next_cursor ?? null;
        rerender();
      } catch (error) { e.target.disabled = false; toast(esc(errorText(error)), { tone: "bad" }); }
    });
    if (ui.job) fillJob(view, list, rerender);
  });
}
export const resetJobs = () => { jobList = { key: null, items: [], cursor: null }; };

let jobToken = 0;
async function fillJob(view, list, rerender) {
  const box = view.querySelector("[data-inspector]");
  const j = list.items.find((x) => x.id === ui.job);
  if (!box || !j) return;
  const mine = ++jobToken;
  let detail;
  try { detail = await api.job(j.source_id, j.id); } catch (error) {
    if (mine === jobToken) box.innerHTML = errorBlock(error, { retry: false });
    return;
  }
  if (mine !== jobToken) return;
  const history = detail.attempt_history ?? [];
  const last = history.at(-1);
  const err = last?.errors?.[0];
  const p = platformOf(j.platform);
  const callout = j.status === "failed" ? `<div class="callout ${err?.retryable ? "warn" : ""}"><b>${esc(err ? reasonText(err.reason) : "采集失败")}</b>${esc(stageText(err?.stage) || "采集")}阶段失败。<small class="code">${esc(err?.reason || "")}</small></div>`
    : j.status === "succeeded" ? `<div class="callout ok"><b>成功</b>${history.some((a) => a.errors?.length) ? "中间有失败的尝试，最后一次成功。" : "一次完成。"}</div>`
    : `<div class="callout off"><b>${esc(JOB_STATUS[j.status] ?? j.status)}</b>${j.status === "retrying" && detail.ready_at ? `${when(detail.ready_at)} 重新排队。` : "完成后这里显示结果。"}</div>`;
  box.innerHTML = `
    <div class="insp-head"><h3>${esc(j.display_name || "未命名来源")}</h3><p class="sub pf-line">${pfIcon(j.platform, { size: "xs" })}${esc(p.name)} · ${esc(TRIGGER[j.trigger] ?? j.trigger)}任务 · ${when(j.created_at)}</p></div>
    ${callout}
    <div><div class="label"><span>尝试记录</span><span>${history.length} 次</span></div>
      ${history.length ? `<ol class="attempts">${history.map((a) => `<li><span class="no${a.status === "succeeded" ? " ok" : ""}">${a.attempt}</span>
        <span>${esc(a.status === "succeeded" ? "成功" : a.status === "running" ? "进行中" : a.errors?.[0] ? reasonText(a.errors[0].reason) : "失败")}<small>${a.errors?.length ? `${esc(stageText(a.errors[0].stage))}阶段 · ` : ""}耗时 ${duration(a.execution_ms)}${a.errors?.length > 1 ? ` · 另有 ${a.errors.length - 1} 条错误` : ""}</small></span><time>${when(a.started_at)}</time></li>`).join("")}</ol>` : '<p class="hint">还没有开始尝试</p>'}</div>
    ${last ? `<div><div class="label"><span>${history.length > 1 ? "最后一次的" : ""}阶段耗时</span></div>${stages(last.stage_durations_ms, { failedStage: err?.stage })}</div>` : ""}
    <dl class="facts"><dt>总耗时</dt><dd>${duration(j.elapsed_ms)}</dd><dt>执行</dt><dd>${duration(j.execution_ms)}</dd><dt>完成</dt><dd>${j.finished_at ? when(j.finished_at) : "未完成"}</dd><dt>任务 ID</dt><dd><code>${esc(j.id)}</code></dd></dl>
    <div class="insp-actions"><a class="btn" href="#/sources?platform=${j.platform}&source=${j.source_id}">查看来源</a>
      ${j.status === "failed" ? `<button class="btn primary" data-act="retry-job">${icon("retry")}重试这次任务</button>` : ""}</div>`;
  box.querySelector('[data-act="retry-job"]')?.addEventListener("click", () => act({ title: `重试「${j.display_name}」的任务`, confirm: "重试",
    body: `<p>重投这次失败的任务，保留原有尝试记录。${err && !err.retryable ? "<b>这类失败中台判定为不会自动恢复</b>，原因没处理时重试多半还会失败。" : ""}</p>`,
    run: () => api.retry(j.source_id, j.id), done: () => "已重投任务", after: () => { resetJobs(); rerender(); } }));
}

// ── 内容统计 ──
export function statsPage(view, rerender) {
  const n = ui.statsRange;
  const since = new Date(Date.now() - n * DAY).toISOString();
  page(view, { split: false }, () => Promise.all([api.contentsAll(), api.jobsSince(since, { maxPages: 15 }), api.failures({ unresolved: false, limit: 200 }), api.monitoring()]),
    ([contents, jobs, failures, monitoring]) => {
      const { keys, rows } = dailyIngest(contents.items, { days: n });
      const label = (k) => `${Number(k.slice(5, 7))}/${Number(k.slice(8))}`;
      const max = Math.max(1, ...[...rows.values()].flat());
      const multiples = LIVE.map((p) => {
        if (p.planned) return `<div class="mrow planned"><span class="name with-pf">${pfIcon(p.id, { size: "sm" })}${esc(p.name)}</span><span class="bars" style="display:flex;align-items:center">待接入</span><span class="total">—</span><span class="chg"></span></div>`;
        const vals = rows.get(p.id);
        const total = vals.reduce((a, b) => a + b, 0);
        return `<div class="mrow"><span class="name with-pf">${pfIcon(p.id, { size: "sm" })}${esc(p.name)}</span><span class="bars">${vals.map((v, i) => `<i class="${v ? "" : "zero"}" style="height:${v ? Math.max(4, (v / max) * 100) : 4}%" tabindex="0" data-tip="<b>${label(keys[i])}</b> ${esc(p.name)} ${v} 篇"></i>`).join("")}</span>
          <span class="total">${total}</span><span class="chg">日均 ${Math.round((total / n) * 10) / 10}</span></div>`;
      }).join("");
      const table = `<div class="table-wrap"><table class="plain"><thead><tr><th>平台</th>${keys.map((k) => `<th>${label(k)}</th>`).join("")}</tr></thead><tbody>${LIVE.map((p) => `<tr><td>${esc(p.name)}</td>${rows.get(p.id).map((v) => `<td>${v}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
      const read = readability(contents.items);
      const stack = LIVE.map((p) => {
        const v = read.get(p.id);
        const sum = Object.values(v).reduce((a, b) => a + b, 0);
        if (!sum) return `<div class="stack-row"><span class="with-pf">${pfIcon(p.id, { size: "sm" })}${esc(p.name)}</span><span class="sample">没有内容</span><span class="n">—</span></div>`;
        return `<div class="stack-row"><span class="with-pf">${pfIcon(p.id, { size: "sm" })}${esc(p.name)}</span><span class="stack" role="img" aria-label="${esc(p.name)}：${READABILITY.map(([k, l]) => `${l} ${v[k]}`).join("，")}">${READABILITY.map(([k, l], i) => v[k] ? `<i class="s${i + 1}" style="flex:${v[k]}" data-tip="<b>${esc(p.name)}</b> ${l} ${v[k]} 篇（${Math.round((v[k] / sum) * 100)}%）"></i>` : "").join("")}</span><span class="n">${Math.round((v.ready / sum) * 100)}% 可读</span></div>`;
      }).join("");
      const rates = successRate(jobs.items);
      const rate = LIVE.map((p) => {
        const r = rates.get(p.id);
        return `<div class="rate-row"><span class="with-pf">${pfIcon(p.id, { size: "sm" })}${esc(p.name)}</span><span class="rate-track">${r.rate == null ? "" : `<i style="width:${r.rate * 100}%"></i>`}</span><span class="v ${r.rate != null && r.rate < 0.8 ? "low" : ""}" ${r.rate == null ? "" : `data-tip="成功 ${r.ok}，失败 ${r.failed}"`}>${r.rate == null ? '<span class="sample">无任务</span>' : `${Math.round(r.rate * 100)}%`}</span></div>`;
      }).join("");
      const ranking = reasonRanking(failures.filter((f) => (time(f.started_at) ?? 0) >= Date.now() - n * DAY)).slice(0, 8);
      const fmax = ranking[0]?.count ?? 1;
      const reasons = ranking.length ? ranking.map((f) => `<div class="hbar-row"><div><div class="lbl"><span>${esc(f.text)}</span><small>${f.platforms.map((x) => esc(platformOf(x).name)).join("、")}</small></div><div class="hbar" style="width:${(f.count / fmax) * 100}%"></div></div><span class="v">${f.count}</span></div>`).join("")
        : '<p class="hint">这段时间没有失败的尝试</p>';
      const q = monitoring.quality ?? {};
      const coverage = contents.complete ? `共 ${contents.items.length} 篇内容` : `统计了最近 ${contents.items.length} 篇（中台共 ${q.content_count ?? "更多"} 篇）`;
      view.innerHTML = `<section class="pane">
        <div class="head"><div><h1>内容统计</h1><p class="sub">${label(keys[0])} 至 ${label(keys.at(-1))}，北京时间。入库按采集时间计，${coverage}。</p></div>
          <div class="tools"><div class="chips" role="group" aria-label="时间范围">${[7, 14].map((d) => `<button class="chip" data-range="${d}" aria-pressed="${n === d}">近 ${d} 天</button>`).join("")}</div></div></div>
        <div class="stat-grid">
          <div class="stat-col"><div class="panel"><h2>每日入库</h2><p class="note">各平台每天新采到的内容数，同一尺度</p>
            <div class="tools"><button class="btn small ghost" data-act="table" aria-pressed="${ui.statsTable}">${ui.statsTable ? "看图" : "看表格"}</button></div>
            ${ui.statsTable ? table : `<div class="multiples">${multiples}</div><div class="axis-days"><span></span><span><span>${label(keys[0])}</span><span>${label(keys.at(-1))}</span></span><span style="text-align:right">合计</span><span></span></div>`}</div>
            <div class="panel"><h2>失败原因</h2><p class="note">近 ${n} 天失败的尝试（含之后重试成功的），按次数排列</p>${reasons}</div></div>
          <div class="stat-col"><div class="panel"><h2>内容可读性</h2><p class="note">按当前版本统计</p>
            <div class="legend" style="margin-bottom:10px">${READABILITY.map(([, l], i) => `<span class="k"><span class="sw s${i + 1}"></span>${l}</span>`).join("")}</div>${stack}</div>
            <div class="panel"><h2>采集成功率</h2><p class="note">近 ${n} 天已结束的任务里成功的比例${jobs.complete ? "" : "（任务太多，只统计了最近一部分）"}</p>${rate}</div></div>
          <div class="panel" style="grid-column:1 / -1"><h2>阅读与社区</h2><p class="note">划线、笔记、转发和评论的统计</p>
            <div class="empty"><b>待开放</b>划线和广场需要知识社区后端，按 021 方案接入后这里才有数据。</div></div>
        </div></section>`;
      view.querySelectorAll("[data-range]").forEach((b) => (b.onclick = () => { ui.statsRange = Number(b.dataset.range); rerender(); }));
      view.querySelector('[data-act="table"]').onclick = () => { ui.statsTable = !ui.statsTable; rerender(); };
    });
}

function bindRows(view) {
  view.querySelectorAll("tr[data-go]").forEach((tr) => {
    tr.onclick = (e) => { if (!e.target.closest("button")) location.hash = tr.dataset.go; };
    tr.onkeydown = (e) => { if (e.key === "Enter" && !e.target.closest("button")) location.hash = tr.dataset.go; };
  });
}

// 侧栏要的平台状态：只读缓存，不单独发请求。
export async function railStatus() {
  try {
    const d = await loadOps();
    return { failing: d.summaries.reduce((n, p) => n + (p.failing || 0), 0), platforms: new Map(d.summaries.map((p) => [p.id, p])) };
  } catch { return null; }
}
export { here, stale, dayKeys };
