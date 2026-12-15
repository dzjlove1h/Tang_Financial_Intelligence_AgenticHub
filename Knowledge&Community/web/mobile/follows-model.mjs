// 我的关注：不依赖页面的规则。接口字段、原因码与操作条件以数据中台 app/web/follows.js 为准。
// 关注只是数据中台里的本人订阅，不改动成员在各平台上的真实关注关系。

export const DEFAULT_STORAGE_DAYS = 30;
export const SEARCH_POLL_MS = 2500;
export const PROFILE_CHECKS = 32;
export const FREQUENCIES = [[0, "仅手动"], [900, "每 15 分钟"], [3600, "每小时"], [21600, "每 6 小时"], [86400, "每天"]];
export const PENDING = new Set(["wechat_lookup_pending", "browser_lookup_pending", "wechat_desktop_pending"]);

export const HINTS = {
  wechat: "公众号全名、gh_ 原始 ID 或文章链接",
  xiaohongshu: "昵称、小红书号、主页或笔记链接",
  x: "@用户名、主页或推文链接",
  douyin: "主页链接或作品分享链接",
};
export const HELP = {
  wechat: "输入公众号全名或 gh_ 开头的原始 ID 查询本机资料，也可以粘贴主页或文章链接。只在后台读取。",
  xiaohongshu: "本机授权并登录后可查找小红书用户。选中后会核对主页，请确认小红书号和简介。",
  x: "昵称只搜索本系统已有来源。查找新博主请输入准确的用户名或原站链接。",
  douyin: "昵称只搜索本系统已有来源。粘贴作品链接只获取这条作品，粘贴主页链接可以手动查找最新一条。",
};

// 原因码文案与 follows.js 保持一致，补充成员端会遇到的权限与输入错误。
export const REASONS = {
  x_unexpected_redirect: "原站重定向，未确认作者。", x_http_429: "原站限制访问，已停止本次采集。",
  redirect: "原站发生跳转，已停止读取。", x_access_denied: "X 拒绝了访问。", x_profile_not_found: "原站查无该账号。",
  x_fetch_failed: "无法连接 X，请检查网络和证书。", x_profile_protected: "账号内容受保护。",
  x_latest_mismatch: "登录页与公开主页的最新推文不一致，已停止写入。请稍后重新核对。",
  x_account_id_changed: "当前用户名对应的作者 ID 已变更，请重新确认作者。",
  x_timeline_unavailable: "未能读取作者的原创列表。", x_author_mismatch: "推文作者与账号不一致。",
  wechat_reader_not_configured: "本机微信索引未授权，可以粘贴公众号文章链接。",
  wechat_desktop_pending: "正在等待微信桌面读取，请保持微信搜一搜页面打开。",
  wechat_choice_expired: "本次请求已过期，请检查本机微信后重新搜索。",
  wechat_desktop_busy: "微信正在处理其他采集或查询，请等它完成后重新搜索。",
  wechat_desktop_disabled: "当前成员未开启微信桌面查询。",
  weixinmp_account_ambiguous: "存在无法区分的同名公众号，请改用具体文章链接。",
  weixinmp_profile_identity_mismatch: "微信主页与所选账号不符，已停止。",
  weixinmp_profile_already_open: "该公众号主页已打开。请自行刷新后使用普通搜索。",
  weixinmp_profile_not_rendered: "未能核实公众号主页，请检查微信。",
  weixinmp_profile_not_refreshed: "未检测到新资料，不能确认最新文章。请在微信中检查该主页。",
  weixinmp_latest_unconfirmed: "无法确认最新头条，已停止。",
  weixinmp_article_card_missing: "公众号主页没有可核对的文章。",
  weixinmp_search_stale: "微信搜索页已变化，请重新搜索并保持页面打开。",
  weixinmp_verification_required: "微信要求验证，请本人在微信完成验证。",
  weixinmp_search_limited: "微信搜索受限，已停止。请稍后重试。",
  weixinmp_refresh_failed: "微信桌面读取失败，请检查登录状态和搜一搜页面。",
  weixinmp_login_required: "请先在电脑微信登录，再重新搜索。",
  weixinmp_control_unavailable: "微信控件暂不可见。请保持窗口可见后重新搜索。",
  weixinmp_request_failed: "微信原文请求失败，请检查网络。",
  weixinmp_http_error: "微信原文暂不可访问，已停止。请在微信中确认是否可读。",
  weixinmp_redirect: "微信原文发生跳转，已停止。请在微信中检查访问条件。",
  weixinmp_profile_cache_stale: "微信主页资料已过期，请先刷新公众号主页。",
  weixinmp_profile_cache_unavailable: "微信主页资料暂不可读，请检查本机微信。",
  weixinmp_article_identity_mismatch: "原文身份与公众号主页不一致，已停止。",
  weixinmp_title_mismatch: "原文标题已变化，请重新核对最新文章。",
  worker_lease_expired: "采集进程超时，任务已由队列接管。",
  wechat_lookup_pending: "正在等待本机微信只读索引…",
  wechat_not_found: "本机索引中没有匹配这个全名或原始 ID 的公众号。",
  wechat_ambiguous: "存在多个同名公众号，请粘贴具体文章链接。",
  wechat_cache_unavailable: "本机微信索引暂不可读。",
  wechat_cache_stale: "微信资料已过期。可以先关注，再打开该公众号主页刷新文章列表。",
  waiting_for_refresh: "正在等微信更新公众号资料，检测到更新会自动获取一篇。也可以在微信里手动刷新公众号主页。",
  wechat_refresh_timeout: "24 小时内未完成刷新。请刷新微信主页后手动获取。",
  latest_unconfirmed: "原站没有可核实的最新发布时间。", exact_handle_required: "请输入准确的 X 用户名或主页地址。",
  platform_disabled: "平台采集已关闭，可以仅保存关注。", login_required: "本地会话需要登录。",
  no_new_visible_cards: "主页作品区未显示可核对的作品，无法判断最新一条。可以粘贴公开作品链接手动获取。",
  profile_redirected: "主页发生跳转，请确认作者。",
  TimeoutError: "原站页面读取超时，请核对链接后再决定是否重新获取。",
  douyin_manual_only: "抖音只支持手动获取。", publication_time_missing: "原站未提供可核对的发布时间。",
  missing_profile_note_link: "小红书主页未提供可读取的笔记链接。",
  profile_check_required: "请选择账号，核对主页和最新发布时间。",
  invalid_search_term: "请使用 1 至 64 个字的关键词、昵称、账号或官方链接。",
  search_unconfirmed: "暂时无法核对原站搜索结果，请使用作者主页链接。",
  no_matching_users: "原站没有匹配的用户。", publication_time_mismatch: "笔记与主页发布时间不一致，已停止采集。",
  background_only: "微信只允许后台采集，请先配置后台采集器。", manual_only: "仅在你点击时获取一次。",
  background_check_required: "需由本机微信后台核验最新文章。", list_unavailable: "暂时无法读取作品列表。",
  author_identity_unverified: "原站没有提供足够的作者身份证明。", author_mismatch: "链接作者与账号不符。",
  legacy_identity_review: "已有来源的身份需要人工核对。", identity_conflict: "账号标识与已有记录冲突。",
  rate_limited: "平台限制访问，请稍后再试。", verification_required: "原站要求验证，已停止读取。",
  invalid_platform_url: "请使用所选平台的官方 HTTPS 链接。", official_link_required: "查找新账号需要官方链接。",
  page_has_no_selected_content: "当前页面没有可验证的作者资料。", page_unavailable: "原站页面暂不可读。",
  candidate_expired: "候选资料已过期，请重新查找。", candidate_not_found: "候选已失效，请重新查找。",
  archived: "来源已归档。", paused: "来源已暂停。", cancelled: "任务已停止。", policy_blocked: "现有留存规则禁止保存。",
  storage_consent_required: "请先确认内容留存期限。", source_inactive: "来源当前不可采集。",
  browser_lookup_pending: "正在用本机浏览器核验作者…", browser_unavailable: "无法启动本机只读浏览器。",
  reader_busy: "本机查询较多，请稍后再试。", session_busy: "请等待本机登录窗口关闭。",
  author_or_work_mismatch: "该作品不属于所选博主，未入库。", douyin_work_required: "请粘贴抖音视频或图文作品链接。",
  browser_reader_not_configured: "本机浏览器未授权。", video_unavailable: "原站未提供可读取的视频。",
  network_error: "暂时无法连接，请检查网络后重试。", access_denied: "原站拒绝了访问，请检查内容是否公开。",
  URLError: "下载失败，请检查网络和本机证书。", subscription_cancelled: "订阅已取消。",
  administrator_required: "这个来源由企业管理员维护，成员只能关注或取消关注。",
  "Administrator required": "这个来源由企业管理员维护，成员只能关注或取消关注。",
  personal_session_required: "请先登录成员账号。", schedule_not_allowed: "该平台不支持定时采集。",
  operation_conflict: "这次操作的内容已变化，请重新提交。", job_cancelled: "任务已停止，不能重试。",
  wechat_profile_required: "请先选择公众号资料。", "Source not found": "来源不存在或已不可见。",
  source_not_found: "来源不存在或已不可见。", "Collection job not found": "采集记录不存在。",
  lookup_timeout: "本机查询没有及时响应，请稍后重试。",
};
export const JOBS = { queued: "等待采集", running: "采集中", retrying: "等待重试", failed: "采集失败", succeeded: "已完成" };
export const STAGES = { launch: "启动采集", worker: "执行任务", discovery: "查找最新内容", detail: "读取详情", ingestion: "写入文章", archive: "保存媒体" };
const STATUS_TEXT = { 0: "网络不可用，请检查连接后重试", 403: "当前没有操作权限", 404: "记录不存在或已失效", 409: "状态已变化，请刷新后再试",
  413: "内容过长", 422: "请检查输入后重试", 429: "请求太频繁，请稍后再试" };

export const platformName = (platforms, id) => platforms.get(id) || id;
export const noun = (platform) => (platform === "wechat" ? "篇" : "条");

export function reasonText(code, platform) {
  if (code === "login_required" && platform === "douyin") return "抖音要求登录才能读取此页面，已停止。其他公开作品可以单独尝试。";
  if (code === "login_required" && ["xiaohongshu", "x"].includes(platform)) return "请在本机专用登录窗口完成官网验证后重试，无需提供密码、验证码或 Cookie。";
  return REASONS[code] || "";
}

export function errorText(error, platform) {
  return reasonText(error?.code, platform) || STATUS_TEXT[error?.status] || (error?.status >= 500 ? "服务暂时不可用，请稍后重试" : "操作没有完成，请稍后重试");
}

// 数据中台错误为 {code, message, detail}，detail 是原因码；校验错误的 detail 是数组。
export function errorCode(data, status) {
  if (typeof data?.detail === "string") return data.detail;
  if (typeof data?.code === "string" && data.code !== "not_found") return data.code;
  return status === 0 ? "network_error" : "";
}

// 网络中断与 502/503/504 时原样重发同一请求体，保证操作号和参数不变。
export const retryable = (status) => [0, 502, 503, 504].includes(status);
export const searchPollLimit = (state) => (state === "wechat_lookup_pending" ? 16 : 36);
// 首次获取与手动获取：前一分钟每 3 秒，之后每 10 秒，6 分钟封顶。
export const statusDelay = (tick) => (tick < 20 ? 3000 : tick < 50 ? 10000 : null);
export const isActive = (s) => ["queued", "running", "retrying"].includes(s?.job_status);

export function frequencyLabel(seconds) {
  const known = FREQUENCIES.find(([value]) => value === seconds);
  if (known) return known[1];
  if (!seconds) return "仅手动";
  if (seconds % 86400 === 0) return `每 ${seconds / 86400} 天`;
  if (seconds % 3600 === 0) return `每 ${seconds / 3600} 小时`;
  return `每 ${Math.round(seconds / 60)} 分钟`;
}

export function stamp(value, now = Date.now()) {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return "";
  const parts = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
    .formatToParts(date).reduce((all, part) => ({ ...all, [part.type]: part.value }), {});
  const day = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" });
  const time = `${parts.hour}:${parts.minute}`;
  if (day.format(date) === day.format(now)) return "今天 " + time;
  if (day.format(date) === day.format(now - 864e5)) return "昨天 " + time;
  return `${parts.month}/${parts.day} ${time}`;
}

export function ago(value, now = Date.now()) {
  const start = Date.parse(value);
  if (!Number.isFinite(start)) return "";
  const minutes = Math.floor((now - start) / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  if (minutes < 1440) return `${Math.floor(minutes / 60)} 小时前`;
  return stamp(value, now).replace(/ \d\d:\d\d$/, "");
}

// 最近一次采集失败且未被人为停止。企业来源由管理员在运营台处理，只在详情里说明。
export const lastFailed = (s) => Boolean(s?.job_status === "failed" && s.reason_code !== "cancelled" && s.business_status !== "archived");
// 需要成员本人处理：只算本人来源。
export function needsAttention(s) {
  return Boolean(s?.subscribed !== false && s.scope !== "organization" && lastFailed(s));
}

// 列表右侧的状态：正常时不显示，避免每行都有同样的标记。企业来源的任务状态由管理员维护，列表里不提示。
export function followBadge(s) {
  if (s.business_status === "archived") return { tone: "mute", label: "已归档" };
  if (s.subscribed === false) return null;
  if (s.business_status === "paused") return { tone: "mute", label: "已暂停" };
  if (s.scope === "organization") return s.platform_enabled === false ? { tone: "mute", label: "平台未开启" } : null;
  if (s.refresh_deadline) return { tone: "run", label: "等待刷新", spin: true };
  if (isActive(s)) return { tone: "run", label: s.job_status === "retrying" ? "等待重试" : "获取中", spin: true };
  if (needsAttention(s)) return { tone: "warn", label: "需处理" };
  if (s.platform_enabled === false) return { tone: "mute", label: "平台未开启" };
  return null;
}

export function followLine(s, now = Date.now()) {
  const organization = s.scope === "organization";
  if (organization && s.business_status !== "paused") {
    return { text: "企业统一采集 · " + (s.last_new_content_at ? ago(s.last_new_content_at, now) + "有新内容" : s.last_success_at ? "暂无新内容" : "还没有获取过") };
  }
  if (needsAttention(s)) return { warn: true, text: reasonText(s.reason_code, s.platform) || (STAGES[s.failure_stage] ? STAGES[s.failure_stage] + "失败" : "采集失败") };
  if (s.refresh_deadline) return { text: "等待微信刷新，最晚 " + stamp(s.refresh_deadline, now) };
  if (isActive(s)) return { text: s.job_status === "queued" ? "已排队，等待采集" : s.job_status === "retrying" ? "等待自动重试" : "正在获取最新内容" };
  if (s.business_status === "paused") return { text: organization ? "企业已暂停采集" : "已暂停 · 恢复后按原频率获取" };
  const how = organization ? "企业统一采集" : s.platform === "douyin" ? "仅手动获取" : frequencyLabel(s.schedule_enabled ? s.interval_seconds : 0);
  const fresh = s.last_new_content_at ? ago(s.last_new_content_at, now) + "有新内容" : s.last_success_at ? "暂无新内容" : "还没有获取过";
  return { text: how + " · " + fresh };
}

export function summarize(rows, order = []) {
  const counts = new Map();
  for (const row of rows) counts.set(row.platform, (counts.get(row.platform) || 0) + 1);
  const platforms = [...order.filter((id) => counts.has(id)), ...[...counts.keys()].filter((id) => !order.includes(id))];
  return { total: rows.length, attention: rows.filter(needsAttention).length, platforms: platforms.map((id) => [id, counts.get(id)]) };
}

// 搜索结果：候选账号来自服务端，只用它返回的 candidate_id；本系统来源用 source_id。
export function resultKind(item) {
  if (item.candidate_id || item.wechat_choice_id) return item.subscribed ? "followed" : "candidate";
  return item.subscribed ? "followed" : "local";
}
export const needsProfileCheck = (item) => ["wechat_search", "user_search"].includes(item.evidence_kind);

export function profileCheckBody(item, attempt) {
  if (item.evidence_kind === "wechat_search") {
    return { platform: "wechat", input: item.display_name, wechat_choice_id: item.wechat_choice_id, poll_only: attempt > 0 };
  }
  return { platform: item.platform, input: item.home_url, ...(item.platform === "x" ? { candidate_id: item.candidate_id } : {}) };
}

// 核对结果：pending 时继续等待；否则只接受与所选账号一致的唯一资料。
export function verifyProfile(item, result) {
  if (PENDING.has(result.external_status)) return { pending: true };
  if (result.external_status !== "ok") throw Object.assign(new Error(result.external_status), { code: result.external_status });
  const [profile] = result.items || [];
  const desktop = item.evidence_kind === "wechat_search";
  const same = result.items?.length === 1 && (desktop
    ? profile.reader === "wechat_desktop" && profile.external_account_id && profile.display_name === item.display_name && profile.issuer === item.issuer
    : profile.evidence_kind === "profile" && profile.external_account_id === item.external_account_id);
  if (!same) throw Object.assign(new Error("author_mismatch"), { code: "author_mismatch" });
  return { profile };
}

// 候选账号已对应本系统来源时，优先沿用：本人来源 > 企业来源。避免为企业已采集的账号再建个人副本。
export function existingSource(candidate) {
  const list = candidate?.visible_sources || [];
  return list.find((s) => s.scope === "personal") || list.find((s) => s.scope === "organization") || null;
}

export function fetchChoices(c) {
  const choices = [];
  if (c.can_request || c.can_wait_for_refresh) {
    const n = noun(c.platform);
    if (c.can_wait_for_refresh) choices.push({ value: "when_fresh", title: "关注，等微信刷新后获取", note: "最长等待 24 小时。微信更新主页资料后自动获取最新一篇，期间不会弹出微信窗口。" });
    else if (c.work_url) choices.push({ value: "specified", title: "关注并获取这条作品", note: "只获取你粘贴的作品，核对作者后入库。" });
    else if (c.platform === "douyin") choices.push({ value: "latest_one", title: "关注并从主页获取一次", note: "只获取一次主页最新作品，之后需要你手动获取。" });
    else choices.push({ value: "latest_one", title: `关注并获取最新一${n}`, note: "通常几分钟内完成，完成后可以直接阅读。" });
  }
  choices.push({ value: "none", title: "仅保存关注", note: c.can_request || c.can_wait_for_refresh ? "暂不获取，等下次定时采集或你手动获取。" : reasonText(c.reason_code, c.platform) || "暂时不能获取，先保存关注。" });
  return choices;
}

export function confirmBody(candidate, choice, { storageDays = DEFAULT_STORAGE_DAYS, interval = 0 } = {}, operationId) {
  const body = { candidate_id: candidate.candidate_id, operation_id: operationId, scope: "personal", initial_fetch: choice };
  if (choice !== "none") {
    body.storage_days = storageDays;
    if (candidate.platform !== "douyin" && interval) body.interval_seconds = interval;
  }
  return body;
}

// 管理操作与 follows.js 相同：只有本人来源可以手动获取、改频率、暂停；企业来源由运营台管理员维护。
export function manageActions(s) {
  const actions = { retry: false, fetch: false, works: false, storage: false, schedule: false, pause: false, resume: false, unsubscribe: false, subscribe: false };
  const active = isActive(s);
  const paused = s.business_status === "paused";
  if (s.scope === "personal" && s.subscribed && s.business_status !== "archived") {
    if (!paused && s.platform_enabled && s.external_account_id && !active) {
      actions.retry = s.platform === "wechat" && s.job_status === "failed" && s.job_collector_type === "weixinmp_v2"
        && !s.storage_pending && !["cancelled", "wechat_refresh_timeout"].includes(s.reason_code);
      actions.storage = Boolean(s.storage_pending);
      actions.works = s.platform === "douyin";
      actions.fetch = true;
    }
    actions.schedule = !active && !s.storage_pending && s.platform !== "douyin" && Boolean(s.external_account_id);
    actions.pause = !paused;
    actions.resume = paused;
  }
  if (s.subscribed) actions.unsubscribe = true;
  else if (s.business_status !== "archived") actions.subscribe = true;
  return actions;
}

export function fetchBody(s, operationId, storageDays) {
  return { operation_id: operationId, ...(s.storage_pending ? { storage_days: storageDays } : {}), ...(s.platform === "wechat" ? { collector_type: "weixinmp_v2" } : {}) };
}
export function worksBody(s, operationId, input, storageDays) {
  return { operation_id: operationId, input, ...(s.storage_pending ? { storage_days: storageDays } : {}) };
}
export function scheduleBody(s, interval) {
  return { enabled: interval > 0, interval_seconds: interval || s.interval_seconds || 3600 };
}

// 最近一次任务所处阶段，用于首次获取进度和详情页说明。
export function jobPhase(s) {
  if (!s?.job_id) return "none";
  if (s.reason_code === "cancelled") return "cancelled";
  if (s.refresh_deadline) return "refresh";
  if (s.job_status === "failed") return "failed";
  if (s.job_status === "succeeded") return s.result === "stored" || s.content_id ? "stored" : "unchanged";
  return s.job_status || "queued";
}

export function progressSteps(s, now = Date.now()) {
  const phase = jobPhase(s);
  const n = noun(s.platform);
  const what = s.purpose === "specified" ? "核对指定作品" : `读取最新一${n}`;
  const steps = [{ state: "done", title: "已保存关注", note: "已加入你的关注列表" }];
  if (phase === "none") return steps;
  steps.push({ state: "done", title: "采集任务已创建", note: "任务在后台排队，关掉这里也会继续" });
  if (["queued", "running", "retrying", "refresh"].includes(phase)) {
    const note = phase === "refresh" ? "正在等微信更新资料，最晚 " + stamp(s.refresh_deadline, now)
      : phase === "queued" ? "排队中，等待采集进程领取" : phase === "retrying" ? "上次未成功，等待自动重试" : "正在读取原站";
    steps.push({ state: "on", title: what, note }, { state: "todo", title: "入库", note: "完成后可以直接阅读" });
  } else if (phase === "stored") {
    steps.push({ state: "done", title: what, note: "已核对作者与发布时间" }, { state: "done", title: "已入库", note: "正文与媒体已保存" });
  } else if (phase === "unchanged") {
    steps.push({ state: "done", title: what, note: "已核对作者与发布时间" }, { state: "done", title: "没有新内容", note: "最新内容此前已入库" });
  } else {
    const stage = STAGES[s.failure_stage];
    steps.push({ state: "fail", title: what, note: (stage ? stage + "：" : "") + (reasonText(s.reason_code, s.platform) || (phase === "cancelled" ? "任务已停止" : "未能完成")) });
  }
  return steps;
}
