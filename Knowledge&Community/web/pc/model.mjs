// PC 运营台的数据整理：把中台接口返回的原始记录整理成页面要用的结构。
// 不依赖 DOM，便于单独测试。字段以 Data_Platform/docs/008-数据中台API接口手册.md 和运行实例为准。

// ── 平台登记表：新增来源平台只改这里。planned 表示采集器尚未开发 ──
export const PLATFORMS = [
  { id: "wechat", name: "公众号", kind: "文章", icon: "/assets/platform-wechat.svg" },
  { id: "xiaohongshu", name: "小红书", kind: "图文笔记", icon: "/assets/platform-xiaohongshu.svg" },
  { id: "douyin", name: "抖音", kind: "视频", icon: "/assets/platform-douyin.svg", manualOnly: true },
  { id: "x", name: "X", kind: "短帖", icon: "/assets/platform-x.svg" },
  { id: "cls", name: "财联社电报", kind: "快讯", icon: "/assets/platform-cls.png", mark: "财", tone: "#c8102e", flash: true },
  { id: "jin10", name: "金十数据", kind: "快讯", icon: "/assets/platform-jin10.png", mark: "金十", tone: "#1f5fbf", flash: true },
  // 方程式新闻：加密货币行情异动。轮询三路公开 REST 接口（public_rest），没有页面与 DOM 观察，不提供重点标记。
  { id: "eqn", name: "方程式新闻", kind: "快讯", desc: "加密货币行情异动", icon: "/assets/platform-eqn.svg", mark: "EQN", tone: "#1b2b40", flash: true, rest: true },
];
// 关注、文章统计与定时任务保持原有平台范围。
export const LIVE = PLATFORMS.filter((p) => !p.planned && !p.flash);
// 拉丁字母结尾的平台名（如 X）后面接中文时补一个空格。
export const nameSp = (name) => (/[A-Za-z0-9]$/.test(name) ? `${name} ` : name);
export const platformOf = (id) => PLATFORMS.find((p) => p.id === id) ?? { id, name: id || "未知平台", kind: "", mark: "?", tone: "#8a8580" };

// ── 采集频率：中台允许 60 秒到 7 天 ──
export const INTERVALS = [
  [300, "每 5 分钟"], [900, "每 15 分钟"], [1800, "每 30 分钟"], [3600, "每 1 小时"], [7200, "每 2 小时"],
  [14400, "每 4 小时"], [21600, "每 6 小时"], [43200, "每 12 小时"], [86400, "每天"], [604800, "每周"],
];
export function intervalText(seconds) {
  if (!Number.isSafeInteger(seconds) || seconds <= 0) return "未设定";
  const preset = INTERVALS.find(([value]) => value === seconds);
  if (preset) return preset[1];
  if (seconds % 86400 === 0) return `每 ${seconds / 86400} 天`;
  if (seconds % 3600 === 0) return `每 ${seconds / 3600} 小时`;
  if (seconds % 60 === 0) return `每 ${seconds / 60} 分钟`;
  return `每 ${seconds} 秒`;
}

// ── 失败原因与阶段：只翻译已知代码，未知的原样显示代码 ──
const REASONS = {
  x_post_unavailable: "帖子已不可见", x_post_not_found: "找不到这条帖子", x_profile_not_found: "账号不存在或已改名",
  x_profile_protected: "账号设为仅关注者可见", x_profile_unavailable: "账号主页打不开", x_no_verified_candidates: "没有能核实作者的新帖",
  x_no_public_posts: "账号没有公开帖子", x_public_indexes_unavailable: "公开索引暂时不可用", x_unsupported_media: "帖子里有暂不支持的媒体",
  x_media_identity_mismatch: "媒体与原帖对不上", x_media_unavailable: "媒体已不可用", x_media_archive_failed: "媒体归档失败",
  x_author_mismatch: "作者与来源不一致", x_identity_mismatch: "账号身份对不上", x_account_id_changed: "账号 ID 变了",
  x_timeline_unavailable: "时间线暂时打不开", x_fetch_failed: "抓取失败", x_provider_unavailable: "采集服务不可用", x_invalid_session: "登录会话失效",
  author_mismatch: "作者与来源不一致", author_identity_unverified: "无法核实作者",
  weixinmp_profile_cache_stale: "主页快照过期", weixinmp_profile_not_rendered: "本机没有打开过该公众号主页", weixinmp_profile_cache_unavailable: "主页快照不可用",
  weixinmp_latest_unconfirmed: "最近更新未确认", weixinmp_login_required: "本机微信未登录", weixinmp_account_not_found: "找不到这个公众号",
  weixinmp_account_ambiguous: "搜到多个同名公众号", weixinmp_search_timeout: "搜一搜超时", weixinmp_verification_required: "微信要求验证",
  weixinmp_foreground_detected: "采集时微信被切到前台", weixinmp_window_changed: "微信窗口状态改变", weixinmp_window_obstructed: "微信窗口被遮挡",
  weixinmp_window_not_foreground: "微信窗口不在前台", weixinmp_control_not_visible: "微信控件不在可见区域", weixinmp_article_load_incomplete: "文章页没加载完", weixinmp_busy: "本机微信正忙", weixinmp_article_identity_mismatch: "原文身份不符",
  weixinmp_title_mismatch: "文章标题对不上", weixinmp_article_link_not_exposed: "拿不到原文链接", weixinmp_article_card_missing: "找不到文章卡片",
  weixinmp_version_unsupported: "微信版本不支持", weixinmp_package_missing: "缺少采集组件", weixinmp_package_outdated: "采集组件需要更新",
  weixinmp_background_unavailable: "后台采集程序不可用", weixinmp_monitor_failed: "采集监控失败", weixinmp_autofocus_enabled: "微信开启了自动聚焦",
  douyin_source_profile_required: "缺少抖音主页地址", http_403: "对方拒绝访问（403）", http_404: "页面不存在（404）", http_429: "请求太频繁（429）",
  http_error: "网络请求失败", timeout: "请求超时", network_error: "连不上平台（网络错误）",
  login_required: "需要登录：本机的平台登录会话失效", no_new_visible_cards: "主页上没读到新作品", x_profile_format: "X 主页返回的格式对不上，采集器解析失败",
};
export function reasonText(code) {
  if (!code) return "原因未知";
  if (REASONS[code]) return REASONS[code];
  if (/^http_5\d\d$/.test(code)) return `对方服务出错（${code.slice(5)}）`;
  return /^weixinmp_exit_\d+$/.test(code) ? `公众号采集程序异常退出（${code.slice(14)}）` : code;
}
export const knownReason = (code) => Boolean(REASONS[code]);
const STAGES = { queue: "排队", discovery: "发现作品", detail: "补充详情", archive: "归档媒体", ingestion: "入库", profile: "读取主页", snapshot: "读取快照", search: "搜索" };
export const stageText = (stage) => STAGES[stage] ?? stage;
export const STAGE_ORDER = ["queue", "profile", "search", "snapshot", "discovery", "detail", "archive", "ingestion"];
export function stagesOf(durations) {
  if (!durations || typeof durations !== "object") return [];
  return Object.entries(durations).filter(([, ms]) => Number.isFinite(ms))
    .sort(([a], [b]) => (STAGE_ORDER.indexOf(a) + 1 || 99) - (STAGE_ORDER.indexOf(b) + 1 || 99))
    .map(([stage, ms]) => ({ stage, label: stageText(stage), ms }));
}

export const JOB_STATUS = { queued: "排队中", running: "采集中", retrying: "等待重试", succeeded: "成功", failed: "失败" };
export const TRIGGER = { manual: "手动", schedule: "定时", scheduled: "定时", retry: "重试" };

// ── 时间：一律按北京时间展示 ──
const TZ = "Asia/Shanghai";
const dayFmt = new Intl.DateTimeFormat("sv-SE", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" });
const clockFmt = new Intl.DateTimeFormat("zh-CN", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const hourFmt = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, hour: "2-digit", hourCycle: "h23" });
export const time = (iso) => { const t = Date.parse(iso); return Number.isFinite(t) ? t : null; };
export const dayKey = (ms) => dayFmt.format(new Date(ms));
export const clock = (ms) => clockFmt.format(new Date(ms));
export function when(iso, now = Date.now()) {
  const t = time(iso);
  if (t == null) return "—";
  const day = dayKey(t);
  if (day === dayKey(now)) return `今天 ${clock(t)}`;
  if (day === dayKey(now - 86400000)) return `昨天 ${clock(t)}`;
  const [y, m, d] = day.split("-").map(Number);
  return `${y === Number(dayKey(now).slice(0, 4)) ? "" : `${y} 年 `}${m} 月 ${d} 日 ${clock(t)}`;
}
// 精确到秒：方程式新闻三路频道约每 10 秒检查一次，分钟精度看不出新旧。
const secondFmt = new Intl.DateTimeFormat("zh-CN", { timeZone: TZ, hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
export function whenSec(iso, now = Date.now()) {
  const t = time(iso);
  if (t == null) return "—";
  const label = when(iso, now);
  return `${label.slice(0, label.length - clock(t).length)}${secondFmt.format(new Date(t))}`;
}
export function duration(ms) {
  if (!Number.isFinite(ms)) return "—";
  if (ms < 60000) return `${Math.max(0.1, Math.round(ms / 100) / 10)} 秒`;
  if (ms < 3600000) return `${Math.round(ms / 60000)} 分钟`;
  return `${Math.round(ms / 360000) / 10} 小时`;
}

// ── 来源 ──
export function sourceOf(raw) {
  return {
    id: raw.id, platform: raw.platform, name: raw.display_name || raw.handle || "未命名来源", handle: raw.handle || "",
    homeUrl: typeof raw.home_url === "string" && /^https?:\/\//.test(raw.home_url) ? raw.home_url : null,
    scope: raw.scope, scopeText: raw.scope === "organization" ? "企业公共" : "个人", status: raw.business_status,
    access: raw.access_status, enabled: raw.enabled === true, category: raw.category || "",
    lastSuccess: raw.last_success_at || null, lastRun: raw.last_run_status || null,
    contentCount: Number.isSafeInteger(raw.content_count) ? raw.content_count : 0,
    latest: raw.latest_content?.id ? { id: raw.latest_content.id, title: raw.latest_content.title || "" } : null,
    subscribed: raw.subscribed !== false,
  };
}

// 每个来源最近一次任务（任务列表按创建时间倒序）。
export function latestJobBySource(jobs) {
  const latest = new Map();
  for (const job of jobs) {
    const prev = latest.get(job.source_id);
    if (!prev || (time(job.created_at) ?? 0) > (time(prev.created_at) ?? 0)) latest.set(job.source_id, job);
  }
  return latest;
}

// 来源状态：tone 决定颜色与排序。bad 需要处理，busy 进行中，off 已暂停，idle 未定时，ok 正常。
export function sourceState(source, { job, failure, platformEnabled = true } = {}) {
  if (source.status === "paused") return { tone: "off", text: "已暂停", rank: 1 };
  if (source.status === "archived") return { tone: "off", text: "已归档", rank: 0 };
  if (source.status && source.status !== "active") return { tone: "off", text: "删除待审", rank: 0 };
  if (source.subscribed === false) return { tone: "off", text: "已取消关注", rank: 0 };
  if (job?.status === "failed") return { tone: "bad", text: failure ? reasonText(failure.reason) : "最近一次采集失败", rank: 4 };
  if (job && ["queued", "running", "retrying"].includes(job.status)) return { tone: "busy", text: JOB_STATUS[job.status], rank: 3 };
  if (!platformEnabled) return { tone: "off", text: "平台开关关闭", rank: 1 };
  if (isScheduled(source)) return { tone: "ok", text: "定时采集", rank: 2 };
  if (platformOf(source.platform).manualOnly) return { tone: "idle", text: "手动采集", rank: 1 };
  return { tone: "idle", text: "未设定时", rank: 1 };
}

// 未解决的失败：每个任务取最新一次尝试的第一条错误。
export function failureByJob(failures) {
  const map = new Map();
  for (const f of failures) {
    const prev = map.get(f.job_id);
    if (prev && prev.attempt >= f.attempt) continue;
    const error = Array.isArray(f.errors) ? f.errors[0] : null;
    map.set(f.job_id, { ...f, reason: error?.reason ?? null, stage: error?.stage ?? null, retryable: error?.retryable === true });
  }
  return map;
}

// 「需要处理」：同平台同原因的失败合并成一项。
export function issuesOf(failures) {
  const groups = new Map();
  for (const f of failureByJob(failures).values()) {
    const key = `${f.platform}|${f.reason}`;
    const group = groups.get(key) ?? { key, platform: f.platform, reason: f.reason, text: reasonText(f.reason), stage: f.stage,
      retryable: false, attempts: 0, sources: new Map(), lastAt: 0 };
    group.attempts += f.attempt || 1;
    group.retryable ||= f.retryable;
    const at = time(f.finished_at) ?? time(f.started_at) ?? 0;
    group.lastAt = Math.max(group.lastAt, at);
    const prev = group.sources.get(f.source_id);
    if (!prev || at > prev.at) group.sources.set(f.source_id, { id: f.source_id, name: f.display_name || "未命名来源", jobId: f.job_id, at, attempt: f.attempt, stages: f.stage_durations_ms });
    groups.set(key, group);
  }
  return [...groups.values()].map((g) => ({ ...g, sources: [...g.sources.values()].sort((a, b) => b.at - a.at) }))
    .sort((a, b) => b.sources.length - a.sources.length || b.lastAt - a.lastAt);
}

// ── 「需要处理」的已读：只记在本机浏览器，不改中台 ──
// 合并键：平台 + 原因码；只有一个来源的卡片再加来源 id。
export const issueGroupKey = (it) => `${it.platform}|${it.reason ?? ""}`;
export const issueReadKey = (it) => it.sources.length === 1 ? `${issueGroupKey(it)}|${it.sources[0].id}` : issueGroupKey(it);

// 标记时记下当时看到的「最近一次失败时间」和来源数（都来自中台数据，不受本机时钟影响）。
export const readMarkOf = (it, now = Date.now()) => ({ lastAt: it.lastAt, count: it.sources.length, readAt: now });

// 已读仍然有效：之后没有更新的失败（lastAt 不晚于标记时），来源数也没有增加。
const covers = (mark, it) => Boolean(mark) && it.lastAt <= mark.lastAt && it.sources.length <= mark.count;
export function readMarkFor(it, marks) {
  const own = marks[issueReadKey(it)];
  if (covers(own, it)) return own;
  // 多来源卡片被标已读后只剩一个来源时，整组的已读仍然算数。
  const group = it.sources.length === 1 ? marks[issueGroupKey(it)] : null;
  return covers(group, it) ? group : null;
}

export function splitIssues(issues, marks = {}) {
  const shown = [], hidden = [];
  for (const it of issues) (readMarkFor(it, marks) ? hidden : shown).push(it);
  return { shown, hidden };
}

// 只保留当前还在的卡片对应的已读记录；失效的（出现了更新的失败）一并清掉。
export function pruneReadMarks(marks, issues) {
  const next = {};
  for (const it of issues) {
    for (const key of [issueReadKey(it), issueGroupKey(it)]) if (marks[key] && covers(marks[key], it)) next[key] = marks[key];
  }
  return next;
}

// 失败原因排行（含之后被重试解决的尝试）。
export function reasonRanking(failures) {
  const counts = new Map();
  for (const f of failures) {
    for (const error of Array.isArray(f.errors) ? f.errors.slice(0, 1) : []) {
      const entry = counts.get(error.reason) ?? { reason: error.reason, text: reasonText(error.reason), count: 0, platforms: new Set() };
      entry.count += 1;
      entry.platforms.add(f.platform);
      counts.set(error.reason, entry);
    }
  }
  return [...counts.values()].map((e) => ({ ...e, platforms: [...e.platforms] })).sort((a, b) => b.count - a.count);
}

// ── 24 小时采集带：每格一小时，失败优先于进行中，进行中优先于成功 ──
const BAND_RANK = { f: 3, q: 2, s: 1, n: 0 };
export function bandOf(jobs, { now = Date.now(), hours = 24, paused = false } = {}) {
  const end = Math.floor(now / 3600000) * 3600000 + 3600000;
  const start = end - hours * 3600000;
  const cells = Array(hours).fill(paused ? "p" : "n");
  for (const job of jobs) {
    const t = time(job.finished_at) ?? time(job.created_at);
    if (t == null || t < start || t >= end) continue;
    const index = Math.floor((t - start) / 3600000);
    const mark = job.status === "failed" ? "f" : job.status === "succeeded" ? "s" : "q";
    if (cells[index] === "p" || BAND_RANK[mark] > BAND_RANK[cells[index]]) cells[index] = mark;
  }
  return { cells, startHour: Number(hourFmt.format(new Date(start))), failed: cells.filter((c) => c === "f").length };
}

// ── 平台汇总 ──
export function platformSummary(platform, { settings, sources, jobs, issues, now = Date.now() }) {
  const all = sources.filter((s) => s.platform === platform.id);
  const mine = all.filter(isFollowing);
  const failing = new Set(issues.filter((i) => i.platform === platform.id).flatMap((i) => i.sources.map((s) => s.id)));
  const todayJobs = jobs.filter((j) => j.platform === platform.id && dayKey(time(j.created_at) ?? 0) === dayKey(now));
  return {
    ...platform, enabled: settings?.enabled === true, collectorType: settings?.collector_type ?? null, settingsKnown: Boolean(settings),
    sources: mine.length, unfollowed: all.length - mine.length, scheduled: mine.filter(isScheduled).length, manualOnly: platform.manualOnly === true,
    paused: mine.filter((s) => s.status === "paused").length, failing: failing.size,
    todayJobs: todayJobs.length, todayFailed: todayJobs.filter((j) => j.status === "failed").length,
    lastSuccess: mine.reduce((max, s) => Math.max(max, time(s.lastSuccess) ?? 0), 0) || null,
  };
}

// 首屏一句话：先说出问题的，再说正常的，最后说关着的。
export function leadSentence(summaries) {
  const live = summaries.filter((p) => !p.planned && p.sources > 0);
  const bad = live.filter((p) => p.failing > 0);
  const okOn = live.filter((p) => p.enabled && p.failing === 0);
  const off = live.filter((p) => !p.enabled && p.failing === 0);
  const parts = [];
  for (const p of bad) parts.push({ text: `${nameSp(p.name)}有 ${p.failing} 个来源采集失败`, tone: "bad" });
  if (okOn.length) parts.push({ text: `${nameSp(okOn.map((p) => p.name).join("、"))}正常`, tone: "ok" });
  if (off.length) parts.push({ text: `${nameSp(off.map((p) => p.name).join("、"))}的平台开关关着`, tone: "off" });
  if (!parts.length) return [{ text: "还没有可采集的来源", tone: "off" }];
  return parts;
}

// ── 统计 ──
export function dayKeys(days, now = Date.now()) {
  return Array.from({ length: days }, (_, i) => dayKey(now - (days - 1 - i) * 86400000));
}
export function dailyIngest(contents, { days = 14, now = Date.now() } = {}) {
  const keys = dayKeys(days, now);
  const index = new Map(keys.map((k, i) => [k, i]));
  const rows = new Map(LIVE.map((p) => [p.id, Array(days).fill(0)]));
  for (const item of contents) {
    const t = time(item.collected_at);
    const i = t == null ? undefined : index.get(dayKey(t));
    if (i === undefined || !rows.has(item.platform)) continue;
    rows.get(item.platform)[i] += 1;
  }
  return { keys, rows };
}
export const READABILITY = [["ready", "可读"], ["partial", "部分媒体不可读"], ["unavailable", "只有引用"], ["missing", "缺正文"]];
export function readability(contents) {
  const out = new Map(LIVE.map((p) => [p.id, Object.fromEntries(READABILITY.map(([k]) => [k, 0]))]));
  for (const item of contents) {
    const row = out.get(item.platform);
    if (row && item.content_status in row) row[item.content_status] += 1;
  }
  return out;
}
export function successRate(jobs) {
  const out = new Map(LIVE.map((p) => [p.id, { ok: 0, failed: 0 }]));
  for (const job of jobs) {
    const row = out.get(job.platform);
    if (!row) continue;
    if (job.status === "succeeded") row.ok += 1;
    else if (job.status === "failed") row.failed += 1;
  }
  return new Map([...out].map(([id, r]) => [id, { ...r, rate: r.ok + r.failed ? r.ok / (r.ok + r.failed) : null }]));
}

export const uuid = () => (globalThis.crypto?.randomUUID?.() ?? "10000000-1000-4000-8000-100000000000".replace(/[018]/g, (c) =>
  (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16)));

// ── 定时采集 ──
// 中台按来源保存频率（collector_schedules）。保存后第一次到期 = 保存时刻 + 间隔；
// 到期的来源按到期时间排队，同一平台同时只运行一个任务（collector_queue.py）。
export const scheduleOf = (raw) => ({
  enabled: raw?.enabled === true, interval: Number.isSafeInteger(raw?.interval_seconds) ? raw.interval_seconds : null,
  next: raw?.next_run_at ?? null, error: raw?.error ?? null,
});
// 平台统一频率 = 已定时来源里最多的那个间隔；和它不同的算「单独设置」。
export function scheduleSummary(sources, schedules) {
  const active = sources.filter((s) => s.status === "active" && isFollowing(s));
  const counts = new Map();
  for (const s of active) {
    const q = schedules.get(s.id);
    if (q?.enabled && q.interval) counts.set(q.interval, (counts.get(q.interval) ?? 0) + 1);
  }
  const unified = [...counts].sort((a, b) => b[1] - a[1] || a[0] - b[0])[0]?.[0] ?? null;
  const out = { unified, same: 0, custom: 0, off: 0, unknown: 0, inactive: sources.filter((s) => s.status !== "active" && isFollowing(s)).length, unfollowed: sources.filter((s) => !isFollowing(s)).length, total: active.length };
  for (const s of active) {
    const q = schedules.get(s.id);
    if (!q || q.error) out.unknown += 1;
    else if (!q.enabled) out.off += 1;
    else if (q.interval === unified) out.same += 1;
    else out.custom += 1;
  }
  return out;
}
// 来源是否真的会被定时派发：来源启用、定时开着、平台不是只支持手动。
// 关注中：当前成员还关注着。取消关注的来源不再采集，也不参与统一定时。
export const isFollowing = (s) => s.subscribed !== false;
export const isScheduled = (s) => s.status === "active" && isFollowing(s) && s.schedule?.enabled === true && !platformOf(s.platform).manualOnly;
export const isCustom = (schedule, unified) => Boolean(schedule?.enabled && unified && schedule.interval !== unified);
// 统一设置要写哪些来源：只动启用中的来源；默认保留单独设置；已经是目标频率的跳过。
export function batchTargets(sources, schedules, { interval, enabled = true, keepCustom = true, unified = null }) {
  return sources.filter((s) => {
    if (s.status !== "active" || !isFollowing(s)) return false;
    const q = schedules.get(s.id);
    if (!q || q.error) return false;
    if (keepCustom && isCustom(q, unified)) return false;
    return enabled ? !(q.enabled && q.interval === interval) : q.enabled;
  });
}
// 跑完一轮大约要多久：按该平台最近成功任务的平均执行耗时估算，任务逐个执行。
export function queueEstimate(jobs, platform, count) {
  const done = jobs.filter((j) => j.platform === platform && j.status === "succeeded" && Number.isFinite(j.execution_ms));
  if (!done.length || !count) return null;
  const avg = done.reduce((a, j) => a + j.execution_ms, 0) / done.length;
  return { avgMs: avg, totalMs: avg * count, sample: done.length };
}

// ── 一键采集：给平台下每个关注中的来源各提交一次立即采集 ──
// 中台对已有排队/运行中任务的来源会返回 409，这里先按最近任务跳过，避免无谓请求。
const BUSY = new Set(["queued", "running", "retrying"]);
export function collectTargets(sources, platformId) {
  const mine = sources.filter((s) => s.platform === platformId && s.status === "active" && isFollowing(s));
  const busy = mine.filter((s) => BUSY.has(s.job?.status));
  return { targets: mine.filter((s) => !BUSY.has(s.job?.status)), busy };
}

// ── 全关注采集批次：POST /v1/collectors/{platform}/batches（Data_Platform/docs/008「全关注采集批次」）──
// 一次请求一个文章平台。中台冻结当前成员在该平台的关注名单，每个可执行账号只取最新一条；
// 不改定时设置，不触发 AI 摘要。pending = queued + running + retrying，pending 为 0 时这一批结束。
export const BATCH_PLATFORMS = ["wechat", "xiaohongshu", "douyin", "x"];
const BATCH_STATUS = {
  queued: { text: "排队中", tone: "busy" }, running: { text: "采集中", tone: "busy" }, retrying: { text: "等待重试", tone: "busy" },
  paused: { text: "已暂停：平台开关关着", tone: "off" }, worker_offline: { text: "一键采集程序离线", tone: "bad" },
  succeeded: { text: "全部成功", tone: "ok" }, failed: { text: "全部失败", tone: "bad" },
  skipped: { text: "全部跳过", tone: "off" }, empty: { text: "没有关注账号", tone: "off" },
};
// 批次跳过的原因（collection_batches.py 与 016-任务恢复.md），未知代码交给 reasonText。
const SKIP_REASONS = {
  already_active: "已有任务在排队或采集中", background_only: "这个关注限用后台版本采集", source_paused: "来源已暂停",
  source_archived: "来源已归档", source_inactive: "来源未启用", admin_required: "企业公共来源需要管理员发起",
  source_ineligible: "来源当前不能采集", storage_consent_required: "缺少留存授权", policy_blocked: "被留存策略阻止",
  author_identity_unverified: "无法核实作者身份",
  collection_worker_offline: "一键采集程序离线",
};
export const skipText = (code) => SKIP_REASONS[code] ?? reasonText(code);
const count = (v) => (Number.isSafeInteger(v) && v >= 0 ? v : 0);

export function batchView(raw) {
  if (!raw || typeof raw.batch_id !== "string") return null;
  const n = Object.fromEntries(["total", "pending", "queued", "running", "retrying", "succeeded", "stored", "unchanged", "failed", "skipped"].map((k) => [k, count(raw[k])]));
  const active = n.pending > 0;
  let label = BATCH_STATUS[raw.status] ?? { text: active ? "进行中" : "已结束", tone: active ? "busy" : "ok" };
  if (raw.status === "partial") label = n.failed ? { text: "部分失败", tone: "bad" } : { text: "部分跳过", tone: "warn" };
  const list = (items, map) => (Array.isArray(items) ? items.filter((x) => typeof x?.source_id === "string").map(map) : null);
  return {
    id: raw.batch_id, platform: raw.platform, status: raw.status, text: label.text, tone: label.tone, active, ...n,
    done: n.total - n.pending, ratio: n.total ? (n.total - n.pending) / n.total : 1,
    createdAt: raw.created_at ?? null, finishedAt: raw.finished_at ?? null, nextReadyAt: raw.next_ready_at ?? null,
    elapsedMs: Number.isFinite(raw.elapsed_ms) ? raw.elapsed_ms : null, collectorType: raw.collector_type ?? null,
    workerOnline: raw.worker_online !== false, enabled: raw.enabled !== false,
    skippedSources: list(raw.skipped_sources, (x) => ({ sourceId: x.source_id, reason: x.reason || "source_ineligible" })),
  };
}

// 行内进度：进行中给排队、运行、成功、失败条数；结束后给成功（新内容/无变化）、失败、跳过。
export function batchCounts(b) {
  const ok = `成功 ${b.succeeded}${b.succeeded ? `（新内容 ${b.stored}，无变化 ${b.unchanged}）` : ""}`;
  if (b.active) return [`排队 ${b.queued}`, `运行 ${b.running}`, ...(b.retrying ? [`等待重试 ${b.retrying}`] : []), ok, `失败 ${b.failed}`, ...(b.skipped ? [`跳过 ${b.skipped}`] : [])];
  return [ok, `失败 ${b.failed}`, ...(b.skipped ? [`跳过 ${b.skipped}`] : [])];
}
export function batchResult(b) {
  if (b.active) return `${b.done}/${b.total} 个账号已结束`;
  if (b.status === "empty" || !b.total) return "这个平台没有关注账号";
  if (b.status === "skipped") return `${b.total} 个账号全部跳过`;
  if (b.status === "succeeded") return `${b.total} 个账号全部成功：新内容 ${b.stored}，无变化 ${b.unchanged}`;
  return `${b.total} 个账号：${batchCounts(b).join("，")}`;
}
// 刷新后要不要在行内显示这一批：进行中的一直显示，结束的显示 24 小时。
export function showBatch(b, now = Date.now()) {
  if (!b) return false;
  if (b.active) return true;
  const at = time(b.finishedAt) ?? time(b.createdAt);
  return at != null && now - at < 86400000;
}

// 发起前的计划：关注中的账号都会进名单；暂停或归档的由中台跳过并给出原因。
// skip 不为空时这个平台不发起（全部平台一键采集也按它跳过并说明）。
export function batchPlan(summary, sources, latest = null) {
  const mine = sources.filter((s) => s.platform === summary.id && isFollowing(s));
  const runnable = mine.filter((s) => s.status === "active");
  const skip = summary.settingsError ? "读不到平台开关" : !summary.enabled ? "平台开关关着"
    : !mine.length ? "没有关注中的账号" : latest?.active ? "已有一批正在进行" : null;
  return { platform: summary.id, followed: mine.length, inactive: mine.length - runnable.length,
    busy: runnable.filter((s) => BUSY.has(s.job?.status)).length, skip };
}

// 批次失败明细：当前失败的任务（collection-jobs?batch_id&status=failed）配上未解决失败里最近一次的原因
// （collection-failures?batch_id&unresolved_only=true，按结束时间倒序，同一任务多次失败会有多条）。
// 失败列表里仍在重试的任务也列出来，标成等待重试。
export function batchFailuresOf(jobs = [], failures = []) {
  const byJob = new Map();
  for (const f of failures) {
    if (!f?.job_id) continue;
    const e = byJob.get(f.job_id) ?? byJob.set(f.job_id, { attempts: 0, error: null, at: f.finished_at ?? null, status: f.job_status, nextRetryAt: f.next_retry_at ?? null, name: f.display_name, sourceId: f.source_id }).get(f.job_id);
    e.attempts += 1;
    if (!e.error) e.error = (Array.isArray(f.errors) ? f.errors : []).find((x) => x?.reason) ?? null;
  }
  const row = (jobId, sourceId, name, status, e, attempts) => ({ jobId, sourceId, name: name || "未命名来源", status,
    reason: e?.error?.reason ?? null, stage: e?.error?.stage ?? null, retryable: e?.error?.retryable ?? null,
    attempts, failedAttempts: e?.attempts ?? 0, at: e?.at ?? null, nextRetryAt: e?.nextRetryAt ?? null });
  const rows = jobs.filter((j) => j?.id).map((j) => row(j.id, j.source_id, j.display_name, j.status, byJob.get(j.id), count(j.attempts)));
  const listed = new Set(rows.map((r) => r.jobId));
  for (const [jobId, e] of byJob) if (!listed.has(jobId) && BUSY.has(e.status)) rows.push(row(jobId, e.sourceId, e.name, e.status, e, e.attempts));
  return rows;
}

// 批次接口的错误码（create_batch）。返回 null 时用通用的 errorText。
export function batchErrorText(error) {
  switch (error?.code) {
    case "platform_disabled": return "平台开关关着，中台不接受这个平台的批次";
    case "collection_worker_offline": return "一键采集程序没在运行，中台不接单：在 Data_Platform 目录启动 scripts.run_collection_batches 后再试";
    case "batch_in_progress": return "这个平台已有一批正在进行";
    case "batch_operation_conflict": return "操作号与已有批次冲突，请重新点击";
    // 运营台代理的白名单没有这条路径：多半是 serve-pc.mjs 还没重启到新版本。
    case "not_found": return error.status === 404 ? "运营台服务还是旧版本：重启 scripts/serve-pc.mjs 后再试" : null;
    default: return null;
  }
}

// 一键采集程序（Data_Platform 的 scripts.run_collection_batches）在不在线。中台没有单独的状态接口，只在每一批的数据里
// 带 worker_online（按这一批的采集器实时判断：20 秒内有心跳）；发起时被拒（collection_worker_offline）也说明它不在。
// seen：平台 → { online, at }，没有记录的平台算「读不到」。names：平台 → 显示名。
export function batchWorkerState(seen, names = {}) {
  const name = (pf) => names[pf] ?? pf;
  const list = (pfs) => nameSp(pfs.map(name).join("、"));
  const known = BATCH_PLATFORMS.filter((pf) => seen.get(pf));
  const offline = known.filter((pf) => !seen.get(pf).online);
  const unknown = BATCH_PLATFORMS.filter((pf) => !seen.get(pf));
  if (!known.length) return { tone: "off", text: "读不到", note: "还没发起过一键采集，发起一次后才能知道它在不在", offline, unknown };
  if (!offline.length) return { tone: "ok", text: "运行中", note: unknown.length ? `${list(known)}可以发起；${list(unknown)}还没发起过，读不到` : "四个平台都可以发起", offline, unknown };
  if (offline.length === known.length) return { tone: "bad", text: "未运行", note: "点「一键采集」会被中台拒绝", offline, unknown };
  return { tone: "bad", text: "部分离线", note: `${list(offline)}的一键采集会被中台拒绝`, offline, unknown };
}

// ── 实时快讯（财联社电报、金十数据、方程式新闻）：独立常驻采集，按 Data_Platform/docs/008-财经快讯API.md 管理和监控 ──
// 统一管理、独立运行：三路共用开关、命令、统计、任务与异常接口，各自的配置与状态互不影响。
export const FLASH = PLATFORMS.filter((p) => p.flash);
const num = (v) => (v == null || v === "" ? null : Number.isFinite(Number(v)) ? Number(v) : null);

// 采集参数：范围与默认值同中台 app/flash/models.py（015-财经快讯管道.md「配置」），mode 固定不开放修改。
// only 标出只适用的采集方式：财联社、金十观察公开页面（dom），方程式新闻轮询公开 REST 接口（rest）。
// 中台对方程式新闻拒收 poll_ms、connect_seconds 等页面参数，对两路页面快讯拒收 poll_seconds，所以页面只展示、只提交适用的项。
// rest 是方程式新闻的文案覆盖。
export const FLASH_OPTIONS = [
  { key: "poll_seconds", label: "轮询间隔", unit: "秒", min: 5, max: 60, def: 10, only: "rest", hint: "价格异动、OI 异动、重大行情三路接口各按这个间隔检查一次；没有新数据（304 或空结果）也算一次正常检查" },
  { key: "poll_ms", label: "本机队列等待上限", unit: "毫秒", min: 50, max: 2000, def: 100, only: "dom", hint: "空闲时本机读取队列单次最多等多久，批次就绪立即返回；不改变对源站的请求频率" },
  { key: "heartbeat_seconds", label: "心跳间隔", unit: "秒", min: 2, max: 60, def: 5, hint: "最长常规心跳间隔，收到数据会提前更新" },
  { key: "connect_seconds", label: "连接超时", unit: "秒", min: 3, max: 60, def: 10, only: "dom", hint: "robots 连接超时" },
  { key: "timeout_seconds", label: "页面超时", unit: "秒", min: 5, max: 120, def: 25, hint: "浏览器启动、导航及空列表等待",
    rest: { label: "请求超时", hint: "单次接口请求的超时，超时记一次失败并按退避重试" } },
  { key: "max_retries", label: "连续失败重试次数", unit: "次", min: 0, max: 20, def: 5, hint: "0 次即转人工处理" },
  { key: "retry_seconds", label: "首次重试间隔", unit: "秒", min: 10, max: 3600, def: 30, hint: "之后按指数退避，不得大于退避上限" },
  { key: "max_backoff_seconds", label: "退避上限", unit: "秒", min: 10, max: 86400, def: 900 },
  { key: "recovery_seconds", label: "单次补采最大区间", unit: "秒", min: 60, max: 86400, def: 3600, hint: "区间补采一次允许的最长时间跨度" },
  { key: "batch_size", label: "增量批次条数", unit: "条", min: 1, max: 500, def: 100, rest: { label: "实时批次条数", hint: "实时新增每批最多写入的条数" } },
  { key: "page_size", label: "快照分页条数", unit: "条", min: 1, max: 200, def: 50, rest: { label: "基线与补采批次条数", hint: "启动基线和补采时每批最多写入的条数" } },
  { key: "delay_alert_ms", label: "入库超时告警阈值", unit: "毫秒", min: 100, max: 3600000, def: 5000, hint: "接收或页面观察至提交超过此值计入超限",
    rest: { hint: "接收至提交超过此值计入超限" } },
  { key: "raw_days", label: "原始数据保留", unit: "天", min: 0, max: 3650, def: 7, hint: "不得长于业务记录保留天数" },
  { key: "retention_days", label: "业务记录保留", unit: "天", min: 1, max: 3650, def: 365, hint: "缩短后下一次清理会永久删除更早的历史，先备份" },
];
const transportOf = (platform) => (platformOf(platform).rest ? "rest" : "dom");
// 某个快讯平台适用的参数，已换成该平台的文案。
export function flashOptionsFor(platform) {
  const mode = transportOf(platform);
  return FLASH_OPTIONS.filter((o) => !o.only || o.only === mode).map(({ only, rest, ...o }) => (mode === "rest" && rest ? { ...o, ...rest } : o));
}
// 不指定平台时按全部已知参数处理（兼容旧调用）。
const optionsOf = (platform) => (platform ? flashOptionsFor(platform) : FLASH_OPTIONS);
export const FLASH_MODES = { public_dom: "公开页面观察", public_rest: "公开 REST 接口轮询" };
export const flashModeText = (mode) => FLASH_MODES[mode] ?? mode ?? "—";

// 校验草稿：逐项范围检查加两条跨字段规则。返回 { key: 错误文字 }，空对象表示通过。
export function flashOptionErrors(draft, platform) {
  const errors = {};
  for (const o of optionsOf(platform)) {
    const v = draft[o.key];
    if (v === undefined) continue;
    if (!Number.isInteger(v)) errors[o.key] = "请输入整数";
    else if (v < o.min || v > o.max) errors[o.key] = `范围 ${o.min}–${o.max}`;
  }
  if (!errors.retry_seconds && !errors.max_backoff_seconds && draft.retry_seconds > draft.max_backoff_seconds) errors.retry_seconds = "不能大于退避上限";
  if (!errors.raw_days && !errors.retention_days && draft.raw_days > draft.retention_days) errors.raw_days = "不能长于业务记录保留";
  return errors;
}

// 只提交改动过的项（PUT 合并保存，未传的保持原值）；不传 mode 与微信 collector_type，也不传该平台不适用的参数。
export function flashOptionsDiff(current = {}, draft = {}, platform) {
  const changed = {};
  for (const key of [...optionsOf(platform).map((o) => o.key), "collector_enabled"]) {
    if (key in draft && draft[key] !== current[key]) changed[key] = draft[key];
  }
  return changed;
}

const STATE_TEXT = { running: "运行中", paused: "已暂停", stopped: "已停止", connecting: "连接中", retrying: "重连中", blocked: "已阻断" };
const DESIRED_TEXT = { running: "运行", paused: "暂停", stopped: "停止" };
export const FLASH_REASONS = {
  offline: "网络不可用", timeout: "连接超时", disconnected: "页面连接中断", network_or_io: "网络或磁盘读写失败",
  http_401: "来源拒绝访问（401）", http_403: "来源拒绝访问（403）", http_429: "来源限制访问频率", robots_denied: "robots 规则不允许", robots_unavailable: "读不到 robots 规则",
  challenge: "来源要求人工验证", navigation_changed: "页面跳转到别处", timeline_unrecognized: "认不出快讯列表", parse_failure: "解析失败",
  extractor_init: "页面解析器初始化失败", queue_overflow: "本机队列超过 512 批", invalid_entry: "单条消息校验失败", spool_invalid: "暂存文件损坏",
  database_write: "数据库写入失败", worker_exit: "采集进程异常退出", no_checkpoint_overlap: "断点前的消息已不在列表中",
  range_not_visible: "补采区间不在页面可见范围", coverage_unverified: "无法核实整个补采区间", heartbeat_timeout: "心跳超时",
  // 方程式新闻（eqn_feed.py）：三路公开接口的请求、解析与补采。
  eqn_transport: "连不上方程式新闻接口（网络错误）", eqn_http_429: "上游限制访问频率（429）", eqn_invalid_response: "接口返回格式对不上",
  eqn_invalid_json: "接口返回的不是有效 JSON", eqn_response_too_large: "接口返回内容过大", eqn_unknown_channel: "接口频道不认识",
  eqn_invalid_entry: "单条异动校验失败", eqn_no_baseline: "还没有建立基线，不能补采", eqn_page_budget: "补采翻页超过单次上限",
  eqn_anchor_missing: "找不到断点对应的异动，缺口无法核实", eqn_cursor_loop: "接口翻页游标循环", eqn_invalid_cursor: "接口翻页游标无效",
  eqn_unexpected_page: "接口翻页结果不符合预期", eqn_coverage_unverified: "无法核实整个补采区间", eqn_job_active: "已有同步或补采在进行",
};
export function flashReason(code) {
  if (!code) return "";
  if (FLASH_REASONS[code]) return FLASH_REASONS[code];
  const http = /^eqn_http_(\d{3})$/.exec(code);
  return http ? `方程式新闻接口返回 ${http[1]}` : code;
}
const STAGE_FLASH = { connect: "连接", page: "页面", ingest: "入库", spool: "暂存", worker: "采集进程", recovery: "补采", sync: "同步", backfill: "补采", database: "数据库",
  eqn_pricechange: "价格异动频道", eqn_oi: "OI 异动频道", eqn_major: "重大行情频道" };
export const flashStage = (stage) => STAGE_FLASH[stage] ?? stage ?? "—";

// ── 方程式新闻的三路频道：settings.checkpoint.channels（中台 management._eqn_status 汇总）──
// 健康只看每路自己的检查、成功与失败：304 或空结果也是一次成功检查；不按最新一条的发布时间判断掉线。
// 中台规则：期望运行时，限流中 → rate_limited；连续失败 ≥ 3、超过 60 秒没有成功检查或有缺口 → degraded；有失败 → retrying；
// 还没成功过 → connecting；不期望运行时取进程状态。
export const EQN_CHANNELS = [["pricechange", "价格异动"], ["oi", "OI 异动"], ["major", "重大行情"]];
const CHANNEL_HEALTH = {
  running: { text: "正常", tone: "ok" }, connecting: { text: "等待首次成功检查", tone: "busy" }, retrying: { text: "重试中", tone: "busy" },
  degraded: { text: "异常", tone: "bad" }, rate_limited: { text: "上游限流", tone: "busy" },
  paused: { text: "已暂停", tone: "off" }, stopped: { text: "已停止", tone: "off" }, blocked: { text: "已阻断", tone: "bad" },
};
const tally = (v) => (Number.isSafeInteger(v) && v >= 0 ? v : 0);
export function eqnChannels(s) {
  const raw = s?.checkpoint?.channels;
  if (!raw || typeof raw !== "object") return [];
  return EQN_CHANNELS.map(([key, label]) => {
    const c = raw[key] && typeof raw[key] === "object" ? raw[key] : {};
    const health = CHANNEL_HEALTH[c.health] ?? { text: c.health ?? "读不到", tone: "off" };
    const failures = tally(c.failures);
    const gap = c.gap && typeof c.gap === "object" ? { from: c.gap.from ?? null, reason: c.gap.reason ?? null } : null;
    // degraded 的具体原因，按中台判断顺序列出。
    const why = [];
    if (c.health === "degraded") {
      if (failures >= 3) why.push(`连续失败 ${failures} 次`);
      if (gap) why.push("有缺口待补");
      if (!why.length) why.push("超过 60 秒没有成功检查");
    }
    return {
      key, label, native: c.name ?? null, category: c.category ?? null, health: c.health ?? null, text: health.text, tone: health.tone, why,
      lastCheck: c.last_check_at ?? null, lastSuccess: c.last_success_at ?? null, publishedAt: c.published_at ?? null, lastStored: c.last_stored_at ?? null,
      checks: tally(c.checks), failures, notModified: tally(c.not_modified), responses: tally(c.responses), httpStatus: Number.isSafeInteger(c.http_status) ? c.http_status : null,
      lastError: c.last_error ?? null, nextRetry: c.next_retry_at ?? null, recovering: c.recovering === true, gap, latestId: c.latest_id ?? null, initialized: c.initialized === true,
    };
  });
}

// 运行状态：区分平台开关、采集器开关、期望、实际和健康。tone：ok / busy / bad / off。
export function flashStatus(s) {
  if (!s || s.error) return { text: "读不到状态", short: "读不到", tone: "bad", detail: "检查中台是否可用" };
  const rest = s.options?.mode === "public_rest";
  if (!s.enabled) return { text: "平台关闭", tone: "off", detail: "平台开关关着，采集进程待命" };
  if (s.options?.collector_enabled === false) return { text: "采集器关闭", tone: "off", detail: "平台开着，采集器开关关着" };
  if (s.health === "heartbeat_timeout") return { text: "心跳超时", tone: "bad", detail: "期望运行，但超过 3 个心跳没有回报" };
  if (s.state === "blocked" || s.health === "blocked") return { text: "已阻断", tone: "bad", detail: flashReason(s.last_error) || "需要人工检查后重试或重启" };
  // 方程式新闻的汇总健康：进程在运行，但三路频道里有限流或异常。
  if (s.health === "rate_limited") {
    const until = s.checkpoint?.limited_until;
    return { text: "上游限流", tone: "busy", detail: `上游返回 429，${until ? `${when(until)} 前` : ""}暂停请求，到点自动恢复` };
  }
  if (s.health === "degraded") {
    const bad = eqnChannels(s).filter((c) => c.health === "degraded");
    return { text: "部分频道异常", short: "频道异常", tone: "bad", detail: bad.length ? bad.map((c) => `${c.label}${c.why.join("、")}`).join("；") : "有频道连续失败、超过 60 秒没有成功检查或有缺口待补" };
  }
  if (s.state === "retrying") return { text: rest ? "重试中" : "重连中", tone: "busy", detail: s.last_error ? flashReason(s.last_error) : rest ? "请求失败后按退避重试" : "连接失败后按退避重试" };
  if (s.state === "connecting") return { text: "连接中", tone: "busy", detail: rest ? "正在进行首次检查" : "正在打开页面" };
  if (s.desired !== s.state && s.desired) return { text: `${STATE_TEXT[s.state] ?? s.state ?? "未知"}，正在切换到${DESIRED_TEXT[s.desired] ?? s.desired}`, short: "切换中", tone: "busy", detail: "命令已受理，等待采集进程执行" };
  if (s.state === "running") return { text: "运行中", tone: "ok", detail: rest ? "三路频道按轮询间隔检查，关闭运营台不影响" : "常驻采集，关闭运营台不影响" };
  return { text: STATE_TEXT[s.state] ?? s.state ?? "未知", tone: "off",
    detail: s.state === "paused" ? (rest ? "暂停中，已停止轮询，进程待命" : "暂停中，页面已关闭，进程待命") : "已停止，需要启动才会采集" };
}

// 可用操作：按 manageable、双开关与 desired 决定。
export function flashActions(s) {
  const can = Boolean(s && !s.error && s.manageable);
  const live = can && s.enabled && s.options?.collector_enabled !== false;
  const d = s?.desired;
  const no = (why) => ({ enabled: false, why });
  const gate = (ok, why) => (!can ? no("没有管理权限") : !live ? no("平台开关和采集器开关都打开后才能操作") : ok ? { enabled: true } : no(why));
  return [
    { action: "start", label: "启动", ...gate(d === "stopped", "已在运行或暂停中") },
    { action: "pause", label: "暂停", ...gate(d === "running", "当前不在运行") },
    { action: "resume", label: "恢复", ...gate(d === "paused", "只有暂停中可以恢复") },
    { action: "restart", label: "重启", ...gate(d !== "stopped", "已停止时请用启动") },
    { action: "stop", label: "停止", danger: true, ...gate(d !== "stopped", "已经停止") },
    { action: "sync", label: "同步当前列表", ...gate(true) },
  ];
}

// 区间补采校验：带时区时间、起点早于终点、终点不晚于现在、跨度不超过 recovery_seconds。
export function backfillError({ start, end, now = Date.now(), recovery = 3600 }) {
  const a = time(start), b = time(end);
  if (a == null || b == null) return "请填写开始和结束时间";
  if (a >= b) return "开始时间要早于结束时间";
  if (b > now) return "结束时间不能晚于现在";
  if (b - a > recovery * 1000) return `跨度不能超过单次补采上限 ${duration(recovery * 1000)}`;
  return null;
}

// 统计：中台部分毫秒字段是字符串，这里统一转数字；缺样本保持 null。
const STAT_NUMBERS = ["added", "important", "updates", "withdrawn", "compensated", "measured", "avg_ms", "max_ms", "p50_ms", "p95_ms", "p99_ms",
  "p95_capture_ms", "max_capture_ms", "p95_dom_ingest_ms", "max_dom_ingest_ms", "p95_dom_delivery_ms", "max_dom_delivery_ms", "dom_delay_alerts",
  "delay_alerts", "avg_delivery_ms", "avg_official_ms", "live_official_samples", "uptime_seconds", "delay_alert_ms", "important_ratio", "today", "failures", "unresolved",
  "disconnects", "retries", "duplicates", "rejected"];
export function flashStatsOf(raw, platform) {
  const p = raw?.platforms?.find((x) => x.platform === platform);
  if (!p) return null;
  const out = { platform, health: p.health, start: raw.start_time, end: raw.end_time };
  for (const k of STAT_NUMBERS) out[k] = num(p[k]);
  out.hours = (p.hours ?? []).map((h) => ({ at: time(h.bucket), added: num(h.added) ?? 0 }));
  out.minutes = (p.minutes ?? []).map((h) => ({ at: time(h.bucket), added: num(h.added) ?? 0 }));
  return out;
}
export const ms = (v) => (v == null ? "—" : v >= 10000 ? `${(v / 1000).toFixed(1)} 秒` : `${Math.round(v)} 毫秒`);
export const percent = (v) => (v == null ? "—" : `${(v * 100).toFixed(v >= 0.1 ? 0 : 1)}%`);
// 上游发布至入库的实时延迟：只统计实时入库且带官方发布时间的样本（live_official_samples），补采与启动基线不计入。
// 没有样本时说「暂无实时样本」，不显示成 0 毫秒。上游时钟比本机快时样本可能为负（发布时间晚于入库），平均为负时不显示负数。
export function officialLatency(s) {
  const samples = s?.live_official_samples ?? 0;
  if (!samples || s.avg_official_ms == null) return { value: null, text: "暂无实时样本", samples: 0 };
  if (s.avg_official_ms < 0) return { value: s.avg_official_ms, text: "约 0 毫秒", samples, skew: true };
  return { value: s.avg_official_ms, text: ms(s.avg_official_ms), samples };
}
// 新增里实时与补采的拆分：补采（含启动基线）计入新增，但不算实时。
export const liveAdded = (s) => (s?.added == null ? null : Math.max(0, s.added - (s.compensated ?? 0)));

// 过去 n 小时的逐小时新增：按中台 hours 填 0。
export function hourly(stats, { hours = 24, now = Date.now() } = {}) {
  const end = Math.floor(now / 3600000) * 3600000;
  const map = new Map((stats?.hours ?? []).map((h) => [h.at, h.added]));
  return Array.from({ length: hours }, (_, i) => { const at = end - (hours - 1 - i) * 3600000; return { at, added: map.get(at) ?? 0 }; });
}

// 快讯任务记录：trigger 文字和结果合计。方程式新闻轮询接口，常驻任务叫「常驻轮询」。
export const FLASH_TRIGGER = { stream: "常驻连接", sync: "手动同步", backfill: "区间补采", recovery: "断线恢复", start: "启动快照" };
export function flashRunOf(raw) {
  const rest = platformOf(raw.platform)?.rest === true;
  return { ...raw, elapsed: num(raw.elapsed_ms), triggerText: rest && raw.trigger === "stream" ? "常驻轮询" : FLASH_TRIGGER[raw.trigger] ?? raw.trigger,
    done: ["succeeded", "failed"].includes(raw.status) };
}
// 只有允许重试且处于可重试状态的异常提供重试。
export const failureRetryable = (f) => f.retryable === true && f.status === "open";
export const FAILURE_STATUS = { open: "未处理", retrying: "重试中", recovered: "已恢复", closed: "已关闭" };
