// 我的：首页（继续阅读与知识库优先）、收藏、划线、笔记、我的互动、阅读历史、消息、设置。
import { avatar, banner, button, confirmSheet, dayKey, dayLabel, el, failText, go, icon, mast, platformBadge, platforms, read, sampleTag, sheet, skeleton, stateBlock, toast, topbar, when, write, clock } from "./core.js";
import { articleSource, articles, bookmarks, canSee, colors, comments, folders, groupById, groups, highlights, history, joined, labels, live, myInbox, notes, people, postById, posts, quoteOf, reports, saves, session, unread } from "./data.js";
import { opItem, person } from "./opinion.js";
import { folderSheet, highlightSheet, manageFolders, noteEditor } from "./knowledge.js";

const isAdmin = () => session.me.role === "admin";
const tabs = (items, current, onPick) => el("nav", "subtabs", ...items.map(([value, label, n]) => button("channel", [label, n != null ? el("span", "n", String(n)) : null], () => onPick(value), { "aria-pressed": String(value === current) })));
const failed = (retry, what = "内容") => stateBlock({ tone: "error", title: `${what}没有加载出来`, text: "服务暂时不可用，请稍后重试。", action: "重试", onAction: retry });

// 文章行：与信息广场条目同一结构（署名 → 标题 → 说明）。
function articleRow(article, { meta = [], onOpen, more } = {}) {
  const source = articleSource(article);
  const row = el("div", "feed-row");
  const item = button("item", null, onOpen || (() => go(`/a/${article.id}`)));
  item.append(el("div", "byline", platformBadge(article.platform), el("b", null, source.name), el("span", "dot", "·"), el("span", null, platforms.get(article.platform))));
  item.append(el("h3", null, article.title || article.preview));
  if (meta.length) item.append(el("div", "item-meta", ...meta));
  row.append(item);
  if (more) { item.classList.add("with-more"); row.append(button("icon-btn row-more", icon("more"), more, { "aria-label": "更多操作" })); }
  return row;
}

// ── 我的首页 ──
export function meHome(page) {
  const body = el("div");
  page.append(mast(sampleTag()), body);
  async function load() {
    body.replaceChildren(skeleton(4));
    try {
      const data = await read(() => ({ last: history.find((h) => h.progress < 100), recent: [...highlights].sort((a, b) => b.at - a.at).slice(0, 2) }), { main: true });
      render(data);
    } catch (error) { body.replaceChildren(failed(load)); }
  }
  function render(data) {
    const me = session.me;
    body.replaceChildren(button("me-head", [avatar(me, "lg"), el("span", null, el("b", null, me.name, el("span", "role", isAdmin() ? "企业管理员" : "普通成员")), el("small", null, `${me.login} · 企业 ${session.org}`)), icon("chevronRight", "chev")], () => go("/me/profile"), { "aria-label": "个人资料" }));
    body.append(el("h2", "sec-h rule", "继续阅读", button("link", ["阅读历史", icon("chevronRight")], () => go("/me/history"))));
    if (data.last && !data.empty) {
      const a = articles[data.last.article];
      const meter = el("div", "meter", el("i"));
      meter.firstChild.style.width = data.last.progress + "%";
      body.append(button("resume", [el("div", "byline", platformBadge(a.platform), el("b", null, articleSource(a).name), el("time", null, when(data.last.at))), el("h3", null, a.title), meter,
        el("div", "resume-foot", el("span", null, `读到 ${data.last.progress}% · 约剩 ${Math.max(1, Math.round(a.minutes * (100 - data.last.progress) / 100))} 分钟`), el("span", "btn primary small", "继续阅读"))], () => go(`/a/${a.id}?resume=1`)));
    } else body.append(el("p", "hint", "读过的文章会出现在这里，换设备也能接着读。"), el("div", "filters", button("chip", "去信息广场", () => go("/"))));
    body.lastChild.style.paddingInline = "var(--left) var(--right)";
    body.append(el("h2", "sec-h rule", "我的知识库", el("small", null, "仅自己可见")));
    body.append(el("div", "kb",
      button(null, [icon("highlighter"), "划线"], () => go("/me/highlights")),
      button(null, [icon("note"), "笔记"], () => go("/me/notes")),
      button(null, [icon("bookmark"), "收藏"], () => go("/me/saves")),
      button(null, [icon("clock"), "历史"], () => go("/me/history"))));
    for (const h of data.recent || []) body.append(button("recent", [el("q", null, el("span", `hl-inline c-${h.color}`, quoteOf(h))), el("small", null, `${articles[h.article].title} · ${when(h.at)}`)], () => highlightSheet(h, { onChange: load })));
    // 「我的关注」由并行任务开发（web/mobile/follows.mjs），这里只标出入口位置，不做页面。
    body.append(el("h2", "sec-h rule", "信息来源"), el("div", "rows", button("row", [icon("follow"), el("span", "row-main", "我的关注", el("small", null, "关注的公众号和账号，新内容进入信息广场")), el("span", "row-meta", "并行任务"), icon("chevronRight", "chev")], () => toast("「我的关注」由并行任务开发，入口放在这里；本预览不包含该页面"))));
    const n = unread();
    const joinedCount = groups.filter((g) => joined(g) && !g.archived_at).length;
    const rows = el("div", "rows",
      button("row", [icon("bell"), el("span", "row-main", "消息", el("small", null, "评论、回复、引用和点赞")), n ? el("span", "pill-n", String(n)) : el("span", "row-meta", "没有未读"), icon("chevronRight", "chev")], () => go("/me/inbox")),
      button("row", [icon("comment"), el("span", "row-main", "我的互动", el("small", null, "发布的观点、评论与回复、赞过的")), icon("chevronRight", "chev")], () => go("/me/activity")),
      button("row", [icon("people"), el("span", "row-main", "我的群组", el("small", null, joinedCount ? `已加入 ${joinedCount} 个` : "还没有加入群组")), icon("chevronRight", "chev")], () => go("/plaza/groups")));
    body.append(el("h2", "sec-h rule", "企业广场"), rows);
    if (isAdmin()) {
      // 正式版：读 GET /v1/community/reports?closed=false 第一页计数，有 next_cursor 时显示「50+」（接口不返回总数）。
      const pending = reports.filter((r) => r.status === "pending").length;
      body.append(el("h2", "sec-h rule", "企业管理", el("small", null, "仅管理员可见，操作以服务端校验为准")), el("div", "rows",
        button("row", [icon("people"), el("span", "row-main", "成员管理", el("small", null, "邀请、重置密码、停用、角色")), icon("chevronRight", "chev")], () => go("/me/admin/members")),
        button("row", [icon("sliders"), el("span", "row-main", "群组管理", el("small", null, "创建、改名、成员、归档")), icon("chevronRight", "chev")], () => go("/plaza/groups")),
        button("row", [icon("flag"), el("span", "row-main", "举报处理"), pending ? el("span", "pill-n", String(pending)) : el("span", "row-meta", "没有待处理"), icon("chevronRight", "chev")], () => go("/me/admin/reports")),
        button("row", [icon("link"), el("span", "row-main", "来源引用许可", el("small", null, "按来源开通或关闭引用")), icon("chevronRight", "chev")], () => go("/me/admin/quotes")),
        button("row", [icon("list"), el("span", "row-main", "操作记录"), icon("chevronRight", "chev")], () => go("/me/admin/audit"))));
    }
    body.append(el("h2", "sec-h rule", "设置"), el("div", "rows",
      button("row", [icon("sliders"), el("span", "row-main", "阅读与收听", el("small", null, "主题、字号、倍速")), icon("chevronRight", "chev")], () => go("/me/settings")),
      button("row", [icon("shield"), el("span", "row-main", "账号与安全", el("small", null, "登录设备、修改密码、退出登录")), icon("chevronRight", "chev")], () => go("/me/security"))));
    body.append(el("p", "foot-note", "领宽科技 · 信息广场　手机与电脑使用同一账号和数据"));
  }
  load();
  return { onShow: () => load(), reselect: () => window.scrollTo({ top: 0, behavior: "smooth" }) };
}

// ── 收藏：文章（收藏夹） / 观点 / 评论 ──
export function savesPage(page, { query }) {
  let tab = query.get("tab") || "articles", folder = "all";
  const head = el("div");
  const body = el("div");
  const manage = button("tb-text", "收藏夹", () => manageFolders({ onChange: load }));
  page.append(topbar("收藏", { fallback: "/me", actions: [manage] }), head, body);
  const q = el("input");
  q.type = "search"; q.placeholder = "在收藏里查找标题或来源";
  q.addEventListener("input", () => load());
  async function load() {
    manage.hidden = tab !== "articles";
    head.replaceChildren(tabs([["articles", "文章"], ["posts", "观点"], ["comments", "评论"]], tab, (v) => { tab = v; load(); }));
    if (tab === "articles") {
      const chips = el("div", "filters", ...[["all", "全部"], [null, "未分类"], ...[...folders].sort((a, b) => a.sort - b.sort).map((f) => [f.id, f.name])].map(([id, label]) => button("chip", label, () => { folder = id; load(); }, { "aria-pressed": String(folder === id) })));
      head.append(el("div", "search-wrap", el("label", "search", icon("search"), q)), chips);
    }
    body.replaceChildren(skeleton(3));
    try {
      if (tab === "articles") {
        const list = await read(() => bookmarks.filter((b) => (folder === "all" || b.folder === folder) && (!q.value || articles[b.article].title.includes(q.value) || articleSource(articles[b.article]).name.includes(q.value))), { main: true });
        body.replaceChildren();
        if (!list.length) { body.append(stateBlock({ title: q.value ? `没有找到「${q.value}」` : folder === "all" ? "还没有收藏文章" : "这个收藏夹是空的", text: "在文章页点右上角的收藏按钮，可以选择放进哪个收藏夹。" })); return; }
        for (const b of list) {
          const a = articles[b.article];
          const f = folders.find((x) => x.id === b.folder);
          body.append(articleRow(a, { meta: [el("span", null, `${when(b.at)} 收藏`), el("span", null, f ? f.name : "未分类")], more: () => folderSheet(a.id, { onChange: load }) }));
        }
        body.append(el("p", "end-note", "查找只在已加载的收藏里进行"));
      } else if (tab === "posts") {
        // 与 GET /v1/community/me/saves 一致：服务端只返回仍然可见的目标，撤回、下架、离开群组的条目不会出现。
        const list = await read(() => saves.filter((s) => s.target === "post").map((s) => postById(s.id)).filter((post) => post && live(post) && canSee(post)), { main: true });
        body.replaceChildren();
        if (!list.length) { body.append(stateBlock({ title: "还没有收藏观点", text: "在观点下点「收藏」，之后在这里找到。" })); return; }
        for (const post of list) body.append(opItem(post));
        body.append(el("p", "end-note", "观点被撤回、下架，或你离开了对应的群组后，会自动从收藏里消失。"));
      } else {
        const list = await read(() => saves.filter((s) => s.target === "comment"), { main: true });
        body.replaceChildren();
        if (!list.length) { body.append(stateBlock({ title: "还没有收藏评论" })); return; }
        for (const s of list) {
          const c = comments.find((x) => x.id === s.id);
          const post = postById(c.post);
          body.append(button("note-item", [el("p", null, c.body), el("small", null, `${person(c.author).name} · ${when(c.at)} · 在 ${person(post.author).name} 的观点下${post.group ? ` · ${groupById(post.group).name}` : ""}`)], () => go(`/plaza/post/${post.id}?c=${c.id}`)));
        }
      }
    } catch (error) { body.replaceChildren(failed(load)); }
  }
  load();
}

// ── 我的划线 ──
export function highlightsPage(page) {
  let color = "all";
  const q = el("input");
  q.type = "search"; q.placeholder = "查找划线文字或文章标题";
  q.addEventListener("input", () => load());
  const chips = el("div", "filters");
  const body = el("div");
  page.append(topbar("我的划线", { fallback: "/me" }), el("div", "search-wrap", el("label", "search", icon("search"), q)), chips, body);
  async function load() {
    chips.replaceChildren(button("chip", "全部颜色", () => { color = "all"; load(); }, { "aria-pressed": String(color === "all") }),
      ...Object.entries(colors).map(([key, name]) => button(`chip c-${key}`, [el("span", "sw"), name], () => { color = key; load(); }, { "aria-pressed": String(color === key) })));
    body.replaceChildren(skeleton(4));
    try {
      const list = await read(() => highlights.filter((h) => (color === "all" || h.color === color) && (!q.value || quoteOf(h).includes(q.value) || articles[h.article].title.includes(q.value))), { main: true });
      body.replaceChildren();
      const missing = list.filter((h) => h.status === "missing").length;
      if (missing) body.append(banner("warn", `${missing} 条划线的原文已更新，需要重新关联位置。`));
      if (!list.length) { body.append(stateBlock({ title: q.value || color !== "all" ? "没有符合条件的划线" : "还没有划线", text: "在文章里选中文字，点一个颜色就能划线。划线只有你自己能看到。" })); return; }
      const byArticle = new Map();
      for (const h of [...list].sort((a, b) => b.at - a.at)) { if (!byArticle.has(h.article)) byArticle.set(h.article, []); byArticle.get(h.article).push(h); }
      for (const [id, items] of byArticle) {
        const a = articles[id];
        body.append(el("div", "art-h", el("h3", null, a.title), el("small", null, platformBadge(a.platform), `${articleSource(a).name} · ${items.length} 条`)));
        for (const h of items) {
          const note = notes.find((n) => n.highlight === h.id);
          body.append(button("hl-item", [el("q", null, el("span", `hl-inline c-${h.color}`, quoteOf(h))),
            note ? el("div", "hl-note", icon("note"), el("span", null, note.body)) : null,
            el("div", "hl-meta", el("span", null, when(h.at)), h.status === "missing" ? el("span", "flag-warn", icon("alert"), "原文已更新，需重新关联") : null, h.ranges.length > 1 ? el("span", null, "跨段落") : null)], () => highlightSheet(h, { onChange: load })));
        }
      }
    } catch (error) { body.replaceChildren(failed(load, "划线")); }
  }
  load();
}

// ── 我的笔记 ──
export function notesPage(page) {
  let order = "article";
  const q = el("input");
  q.type = "search"; q.placeholder = "查找笔记内容";
  q.addEventListener("input", () => load());
  const seg = el("div", "seg");
  const body = el("div");
  page.append(topbar("我的笔记", { fallback: "/me" }), banner("private", "笔记只有你自己能看到，管理员也无法查看，也不会随观点公开。"), el("div", "search-wrap", el("label", "search", icon("search"), q)), el("div", "filters", seg), body);
  seg.style.width = "180px";
  async function load() {
    seg.replaceChildren(...[["article", "按文章"], ["time", "按时间"]].map(([v, label]) => button(null, label, () => { order = v; load(); }, { "aria-pressed": String(order === v) })));
    body.replaceChildren(skeleton(3));
    try {
      const list = await read(() => notes.filter((n) => !q.value || n.body.includes(q.value)).sort((a, b) => b.at - a.at), { main: true });
      body.replaceChildren();
      if (!list.length) { body.append(stateBlock({ title: q.value ? `没有找到「${q.value}」` : "还没有笔记", text: "在文章里选中文字后点「笔记」，笔记会和那段原文关联在一起。" })); return; }
      const groupsOf = order === "article" ? [...new Set(list.map((n) => n.article))].map((id) => [articles[id].title, list.filter((n) => n.article === id)]) : [[null, list]];
      for (const [title, items] of groupsOf) {
        if (title) body.append(el("div", "art-h", el("h3", null, title), el("small", null, `${items.length} 条笔记`)));
        for (const n of items) {
          const h = highlights.find((x) => x.id === n.highlight);
          body.append(button("note-item", [el("p", null, n.body), h ? el("q", null, el("span", `hl-inline c-${h.color}`, quoteOf(h))) : el("q", null, "（关联的划线已删除，笔记保留）"), el("small", null, `${when(n.at)}${order === "time" ? " · " + articles[n.article].title : ""}`)],
            () => (h ? noteEditor(h, { onSave: load }) : toast("这条笔记的划线已删除，可以在原文重新划线后关联"))));
        }
      }
    } catch (error) { body.replaceChildren(failed(load, "笔记")); }
  }
  load();
}

// ── 我的互动 ──
export function activityPage(page, { query }) {
  let tab = query.get("tab") || "posts", kind = "all";
  const head = el("div");
  const body = el("div");
  page.append(topbar("我的互动", { fallback: "/me" }), head, body);
  async function load() {
    head.replaceChildren(tabs([["posts", "发布"], ["comments", "评论与回复"], ["likes", "赞过"]], tab, (v) => { tab = v; load(); }));
    if (tab === "posts") head.append(el("div", "filters", ...[["all", "全部"], ["original", "原创"], ["quote_article", "转发文章"], ["quote_highlight", "分享划线"], ["quote_post", "引用观点"]].map(([v, label]) => button("chip", label, () => { kind = v; load(); }, { "aria-pressed": String(kind === v) }))));
    body.replaceChildren(skeleton(3));
    try {
      const me = session.me.id;
      if (tab === "posts") {
        const list = await read(() => posts.filter((p) => p.author === me && live(p) && (kind === "all" || p.kind === kind)).sort((a, b) => b.at - a.at), { main: true });
        body.replaceChildren(...(list.length ? list.map((p) => opItem(p)) : [stateBlock({ title: "还没有发布过观点", text: "读文章时划线，再从划线分享到企业广场；也可以在企业广场点「写观点」。", action: "去企业广场", onAction: () => go("/plaza") })]));
      } else if (tab === "comments") {
        const list = await read(() => comments.filter((c) => c.author === me).sort((a, b) => b.at - a.at), { main: true });
        body.replaceChildren();
        if (!list.length) { body.append(stateBlock({ title: "还没有评论或回复" })); return; }
        for (const c of list) {
          const post = postById(c.post);
          const visible = canSee(post) && !post.status;
          const parent = c.parent && comments.find((x) => x.id === c.parent);
          body.append(button("note-item", [el("p", null, c.status === "deleted" ? "（已删除）" : c.body), el("small", null, `${parent ? `回复 ${person(parent.author).name}` : `评论 ${person(post.author).name} 的观点`} · ${when(c.at)}${visible ? "" : " · 原观点已不可见"}`)], () => (visible ? go(`/plaza/post/${post.id}?c=${c.id}`) : toast("原观点已撤回、下架，或你已不在对应群组"))));
        }
      } else {
        const list = await read(() => posts.filter((p) => p.liked && live(p) && canSee(p)), { main: true });
        body.replaceChildren(...(list.length ? list.map((p) => opItem(p)) : [stateBlock({ title: "还没有赞过观点", text: "在企业广场里点「赞」的观点会出现在这里。" })]));
      }
    } catch (error) { body.replaceChildren(failed(load)); }
  }
  load();
}

// ── 阅读历史与进度 ──
export function historyPage(page) {
  const clear = button("tb-text", "清空", async () => {
    if (!(await confirmSheet({ title: "清空全部阅读历史？", text: "历史记录会从你所有设备上移除；收藏、划线和笔记不受影响。此操作不能撤销。", ok: "清空", danger: true }))) return;
    try { await write(() => history.splice(0)); toast("已清空阅读历史"); load(); } catch (error) { toast(failText(error, "清空")); }
  });
  const body = el("div", "hist");
  page.append(topbar("阅读历史", { fallback: "/me", actions: [clear] }), body);
  async function load() {
    body.replaceChildren(skeleton(4));
    try {
      const list = await read(() => [...history].sort((a, b) => b.at - a.at), { main: true });
      body.replaceChildren(el("p", "hint", "手机和电脑共用同一份记录。"));
      body.firstChild.style.padding = "10px var(--right) 0 var(--left)";
      clear.disabled = !list.length;
      if (!list.length) { body.append(stateBlock({ title: "没有阅读记录", text: "打开文章后会自动记录读到哪里。", action: "去信息广场", onAction: () => go("/") })); return; }
      let day = null;
      for (const h of list) {
        const a = articles[h.article];
        if (dayKey(h.at) !== day) { day = dayKey(h.at); const label = dayLabel(h.at); body.append(el("h2", "day", label.name, el("small", null, label.sub))); body.lastChild.style.top = "calc(var(--bar) + var(--top))"; }
        const meter = el("div", "meter", el("i"));
        meter.firstChild.style.width = h.progress + "%";
        const row = articleRow(a, { onOpen: () => go(`/a/${a.id}?resume=1`), more: () => menu(h) });
        row.querySelector(".item").append(meter, el("div", "hist-foot", el("span", null, h.progress >= 100 ? "已读完" : `读到 ${h.progress}%`), el("span", null, clock(h.at)), a.version > h.opened ? el("span", "upd", `已更新到第 ${a.version} 版`) : null));
        body.append(row);
      }
    } catch (error) { body.replaceChildren(failed(load, "阅读历史")); }
  }
  function menu(h) {
    const a = articles[h.article];
    const list = el("div");
    const opt = (name, label, sub, run, cls = "") => list.append(button(`opt ${cls}`, [icon(name), el("span", null, label, sub ? el("small", null, sub) : null)], () => { handle.close(); run(); }));
    opt("text", h.progress >= 100 ? "重新阅读" : "继续阅读", h.progress >= 100 ? null : `从 ${h.progress}% 处接着读`, () => go(`/a/${a.id}?resume=1`));
    if (a.version > h.opened) opt("refresh", "读最新版", `你读的是第 ${h.opened} 版，最新是第 ${a.version} 版`, () => go(`/a/${a.id}?v=${a.version}`));
    opt("refresh", "重置进度", "下次打开从头读，历史记录保留", async () => { try { await write(() => { h.progress = 0; }); toast("已重置进度"); load(); } catch (error) { toast(failText(error, "重置")); } });
    opt("trash", "从历史中删除", "只删这条记录；收藏、划线和笔记不受影响", async () => { const at = history.indexOf(h); try { await write(() => history.splice(at, 1)); toast("已删除记录", { label: "撤销", run: () => { history.splice(at, 0, h); load(); } }); load(); } catch (error) { toast(failText(error, "删除")); } }, "danger");
    const handle = sheet({ title: a.title, body: list });
  }
  load();
}

// ── 消息中心 ──
export function inboxPage(page, { query }) {
  let tab = query.get("tab") || "all";
  const head = el("div");
  const body = el("div");
  const readAll = button("tb-text", "全部已读", async () => {
    const before = myInbox().filter((m) => !m.read);
    for (const m of before) m.read = true;
    paint();
    try { await write(() => true); toast("已全部标为已读"); document.dispatchEvent(new Event("unread-changed")); }
    catch (error) { for (const m of before) m.read = false; paint(); toast(failText(error, "标记已读")); }
  });
  page.append(topbar("消息", { fallback: "/me", actions: [readAll] }), head, body);
  let items = [];
  async function load() {
    body.replaceChildren(skeleton(4));
    try { items = await read(() => myInbox(), { main: true }); paint(); }
    catch (error) { head.replaceChildren(); body.replaceChildren(failed(load, "消息")); }
  }
  function paint() {
    const n = items.filter((m) => !m.read).length;
    readAll.disabled = !n;
    head.replaceChildren(tabs([["all", "全部"], ["unread", "未读", n], ["reply", "回复"]], tab, (v) => { tab = v; paint(); }));
    const list = items.filter((m) => tab === "all" || (tab === "unread" ? !m.read : m.kind === "reply"));
    body.replaceChildren();
    if (!list.length) { body.append(stateBlock({ title: tab === "unread" ? "没有未读消息" : "还没有消息", text: "同事评论、回复、引用或赞了你的观点时，会在这里提醒你。" })); return; }
    for (const m of list) {
      const who = people[m.actor];
      const label = m.kind === "like" && m.onComment ? "赞了你的评论" : labels[m.kind];
      const node = button(`msg${m.read ? " read" : ""}`, [avatar(who), el("div", null, el("p", "msg-line", el("b", null, who.name), " ", label), el("p", "msg-ex", m.excerpt), el("time", null, when(m.at))), m.read ? null : el("span", "dot-u", null)], async () => {
        if (!m.read) { m.read = true; write(() => true, { delay: 200 }).catch(() => { m.read = false; }); document.dispatchEvent(new Event("unread-changed")); }
        const post = postById(m.post);
        if (m.gone || !post || !canSee(post) || post.status) { toast("原内容已撤回、下架，或你已不在对应群组"); paint(); return; }
        go(`/plaza/post/${m.post}${m.comment ? `?c=${m.comment}` : ""}`);
      });
      node.setAttribute("aria-label", `${who.name}${label}${m.read ? "" : "，未读"}`);
      body.append(node);
    }
    body.append(el("p", "foot-note", "消息只包含评论、回复、引用和点赞；在一台设备上读过，其他设备同步为已读。"));
  }
  load();
}

// ── 设置 ──
export function settingsPage(page) {
  const root = document.documentElement;
  const seg = (options, current, onPick) => {
    const node = el("div", "seg");
    for (const [value, label] of options) node.append(button(null, label, (e) => { for (const b of node.children) b.setAttribute("aria-pressed", String(b === e.currentTarget)); onPick(value); }, { "aria-pressed": String(value === current) }));
    return node;
  };
  let rate = "1";
  const sample = el("p", "prose", "降准后金融机构加权平均存款准备金率约为6.2%，后续总量工具的空间正在收窄。");
  sample.style.cssText = "margin:4px var(--right) 0 var(--left);padding:12px 14px;border-radius:12px;background:var(--sunk)";
  page.append(topbar("阅读与收听", { fallback: "/me", sample: false }),
    el("h2", "sec-h", "外观"),
    el("div", "rows plain", el("div", "row", el("span", "row-main", "主题", el("small", null, "与刊头的切换按钮同步")), seg([["light", "浅色"], ["dark", "暗灰"]], root.dataset.theme || "light", (v) => document.dispatchEvent(new CustomEvent("theme-change", { detail: v }))))),
    el("h2", "sec-h rule", "阅读"),
    el("div", "rows plain", el("div", "row", el("span", "row-main", "正文字号"), seg([["0", "小"], ["1", "标准"], ["2", "大"]], root.dataset.readingSize || "1", (v) => { root.dataset.readingSize = v; }))), sample,
    el("h2", "sec-h rule", "收听"),
    el("div", "rows plain",
      el("div", "row", el("span", "row-main", "倍速", el("small", null, "保持音调")), seg([["0.75", "0.75"], ["1", "1"], ["1.5", "1.5"], ["2", "2"]], rate, (v) => { rate = v; })),
      button("row", [el("span", "row-main", "音色", el("small", null, "在播放器里选择，沿用现有设置")), el("span", "row-meta", "默认"), icon("chevronRight", "chev")], () => toast("音色在播放器里选择，本次不改动"))),
    el("p", "foot-note", "这些偏好只保存在这台设备的浏览器里，不包含任何个人数据。账号相关设置在「账号与安全」。"));
}
