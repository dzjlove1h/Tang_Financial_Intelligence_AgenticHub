// 我的关注：成员本人在数据中台的本地订阅，不改动各平台上的真实关注关系。
// 请求只走同源成员网关，会话号与 CSRF 由 member-session.mjs 注入，浏览器里不保存任何令牌。
// 外部文本一律按文本节点渲染；头像用首字，不向平台加载外部图片。不触发 AI 摘要和语音。
import { button, el, icon, platformBadge, platforms, toast } from "./ui.mjs";
import * as M from "./follows-model.mjs";

const ORDER = [...platforms.keys()];
const TONES = ["", " b", " c", " d", " e"];
const PLACES = { wechat: "微信", xiaohongshu: "小红书", x: "X", douyin: "抖音" };
const TRIGGERS = { manual: "手动", schedule: "定时", scheduled: "定时", initial: "首次", follow: "关注时", retry: "重试" };
const GLYPHS = {
  plus: "M12 5v14M5 12h14", check: "M5 12.5l4.5 4.5L19 7.5", search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
  info: "M12 11v6m0-9.5v.3M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", lock: "M7 11V8a5 5 0 0 1 10 0v3M5.5 11h13v9.5h-13z",
  clock: "M12 7v5l3 2M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z",
};
const uuid = () => crypto.randomUUID();
const label = (id) => M.platformName(platforms, id);
const pause = (ms, signal) => new Promise((resolve) => {
  const timer = setTimeout(resolve, ms);
  signal?.addEventListener("abort", () => { clearTimeout(timer); resolve(); }, { once: true });
});

export class FollowError extends Error {
  constructor(status, code) {
    super(code || "http_" + status);
    this.status = status;
    this.code = code;
  }
}

// 网络中断与 502/503/504 时原样重发两次：请求体（含操作号）保持不变。
export async function call(path, { method = "GET", body, signal } = {}) {
  const init = { method, signal, headers: {} };
  if (method !== "GET") {
    init.headers["Content-Type"] = "application/json";
    if (body !== undefined) init.body = JSON.stringify(body);
  }
  for (let attempt = 0; ; attempt++) {
    let response;
    try {
      response = await fetch(path, init);
    } catch (error) {
      if (signal?.aborted) throw error;
      if (attempt < 2) { await pause(600 * (attempt + 1), signal); continue; }
      throw new FollowError(0, "network_error");
    }
    if (M.retryable(response.status) && attempt < 2) {
      await response.body?.cancel();
      await pause(600 * (attempt + 1), signal);
      continue;
    }
    const data = response.status === 204 ? {} : await response.json().catch(() => ({}));
    if (!response.ok) throw new FollowError(response.status, M.errorCode(data, response.status));
    return { status: response.status, data };
  }
}

function glyph(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", GLYPHS[name]);
  svg.append(path);
  return svg;
}
function face(entry) {
  const text = String(entry.display_name || entry.handle || "?").replace(/^@/, "") || "?";
  const key = String(entry.source_id || entry.candidate_id || text);
  let sum = 0;
  for (const char of key) sum += char.codePointAt(0);
  const node = el("span", "f-face" + TONES[sum % TONES.length], Array.from(text)[0].toUpperCase(), platformBadge(entry.platform));
  node.setAttribute("aria-hidden", "true");
  return node;
}
const scopeTag = (s) => (s?.scope === "organization" ? el("span", "f-tag", "企业来源") : s?.scope === "personal" ? el("span", "f-tag mine", "我添加的") : null);
const pill = (badge) => el("span", "f-pill " + badge.tone, badge.spin ? el("i", "f-spin") : null, badge.label);
const fine = (text, name = "info") => el("p", "f-fine", glyph(name), el("span", null, text));
const hint = (text) => el("p", "f-hint", text);
const loading = (text = "正在读取…") => el("div", "state inline", el("span", "spinner"), el("span", null, text));
const displayName = (s) => s.display_name || s.handle || "未命名来源";

function evidence(item) {
  if (item.evidence_kind === "wechat_profile_cache") return item.matched_by === "article" ? "本机头条链接匹配" : item.matched_by === "home" ? "本机主页匹配" : "本机微信资料";
  if (item.evidence_kind === "user_search") return "原站用户搜索";
  if (item.evidence_kind === "wechat_search") return "微信搜一搜";
  if (item.evidence_kind === "profile") return "原站核验";
  return "原站识别";
}
function handleText(item) {
  if (!item.handle) return "";
  if (item.platform === "x") return "@" + String(item.handle).replace(/^@/, "");
  if (item.platform === "xiaohongshu") return "小红书号 " + item.handle;
  return item.handle;
}

export function createFollows() {
  const dialog = el("dialog", "f-panel");
  dialog.setAttribute("aria-labelledby", "f-heading");
  document.body.append(dialog);
  let epoch = 0;
  let controller = null;
  let timer = 0;
  let current = null;
  const history = [];
  const ops = new Map();
  const caps = new Map();
  let cache = { rows: null, at: 0, more: false };
  let notice = "";
  let noticeTimer = 0;
  let repaintEntry = null;
  const finder = { platform: ORDER[0], query: "", data: null, desktopId: null };

  dialog.addEventListener("cancel", (event) => { event.preventDefault(); close(); });
  // 只有点在面板外的遮罩上才关闭；面板自身的留白也会以 dialog 为事件目标。
  dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const r = dialog.getBoundingClientRect();
    if (event.clientY < r.top || event.clientY > r.bottom || event.clientX < r.left || event.clientX > r.right) close();
  });
  window.addEventListener("hashchange", close);

  function close() {
    epoch++;
    clearTimeout(timer);
    controller?.abort();
    history.length = 0;
    current = null;
    notice = "";
    if (dialog.open) dialog.close();
    dialog.replaceChildren();
    // 弹窗里改过关注时，关闭后刷新「我的」里的数量。
    if (!cache.at) repaintEntry?.();
  }
  // 弹窗在顶层，页面底部的轻提示会被遮住：打开时把提示放在弹窗正文顶部，切换页面后短暂保留。
  function say(text) {
    if (!dialog.open) return toast(text);
    notice = text;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => { notice = ""; dialog.querySelector(".f-notice")?.remove(); }, 2800);
    paintNotice();
  }
  function paintNotice() {
    dialog.querySelector(".f-notice")?.remove();
    if (!notice) return;
    const node = el("p", "f-notice", glyph("check"), el("span", null, notice));
    node.setAttribute("role", "status");
    dialog.querySelector(".f-body")?.prepend(node);
  }
  // go 记入返回栈；swap 只替换当前页（例如确认后进入进度页，返回时回到查找）。
  function go(view, { root = false } = {}) {
    if (root) history.length = 0;
    else if (current) history.push(current);
    current = view;
    return view();
  }
  function swap(view) {
    current = view;
    return view();
  }
  function back() {
    const previous = history.pop();
    if (!previous) return close();
    current = previous;
    return previous();
  }

  function show({ title, tools, foot, size = "tall", keep = false }, ...body) {
    epoch++;
    clearTimeout(timer);
    controller?.abort();
    controller = new AbortController();
    const scroll = dialog.scrollTop;
    const heading = typeof title === "string" ? el("h2", null, title) : title;
    heading.id = "f-heading";
    const status = el("p", "f-error");
    status.setAttribute("role", "alert");
    // 错误提示与底部操作一起吸底，长页面滚动时也看得到。
    const lead = history.length ? button("icon-btn", icon("back"), () => back(), { "aria-label": "返回" }) : null;
    dialog.className = "f-panel " + size;
    dialog.replaceChildren(...[
      el("header", "f-head", el("div", "f-head-l", lead, heading), el("div", "f-head-r", tools, button("icon-btn", icon("close"), close, { "aria-label": "关闭" }))),
      el("div", "f-body", ...body),
      el("div", "f-dock", status, foot ? el("div", "f-foot", ...[foot].flat()) : null),
    ]);
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = keep ? scroll : 0;
    paintNotice();
    const page = { epoch, signal: controller.signal, status, alive: () => page.epoch === epoch && dialog.open };
    return page;
  }
  function note(error, platform) {
    if (error?.name === "AbortError") return;
    const text = typeof error === "string" ? error : M.errorText(error, platform);
    const line = dialog.querySelector(".f-error");
    if (dialog.open && line) line.textContent = text;
    else toast(text);
  }
  function act(text, fn, cls = "btn") {
    return button(cls, text, async (event) => {
      const control = event.currentTarget;
      if (control.disabled) return;
      control.disabled = true;
      const line = dialog.querySelector(".f-error");
      if (line) line.textContent = "";
      try { await fn(); } catch (error) { note(error); } finally { control.disabled = false; }
    });
  }
  // 写操作没有收到明确结果（断网或 5xx）时保留操作号：同一按钮、同样参数再次提交时沿用，避免重复建任务。
  async function write(key, path, payload, method = "POST") {
    const sig = JSON.stringify(payload);
    const held = ops.get(key);
    const id = held?.sig === sig ? held.id : uuid();
    ops.set(key, { sig, id });
    try {
      const result = await call(path, { method, body: { ...payload, operation_id: id } });
      ops.delete(key);
      return result;
    } catch (error) {
      if (error.status !== 0 && !(error.status >= 500)) ops.delete(key);
      throw error;
    }
  }
  const invalidate = () => { cache.at = 0; };

  async function following(force = false, signal) {
    if (!force && cache.rows && Date.now() - cache.at < 15000) return cache.rows;
    const rows = [];
    let cursor = null;
    let pages = 0;
    do {
      const { data } = await call("/v2/follows?state=following&limit=100" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""), { signal });
      rows.push(...data.items);
      cursor = data.next_cursor;
    } while (cursor && ++pages < 10);
    cache = { rows, at: Date.now(), more: Boolean(cursor) };
    return rows;
  }
  async function capability(platform) {
    if (!caps.has(platform)) {
      caps.set(platform, call("/v2/account-capabilities?platform=" + encodeURIComponent(platform)).then((r) => r.data, () => { caps.delete(platform); return null; }));
    }
    return caps.get(platform);
  }

  // ── 我的：关注分组 ───────────────────────────────
  function menu(text, trailing, onClick) {
    return button("me-row", [el("span", null, text), trailing, icon("chevronRight")], onClick);
  }
  function entry() {
    const sum = el("p", "f-sum");
    sum.hidden = true;
    const total = el("em", "f-count", "读取中…");
    const attention = el("em", "f-count warn");
    const attentionRow = menu("需要处理", attention, () => go(() => list({ filter: "attention" }), { root: true }));
    attentionRow.hidden = true;
    const group = el("section", "me-group f-group", el("h3", null, "我的关注"), sum,
      menu("关注列表", total, () => go(() => list(), { root: true })), attentionRow,
      button("me-row f-add", [el("span", null, "新增关注"), glyph("plus")], () => go(() => find(), { root: true })));
    const paint = (rows) => {
      const summary = M.summarize(rows, ORDER);
      sum.replaceChildren(...summary.platforms.map(([id, count]) => el("span", null, label(id) + " ", el("b", null, String(count)))));
      sum.hidden = !summary.total;
      total.textContent = summary.total ? `${summary.total}${cache.more ? "+" : ""} 个来源` : "还没有关注";
      attention.textContent = String(summary.attention);
      attentionRow.hidden = !summary.attention;
    };
    repaintEntry = () => { if (group.isConnected) following().then(paint, () => {}); };
    if (cache.rows) paint(cache.rows);
    following().then(paint, () => { if (!cache.rows) total.textContent = "暂时无法读取"; });
    return group;
  }

  // ── 关注列表 ─────────────────────────────────────
  function followRow(s, unfollowed = false) {
    const line = unfollowed ? { text: "已取消关注" + (s.business_status === "archived" ? " · 来源已归档" : " · 可以随时恢复") } : M.followLine(s);
    const badge = unfollowed ? null : M.followBadge(s);
    return button("f-row", [face(s),
      el("span", "f-main", el("span", "f-name", el("b", null, displayName(s)), scopeTag(s)), el("small", line.warn ? "warn" : null, line.text)),
      badge && pill(badge), icon("chevronRight")].filter(Boolean), () => go(() => detail(s.source_id)));
  }
  async function list(view = {}) {
    const { state = "following", platform = "", filter = "" } = view;
    const seg = el("div", "seg",
      button(null, "关注中", () => swap(() => list({ state: "following" })), { "aria-pressed": String(state === "following") }),
      button(null, "已取消", () => swap(() => list({ state: "unfollowed" })), { "aria-pressed": String(state === "unfollowed") }));
    const chips = el("div", "f-chips");
    const box = el("div", "f-list", loading());
    const page = show({ title: "我的关注", tools: button("f-link", "＋ 新增", () => go(() => find())) },
      seg, chips, box, fine("关注只在本系统内生效，不会改动你在各平台上的真实关注关系。"));
    try {
      let rows;
      let next = null;
      if (state === "following") rows = await following(false, page.signal);
      else ({ data: { items: rows, next_cursor: next } } = await call("/v2/follows?state=unfollowed&limit=50", { signal: page.signal }));
      if (!page.alive()) return;
      const summary = M.summarize(rows, ORDER);
      const chip = (text, pressed, next, cls = "f-chip") => button(cls, text, () => swap(() => list(next)), { "aria-pressed": String(pressed) });
      chips.replaceChildren(...[chip(`全部 ${summary.total}`, !platform && !filter, { state }),
        ...summary.platforms.map(([id, count]) => chip([platformBadge(id), `${label(id)} ${count}`], platform === id, { state, platform: id })),
        state === "following" && summary.attention ? chip(`需处理 ${summary.attention}`, filter === "attention", { state, filter: "attention" }, "f-chip warn") : null].filter(Boolean));
      const followingCount = state === "following" ? summary.total : cache.rows?.length;
      seg.firstChild.textContent = followingCount == null ? "关注中" : `关注中 ${followingCount}${cache.more ? "+" : ""}`;
      if (state === "unfollowed") seg.lastChild.textContent = `已取消 ${rows.length}${next ? "+" : ""}`;
      const shown = rows.filter((s) => (!platform || s.platform === platform) && (filter !== "attention" || M.needsAttention(s)));
      if (!shown.length) {
        box.replaceChildren(el("div", "state inline", el("strong", null, state === "following" ? "还没有关注" : "没有已取消的关注"),
          state === "following" && button("btn small ghost", "＋ 新增关注", () => go(() => find()))));
        return;
      }
      box.replaceChildren(...shown.map((s) => followRow(s, state === "unfollowed")));
      if (next) {
        let cursor = next;
        const more = act("加载更多", async () => {
          const { data } = await call("/v2/follows?state=unfollowed&limit=50&cursor=" + encodeURIComponent(cursor), { signal: page.signal });
          if (!page.alive()) return;
          more.before(...data.items.filter((s) => !platform || s.platform === platform).map((s) => followRow(s, true)));
          cursor = data.next_cursor;
          if (!cursor) more.remove();
        }, "btn small ghost f-more-btn");
        box.append(more);
      }
    } catch (error) {
      if (!page.alive()) return;
      box.replaceChildren(el("div", "state inline", el("span", null, M.errorText(error)), act("重新读取", () => swap(() => list(view)), "btn small ghost")));
    }
  }

  // ── 新增关注：查找 ───────────────────────────────
  async function find(prefill) {
    if (prefill) Object.assign(finder, prefill, { data: null });
    const platform = finder.platform;
    const seg = el("div", "seg f-pfseg", ...ORDER.map((id) => button(null, [platformBadge(id), label(id)], () => {
      if (id === finder.platform) return;
      Object.assign(finder, { platform: id, query: "", data: null });
      swap(() => find());
    }, { "aria-pressed": String(id === platform) })));
    const input = el("input");
    Object.assign(input, { type: "search", value: finder.query, placeholder: M.HINTS[platform] || "名称或链接", maxLength: 2048, enterKeyHint: "search" });
    input.setAttribute("aria-label", "查找" + label(platform));
    const submit = button(null, "查找");
    submit.type = "submit";
    const form = el("form", "f-search", input, submit);
    const help = hint(M.HELP[platform] || "");
    const extra = el("div", "f-extra");
    const progress = el("p", "f-progress");
    progress.setAttribute("aria-live", "polite");
    const results = el("div", "f-results");
    const page = show({ title: "新增关注" }, seg, form, help, extra, progress, results);
    const paint = () => paintResults(results, finder.data);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const query = input.value.trim();
      if (!query || submit.disabled) return;
      finder.query = query;
      input.blur();
      void runSearch(page, progress, paint, { kind: "auto" });
    });
    if (finder.data) paint();
    const access = await capability(platform);
    if (!page.alive() || !access) return;
    if (access.enabled === false) {
      help.textContent = "该平台的关注暂未开放。";
      input.disabled = submit.disabled = true;
      return;
    }
    if (platform === "x" && access.external_keyword_search) {
      help.textContent = "输入昵称或关键词可以查找 X 用户。英文关键词请用“按昵称查找”。选择后会核对原站作者 ID。";
      extra.append(act("按昵称查找", () => {
        if (!input.value.trim()) return input.focus();
        finder.query = input.value.trim();
        return runSearch(page, progress, paint, { kind: "nickname" });
      }, "btn small ghost"));
    }
    // 微信搜一搜会短暂占用本机微信：只在中台开启时出现，并且必须由成员点击、确认后才开始。
    if (platform === "wechat" && access.wechat_desktop) {
      help.textContent = "普通查找只读本机资料或公开链接。需要时可以用“在微信搜一搜”，它会短暂使用本机微信。";
      extra.append(act("在微信搜一搜", async () => {
        if (!input.value.trim()) return input.focus();
        if (!window.confirm("将短暂使用这台电脑上的微信进行搜一搜，不会改动你在微信里的关注。现在开始吗？")) return;
        finder.query = input.value.trim();
        finder.desktopId = uuid();
        return runSearch(page, progress, paint, { kind: "wechat_client" });
      }, "btn small ghost"));
    }
    if (platform === "douyin" && !access.local_session_configured) help.textContent += "公开链接可以免登录试读，遇到验证即停止。";
  }
  async function runSearch(page, progress, paint, { kind = "auto", cursor = null, polls = 0 } = {}) {
    clearTimeout(timer);
    progress.classList.remove("warn");
    const body = { platform: finder.platform, query: finder.query, limit: 20 };
    if (cursor) body.cursor = cursor;
    if (kind === "nickname") body.match = "nickname";
    if (kind === "wechat_client") Object.assign(body, { mode: "external", match: "wechat_client", operation_id: finder.desktopId, poll_only: polls > 0 });
    if (!polls && !cursor) progress.replaceChildren(el("i", "f-spin"), "正在核对本系统来源与原站身份…");
    let data;
    try {
      ({ data } = await call("/v2/accounts/search", { method: "POST", body, signal: page.signal }));
    } catch (error) {
      if (!page.alive()) return;
      progress.textContent = "";
      return note(error, finder.platform);
    }
    if (!page.alive()) return;
    if (cursor && finder.data) {
      finder.data.items.push(...data.items);
      finder.data.next = data.next_cursor;
    } else finder.data = { items: data.items, next: data.next_cursor, state: data.external_status, kind };
    finder.data.more = () => runSearch(page, progress, paint, { kind, cursor: finder.data.next });
    paint();
    const state = data.external_status;
    if (M.PENDING.has(state)) {
      if (polls + 1 >= M.searchPollLimit(state)) progress.textContent = M.reasonText("lookup_timeout");
      else {
        progress.replaceChildren(el("i", "f-spin"), `${M.reasonText(state)}（第 ${polls + 1} 次）`);
        timer = setTimeout(() => { if (page.alive()) void runSearch(page, progress, paint, { kind, cursor, polls: polls + 1 }); }, M.SEARCH_POLL_MS);
      }
    } else if (["exact_handle_required", "official_link_required"].includes(state) && finder.data.items.length) {
      progress.textContent = "";  // 上方说明已提示如何查找本系统以外的账号
    } else {
      const reason = state && !["ok", "not_requested"].includes(state) ? M.reasonText(state, finder.platform) : "";
      progress.textContent = reason;
      progress.classList.toggle("warn", Boolean(reason));
    }
  }
  function paintResults(box, data) {
    if (!data) return box.replaceChildren();
    const external = data.items.filter((item) => item.candidate_id || item.wechat_choice_id);
    const local = data.items.filter((item) => !item.candidate_id && !item.wechat_choice_id);
    const repaint = () => paintResults(box, data);
    const groups = [];
    if (local.length) groups.push(el("p", "f-label", "本系统已有"), el("div", "f-cands", ...local.map((item) => resultRow(item, repaint))));
    if (external.length) groups.push(el("p", "f-label", "平台识别"), el("div", "f-cands", ...external.map((item) => resultRow(item, repaint))));
    if (data.next) groups.push(act("加载更多", () => data.more(), "btn small ghost f-more-btn"));
    if (!groups.length && !M.PENDING.has(data.state)) {
      // 原站读取失败时原因已显示在上方，不再建议“粘贴链接”。
      const failed = data.state && !["ok", "not_requested"].includes(data.state);
      groups.push(el("div", "state inline", el("strong", null, failed ? "暂时没有可选择的账号" : "没有找到匹配的账号"),
        failed ? null : el("span", null, finder.platform === "wechat" ? "试试粘贴一篇公众号文章链接。" : "试试粘贴主页或作品链接。")));
    }
    box.replaceChildren(...groups);
  }
  function resultRow(item, repaint) {
    const candidate = Boolean(item.candidate_id || item.wechat_choice_id);
    const existing = candidate ? M.existingSource(item) : item;
    const followed = item.subscribed ? item.source_id : existing?.subscribed ? existing.id : null;
    const facts = candidate
      ? [handleText(item), evidence(item), item.followers_count != null ? Number(item.followers_count).toLocaleString("zh-CN") + " 位粉丝" : "",
        item.latest_published_at ? "最近发布 " + M.stamp(item.latest_published_at) : "", item.issuer || ""]
      : [handleText(item), item.scope === "organization" ? "企业统一采集" : "本人来源"];
    const blocked = candidate && !followed && item.reason_code && !item.can_request && !item.can_wait_for_refresh ? M.reasonText(item.reason_code, item.platform) : "";
    let action;
    if (followed) action = button("f-link done", "已关注", () => go(() => detail(followed)));
    else if (!candidate) action = act("关注", async () => {
      await write("subscribe:" + item.source_id, `/v2/follows/${item.source_id}/subscribe`, { initial_fetch: "none" });
      invalidate();
      item.subscribed = true;
      say("已关注 " + displayName(item));
      repaint();
    }, "f-link solid");
    else action = act("选择", () => choose(item), "f-link solid");
    return el("div", "f-cand", face(item),
      el("span", "f-main", el("span", "f-name", el("b", null, displayName(item)), scopeTag(existing)),
        el("small", null, facts.filter(Boolean).join(" · ") || label(item.platform)),
        blocked ? el("small", "warn", blocked) : null),
      action);
  }
  async function choose(item) {
    let picked = item;
    if (M.needsProfileCheck(item)) {
      const progress = dialog.querySelector(".f-progress");
      for (let attempt = 0; ; attempt++) {
        if (attempt >= M.PROFILE_CHECKS) throw new FollowError(0, "lookup_timeout");
        if (progress) progress.replaceChildren(el("i", "f-spin"), `正在核对所选账号的主页与作者 ID…（第 ${attempt + 1} 次）`);
        const { data } = await call("/v2/accounts/resolve", { method: "POST", body: M.profileCheckBody(item, attempt), signal: controller?.signal });
        const checked = M.verifyProfile(item, data);
        if (!checked.pending) { picked = checked.profile; break; }
        await pause(M.SEARCH_POLL_MS, controller?.signal);
      }
      if (progress) progress.textContent = "";
    }
    const { data: c } = await call(`/v2/account-candidates/${picked.candidate_id}/validate`, { method: "POST" });
    const existing = M.existingSource(c);
    if (c.subscribed && c.source_id) return go(() => detail(c.source_id));
    if (existing?.scope === "organization") return existing.subscribed ? go(() => detail(existing.id)) : go(() => joinOrganization(c, existing));
    return go(() => confirm(c));
  }
  function candidateCard(c, sub, chips = []) {
    return el("div", "f-cand big", face(c),
      el("span", "f-main", el("span", "f-name", el("b", null, displayName(c))), el("small", "wrap", sub),
        chips.length ? el("span", "f-evid", ...chips) : null));
  }
  function joinOrganization(c, organization) {
    show({ title: "关注企业来源", size: "short",
      foot: [button("btn", "取消", () => back()), act("关注", async () => {
        await write("subscribe:" + organization.id, `/v2/follows/${organization.id}/subscribe`, { initial_fetch: "none" });
        invalidate();
        say("已关注 " + displayName(c));
        return swap(() => detail(organization.id));
      }, "btn primary")] },
      candidateCard(c, `${label(c.platform)} · 企业统一采集 · 你还没关注`, [el("span", "ok", "企业已在采集")]),
      fine("企业已经在采集这个账号。关注后它会出现在「我的关注」里，新内容照常出现在信息广场。"));
  }

  // ── 新增关注：确认 ───────────────────────────────
  function confirm(c) {
    const choices = M.fetchChoices(c);
    let choice = choices[0].value;
    const days = el("input");
    Object.assign(days, { type: "number", min: "1", max: "36500", step: "1", value: String(M.DEFAULT_STORAGE_DAYS), inputMode: "numeric" });
    days.setAttribute("aria-label", "正文留存天数");
    const freq = frequencySelect(0);
    const settings = el("div", "f-card",
      field("正文留存", "来源还没有留存规则时，按此天数保存正文和媒体", el("span", "f-num", days, "天")),
      c.platform !== "douyin" ? field("采集频率", "之后可以在关注详情里修改", freq) : null);
    const submit = act(choices[0].title, async () => {
      const storageDays = Number(days.value);
      if (choice !== "none" && !(Number.isInteger(storageDays) && storageDays >= 1 && storageDays <= 36500)) {
        days.focus();
        return note("留存天数请填写 1 到 36500 之间的整数。");
      }
      const { operation_id: _, ...payload } = M.confirmBody(c, choice, { storageDays, interval: Number(freq.value) }, "");
      const { status, data } = await write("follow:" + c.candidate_id, "/v2/follows", payload);
      invalidate();
      if (status === 202 && data.initial_job_id) return swap(() => progress(data.source_id, displayName(c)));
      say(status === 200 ? "已在你的关注列表" : "已保存关注");
      return swap(() => detail(data.source_id));
    }, "btn primary");
    const options = el("div", "f-options", ...choices.map((option, index) => {
      const radio = el("input");
      Object.assign(radio, { type: "radio", name: "f-fetch", value: option.value, checked: index === 0 });
      radio.addEventListener("change", () => {
        choice = option.value;
        submit.textContent = option.title;
        settings.hidden = choice === "none";
      });
      return el("label", "f-option", radio, el("b", null, option.title), el("small", null, option.note));
    }));
    settings.hidden = choice === "none";
    const chips = [el("span", c.identity_status === "verified" ? "ok" : null, c.identity_status === "verified" ? "已核对身份" : "身份待核对"), el("span", null, "个人关注")];
    show({ title: "确认关注", foot: submit },
      candidateCard(c, [label(c.platform), handleText(c), c.external_account_id ? "ID " + c.external_account_id : ""].filter(Boolean).join(" · "), chips),
      el("div", "f-sec", el("h3", null, "首次获取")), options, settings,
      fine(`只在本系统订阅，不会改动你在${PLACES[c.platform] || "平台"}里的关注；不会生成 AI 摘要或朗读。`));
  }
  function field(title, sub, control) {
    return el("div", "f-field", el("span", null, title, sub ? el("small", null, sub) : null), control);
  }
  function frequencySelect(value) {
    const select = el("select", "f-select");
    const options = M.FREQUENCIES.some(([seconds]) => seconds === value) ? M.FREQUENCIES : [...M.FREQUENCIES, [value, M.frequencyLabel(value)]];
    for (const [seconds, text] of options) select.add(new Option(text, String(seconds), false, seconds === value));
    select.setAttribute("aria-label", "采集频率");
    return select;
  }

  // ── 首次获取进度 ─────────────────────────────────
  async function progress(sid, name, tick = 0) {
    const at = epoch;
    const signal = controller?.signal;
    let s;
    try {
      ({ data: s } = await call(`/v2/follows/${sid}/status`, { signal }));
    } catch (error) {
      if (epoch !== at) return;
      // 关注已经保存：读不到进度也离开确认页，避免成员以为没有成功而再次提交。
      if (tick) return note(error);
      show({ title: "已关注 " + name, size: "short", foot: button("btn primary", "查看关注详情", () => swap(() => detail(sid))) },
        hint("关注已保存，采集任务已在后台创建。暂时读不到进度：" + M.errorText(error)));
      return;
    }
    if (epoch !== at) return;
    const phase = M.jobPhase(s);
    const active = ["queued", "running", "retrying", "refresh"].includes(phase);
    let article = null;
    if (phase === "stored" && s.content_id) article = await call(`/v2/contents/${s.content_id}`, { signal }).then((r) => r.data, () => null);
    if (epoch !== at) return;
    const delay = active ? M.statusDelay(tick) : null;
    const steps = el("ol", "f-steps", ...M.progressSteps(s).map((step) => el("li", step.state,
      el("span", "f-dot", step.state === "done" ? glyph("check") : step.state === "on" ? el("i", "f-spin") : step.state === "fail" ? icon("alert") : null),
      el("span", null, el("b", null, step.title), el("small", null, step.note)))));
    const openArticle = () => { location.hash = "#/a/" + s.content_id; };
    const foot = phase === "stored" && s.content_id
      ? [button("btn", "查看关注详情", () => swap(() => detail(sid))), button("btn primary", "打开文章", openArticle)]
      : active ? button("btn", "关闭，稍后在关注详情查看", close) : button("btn primary", "查看关注详情", () => swap(() => detail(sid)));
    show({ title: "已关注 " + name, size: "", keep: tick > 0, foot }, steps,
      article ? articleCard(article) : null,
      active ? fine(delay == null ? "超过 6 分钟还没完成。可以先关掉这里，稍后在关注详情里查看结果。" : "状态会自动刷新。可以随时关掉这里，任务会在后台继续。", "clock") : null);
    if (active && delay != null) {
      const live = epoch;
      timer = setTimeout(() => { if (live === epoch && dialog.open) void progress(sid, name, tick + 1); }, delay);
    }
  }
  function articleCard(d) {
    const text = String(d.body_text || "").replace(/\s+/g, " ").trim();
    return el("div", "f-article",
      el("div", "byline", platformBadge(d.platform), el("b", null, d.author_name || label(d.platform)), el("time", null, M.stamp(d.published_at || d.display_time || d.collected_at))),
      el("strong", null, d.title || "未命名内容"), text ? el("p", null, text.slice(0, 120)) : null);
  }

  // ── 关注详情与管理 ───────────────────────────────
  async function detail(sid, { tick = 0, quiet = false } = {}) {
    if (!quiet) show({ title: "关注详情" }, loading());
    const at = epoch;
    const signal = controller?.signal;
    let s;
    let articles;
    try {
      [s, articles] = await Promise.all([
        call(`/v2/follows/${sid}/status`, { signal }).then((r) => r.data),
        call(`/v2/follows/${sid}/contents?limit=5`, { signal }).then((r) => r.data.items, () => null),
      ]);
    } catch (error) {
      if (epoch !== at) return;
      if (quiet) return note(error);
      show({ title: "关注详情", size: "short" }, el("div", "state inline", el("span", null, M.errorText(error)), act("重新读取", () => detail(sid), "btn small ghost")));
      return;
    }
    if (epoch !== at) return;
    renderDetail(s, articles, { tick, keep: quiet });
  }
  function renderDetail(s, articles, { tick, keep }) {
    const sid = s.source_id;
    const actions = M.manageActions(s);
    const badge = M.followBadge(s);
    const n = M.noun(s.platform);
    const title = el("span", "f-title", face(s), el("h2", null, displayName(s)));
    const blocks = [el("div", "f-state", badge ? pill(badge) : null, scopeTag(s), el("span", null, label(s.platform) + " · " + (s.subscribed ? "已关注" : "未关注")))];
    const schedule = s.platform === "douyin" ? "仅手动" : M.frequencyLabel(s.schedule_enabled ? s.interval_seconds : 0);
    blocks.push(el("dl", "f-facts", ...[["采集频率", schedule], ["下次采集", M.stamp(s.next_run_at) || "—"],
      ["上次成功", M.stamp(s.last_success_at) || "还没有"], ["最近新内容", M.stamp(s.last_new_content_at) || "还没有"]]
      .map(([k, v]) => el("div", null, el("dt", null, k), el("dd", null, v)))));
    if (M.needsAttention(s)) {
      const stage = M.STAGES[s.failure_stage];
      const extra = s.platform === "douyin" ? "本次已停止，不会自动重试。请确认链接和访问条件后再手动获取。"
        : ["xiaohongshu", "x"].includes(s.platform) && s.reason_code === "login_required" ? "完成官网验证后，关闭专用窗口再手动重试，无需退出账号。" : "";
      blocks.push(el("div", "f-callout", icon("alert"), el("span", null, el("b", null, (stage ? stage + "未完成。" : "最近一次采集未完成。")),
        M.reasonText(s.reason_code, s.platform) || "", extra ? el("br") : null, extra)));
    } else if (s.scope === "organization" && s.subscribed && M.lastFailed(s)) {
      blocks.push(el("div", "f-callout info", glyph("info"), el("span", null, "企业最近一次采集未完成：" + (M.reasonText(s.reason_code, s.platform) || "原因未说明。") + "由管理员在运营台处理。")));
    } else if (s.subscribed && (M.isActive(s) || s.refresh_deadline)) {
      const text = s.scope === "organization" ? (s.job_status === "queued" ? "企业采集任务排队中。" : "企业采集任务进行中。") : M.followLine(s).text;
      blocks.push(el("div", "f-callout info", el("i", "f-spin"), el("span", null, text)));
    } else if (s.job_status === "succeeded" && s.result === "unchanged" && !s.content_id) {
      blocks.push(el("div", "f-callout info", glyph("info"), el("span", null, "最近一次获取没有发现新内容。")));
    }
    if (s.next_retry_at) blocks.push(hint("最早重试 " + M.stamp(s.next_retry_at)));
    if (s.scope === "organization") {
      blocks.push(el("div", "f-callout info", glyph("lock"), el("span", null,
        "这个来源由企业统一维护，采集频率和暂停由管理员在运营台设置。你可以随时取消关注；其他同事仍关注时，企业采集照常进行。")));
    }
    if (s.platform_enabled === false) blocks.push(el("div", "f-callout info", glyph("info"), el("span", null, "该平台采集暂未开启，可以先保存关注。")));

    // 最近内容
    blocks.push(el("div", "f-sec", el("h3", null, s.platform === "douyin" ? "最近作品" : "最近文章"),
      articles?.length ? button("f-link", "全部", () => go(() => articleList(s))) : null));
    if (articles == null) blocks.push(hint("暂时无法读取最近内容。"));
    else if (!articles.length) blocks.push(hint("还没有入库的内容。"));
    else blocks.push(el("div", "f-articles", ...articles.map(articleRow)));

    // 本人来源的手动获取、频率与暂停
    const days = el("input");
    Object.assign(days, { type: "number", min: "1", max: "36500", step: "1", value: String(M.DEFAULT_STORAGE_DAYS), inputMode: "numeric" });
    days.setAttribute("aria-label", "正文留存天数");
    const storageDays = () => {
      const value = Number(days.value);
      if (!(Number.isInteger(value) && value >= 1 && value <= 36500)) {
        days.focus();
        throw new FollowError(422, "invalid_storage_days");
      }
      return value;
    };
    const refreshAfter = (message) => async () => {
      invalidate();
      say(message);
      return detail(sid, { quiet: true });
    };
    const manage = [];
    if (actions.storage) manage.push(el("div", "f-card", field("正文留存", "来源还没有留存规则，获取前请确认保存天数", el("span", "f-num", days, "天"))));
    if (actions.works) {
      const link = el("input", "f-input");
      Object.assign(link, { type: "url", placeholder: "粘贴抖音作品或分享链接", maxLength: 2048, inputMode: "url" });
      link.setAttribute("aria-label", "抖音作品链接");
      if (s.purpose === "latest_one" && ["list_unavailable", "no_new_visible_cards", "latest_unconfirmed"].includes(s.reason_code)) {
        manage.push(hint("没能确认主页最新作品。可以粘贴这位作者的公开作品链接，只获取这条作品。"));
      }
      manage.push(el("div", "f-sec", el("h3", null, "获取指定作品")), el("div", "f-work", link, act("获取", async () => {
        const input = link.value.trim();
        if (!/^https:\/\//i.test(input)) { link.focus(); return note("请粘贴以 https:// 开头的抖音作品链接。"); }
        const { operation_id: _, ...payload } = M.worksBody(s, "", input, s.storage_pending ? storageDays() : undefined);
        await write("works:" + sid, `/v2/follows/${sid}/works`, payload);
        await refreshAfter("已提交指定作品，核对作者后入库")();
      }, "btn primary")));
    }
    if (actions.fetch) {
      manage.push(act(s.platform === "douyin" ? "从主页获取最新一条" : `立即获取最新一${n}`, async () => {
        const { operation_id: _, ...payload } = M.fetchBody(s, "", s.storage_pending ? storageDays() : undefined);
        await write("fetch:" + sid, `/v1/sources/${sid}/collection-jobs`, payload);
        await refreshAfter("已提交，正在获取")();
      }, s.platform === "douyin" ? "btn ghost wide" : "btn primary wide"));
    }
    if (actions.retry) {
      manage.push(hint("请先解决上面的问题，再重试原任务。重试只读取后台资料。"), act("重试原任务", async () => {
        await call(`/v1/sources/${sid}/collection-jobs/${s.job_id}/retry`, { method: "POST" });
        await refreshAfter("已提交重试")();
      }, "btn wide"));
    }
    if (actions.schedule) {
      const select = frequencySelect(s.schedule_enabled ? s.interval_seconds : 0);
      select.addEventListener("change", async () => {
        select.disabled = true;
        try {
          await call(`/v1/sources/${sid}/collection-schedule`, { method: "PUT", body: M.scheduleBody(s, Number(select.value)) });
          await refreshAfter("已保存采集频率")();
        } catch (error) {
          note(error, s.platform);
          select.value = String(s.schedule_enabled ? s.interval_seconds : 0);
        } finally { select.disabled = false; }
      });
      manage.push(el("div", "f-card", field("采集频率", null, select)));
    }
    if (s.platform === "douyin" && s.scope === "personal") manage.push(fine("抖音只支持手动获取：不开启定时采集，失败后也不会自动重试。"));
    const foot = [];
    if (actions.pause || actions.resume) {
      foot.push(act(actions.resume ? "恢复采集" : "暂停采集", async () => {
        await call(`/v1/sources/${sid}/actions/${actions.resume ? "resume" : "pause"}`, { method: "POST" });
        await refreshAfter(actions.resume ? "已恢复采集" : "已暂停采集")();
      }));
    }
    foot.push(button("btn", "采集记录", () => go(() => jobList(s))));
    if (actions.unsubscribe) foot.push(button("btn danger", "取消关注", () => go(() => unfollow(s))));
    if (actions.subscribe) {
      foot.push(act("恢复关注", async () => {
        await write("subscribe:" + sid, `/v2/follows/${sid}/subscribe`, { initial_fetch: "none" });
        await refreshAfter("已恢复关注")();
      }, "btn primary"));
    }
    show({ title, keep }, ...blocks, ...manage, el("div", "f-acts", ...foot));
    // 只为本人来源跟进任务进度；企业来源的定时任务由运营台管理，不在成员端轮询。
    if ((M.isActive(s) || s.refresh_deadline) && s.subscribed && s.scope === "personal") {
      const delay = M.statusDelay(tick);
      const live = epoch;
      if (delay != null) timer = setTimeout(() => { if (live === epoch && dialog.open) void detail(sid, { tick: tick + 1, quiet: true }); }, delay);
    }
  }
  function articleRow(item) {
    return button("item", [el("div", "byline", platformBadge(item.platform), el("b", null, item.author_name || label(item.platform)),
      el("time", null, M.stamp(item.display_time || item.published_at || item.collected_at))), el("h3", null, item.title || "未命名内容")],
    () => { location.hash = "#/a/" + item.id; });
  }
  async function articleList(s) {
    const box = el("div", "f-articles", loading());
    const page = show({ title: s.platform === "douyin" ? "全部作品" : "全部文章" }, box);
    let cursor = null;
    const load = async () => {
      const { data } = await call(`/v2/follows/${s.source_id}/contents?limit=20` + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""), { signal: page.signal });
      if (!page.alive()) return;
      box.querySelector(".state, .f-more-btn")?.remove();
      box.append(...data.items.map(articleRow));
      cursor = data.next_cursor;
      if (cursor) box.append(act("加载更多", load, "btn small ghost f-more-btn"));
      if (!box.children.length) box.append(hint("还没有入库的内容。"));
    };
    try { await load(); } catch (error) { if (page.alive()) box.replaceChildren(hint(M.errorText(error))); }
  }
  async function jobList(s) {
    const box = el("div", "f-jobs", loading());
    const page = show({ title: "采集记录" }, box);
    try {
      const { data } = await call(`/v1/sources/${s.source_id}/collection-jobs?limit=20`, { signal: page.signal });
      if (!page.alive()) return;
      const jobs = Array.isArray(data) ? data : data.items || [];
      if (!jobs.length) return box.replaceChildren(hint("还没有采集记录。"));
      box.replaceChildren(...jobs.map((job) => {
        const result = job.result_state === "stored" ? "已入库" : job.result_state === "unchanged" ? "没有新内容" : "";
        const ms = job.execution_ms ?? (job.finished_at ? job.elapsed_ms : null);
        const took = Number.isFinite(Number(ms)) && ms != null ? (ms < 60000 ? `用时 ${Math.max(1, Math.round(ms / 1000))} 秒` : `用时 ${Math.round(ms / 60000)} 分钟`) : "";
        const tone = job.stop_requested ? "mute" : job.status === "failed" ? "warn" : job.status === "succeeded" ? "ok" : ["running", "retrying"].includes(job.status) ? "run" : "mute";
        return el("div", "f-job", el("span", "f-main", el("b", null, (TRIGGERS[job.trigger] || "") + "采集 · " + M.stamp(job.created_at)),
          el("small", null, [result, took, job.attempts > 1 ? `第 ${job.attempts} 次尝试` : ""].filter(Boolean).join(" · ") || (job.status === "queued" ? "排队中" : ["running", "retrying"].includes(job.status) ? "进行中" : "—"))),
        el("span", "f-pill " + tone, job.stop_requested ? "已停止" : M.JOBS[job.status] || job.status));
      }));
    } catch (error) { if (page.alive()) box.replaceChildren(hint(M.errorText(error))); }
  }
  function unfollow(s) {
    show({ title: `取消关注 ${displayName(s)}？`, size: "short",
      foot: [button("btn", "再想想", () => back()), act("取消关注", async () => {
        await write("unsubscribe:" + s.source_id, `/v2/follows/${s.source_id}/unsubscribe`, {});
        invalidate();
        say("已取消关注");
        return back();
      }, "btn danger")] },
      hint(`只取消你在本系统的订阅，你在${PLACES[s.platform] || "平台"}里的关注不受影响。`),
      hint("已收录的内容仍可阅读；之后可以在「我的关注 · 已取消」里恢复。"));
  }

  // ── 企业广场：从引用的文章识别作者 ─────────────────
  async function author(contentId) {
    const page = show({ title: "关注作者", size: "short" }, loading("正在查找作者…"));
    const status = page.status;
    try {
      const { data: content } = await call(`/v2/contents/${contentId}`, { signal: page.signal });
      if (!page.alive()) return;
      const name = String(content.author_name || "").trim();
      const handle = content.platform === "x" ? /^https:\/\/(?:x|twitter)\.com\/([A-Za-z0-9_]{1,15})\/status\//i.exec(content.source_url || "")?.[1] || "" : "";
      const same = (item) => item.display_name === name || (handle && String(item.handle || "").replace(/^@/, "").toLowerCase() === handle.toLowerCase());
      for (const query of [...new Set([handle, name].filter(Boolean))]) {
        const { data } = await call("/v2/accounts/search", { method: "POST", body: { platform: content.platform, query: Array.from(query).slice(0, 64).join(""), mode: "local", limit: 10 }, signal: page.signal });
        if (!page.alive()) return;
        const local = data.items.filter(same);
        if (local.length) return authorList(local, "本系统已在采集这位作者。关注只在本系统生效。");
      }
      if (!content.source_url) return authorFallback(content, "这篇内容没有原文链接，无法识别作者。");
      const waiting = dialog.querySelector(".f-body .state span:last-child");
      if (waiting) waiting.textContent = "正在按原文链接识别作者…";
      let result = null;
      for (let attempt = 0; attempt < M.PROFILE_CHECKS; attempt++) {
        ({ data: result } = await call("/v2/accounts/resolve", { method: "POST", body: { platform: content.platform, input: content.source_url }, signal: page.signal }));
        if (!page.alive()) return;
        if (!M.PENDING.has(result.external_status)) break;
        const box = dialog.querySelector(".f-body .state span:last-child");
        if (box) box.textContent = `${M.reasonText(result.external_status)}（第 ${attempt + 1} 次）`;
        await pause(M.SEARCH_POLL_MS, page.signal);
        if (!page.alive()) return;
      }
      const items = result?.external_status === "ok" ? result.items || [] : [];
      if (!items.length) {
        const code = M.PENDING.has(result?.external_status) ? "lookup_timeout" : result?.external_status;
        return authorFallback(content, M.reasonText(code, content.platform) || "没有识别到作者。");
      }
      return authorList(items, "根据原文链接识别作者。关注只在本系统生效。");
    } catch (error) {
      if (!page.alive()) return;
      status.textContent = "";
      show({ title: "关注作者", size: "short" }, el("div", "state inline", el("span", null, M.errorText(error)), act("重试", () => author(contentId), "btn small ghost")));
    }
  }
  function authorList(items, message) {
    const list = el("div", "f-cands");
    const paint = () => list.replaceChildren(...items.map((item) => resultRow(item, paint)));
    paint();
    show({ title: "关注作者", size: "short" }, hint(message), list,
      fine("关注后会出现在「我的关注」里，新内容照常出现在信息广场。"));
  }
  function authorFallback(content, message) {
    show({ title: "关注作者", size: "short",
      foot: button("btn primary", "去新增关注", () => go(() => find({ platform: ORDER.includes(content.platform) ? content.platform : finder.platform, query: content.author_name || "" }))) },
      hint(message), hint("可以到新增关注里按名称或主页链接查找。"));
  }

  return {
    entry,
    open: () => go(() => list(), { root: true }),
    add: () => go(() => find(), { root: true }),
    fromContent: (contentId) => go(() => author(contentId), { root: true }),
  };
}
