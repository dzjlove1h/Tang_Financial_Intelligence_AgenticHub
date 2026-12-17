// 企业广场：首页（热门索引 + 最新时间线）、热门、搜索、观点详情与讨论、写观点与发布预览。
import { ApiError, avatar, back, banner, busy, button, confirmSheet, dayKey, dayLabel, el, failText, go, icon, mast, read, replace, sampleTag, sheet, skeleton, stamp, stateBlock, toast, topbar, when, write } from "./core.js";
import { articleSource, articles, canSee, comments, groupById, highlights, joined, posts, postById, quoteOf, session, unread } from "./data.js";
import { actions, citation, inScope, isMine, kindLabel, moreMenu, opItem, person, reportSheet, richText, scopeName, scopeSheet, scopeTitle, visiblePosts } from "./opinion.js";

let scope = "all";
let flashId = null;
let synced = false;
const PAGE = 5;

function errorState(error, retry, { group } = {}) {
  if (error.status === 403 && group) return stateBlock({ tone: "denied", title: `你已不在「${group.name}」`, text: "组内观点、相关搜索结果和收藏已从本机清除。如需继续查看，请联系企业管理员。", action: "回到全部可见", onAction: () => { scope = "all"; retry(); } });
  if (error.status === 403) return stateBlock({ tone: "denied", title: "你没有查看这里的权限", text: "权限以服务端为准。如果你认为这是错误，请联系企业管理员。" });
  if (error.status === 404) return stateBlock({ tone: "denied", title: "这条观点已不可见", text: "可能已被撤回、删除、下架，或你已不在对应的群组。", action: "回到企业广场", onAction: () => replace("/plaza") });
  return stateBlock({ tone: "error", title: "观点没有加载出来", text: "服务暂时不可用，已保留你上次看到的位置。", action: "重试", onAction: retry });
}

export function hotOf(sc, limit = 3) {
  return visiblePosts(sc).filter((post) => post.score > 0 && Date.now() - post.at < 7 * 864e5).sort((a, b) => b.score - a.score).slice(0, limit);
}
const firstLine = (post) => post.body.split(/(?<=[？。！?])/)[0];

// ── 首页 ──
export function plazaHome(page) {
  const count = el("span", "count");
  const bell = button("icon-btn", [icon("bell"), count], () => go("/me/inbox"));
  const scopeBtn = button("scope-btn", [el("span", null, scopeTitle(scope)), icon("chevronDown")], () => scopeSheet(scope, (value) => { scope = value; window.scrollTo(0, 0); load(); }), { "aria-haspopup": "dialog" });
  const ptr = el("div", "ptr", "下拉刷新");
  const pill = el("div", "new-pill");
  pill.hidden = true;
  const body = el("div");
  const fab = button("fab-write", [icon("pen"), "写观点"], () => go(groupById(scope) ? `/plaza/compose?group=${scope}` : "/plaza/compose"));
  page.append(mast(button("icon-btn", icon("search"), () => go("/plaza/search"), { "aria-label": "搜索观点" }), bell), el("nav", "scope-bar", scopeBtn, sampleTag()), ptr, pill, body, fab);

  let list = [], shown = 0, lastDay = null, stream, tail, observer;
  function paintBell() {
    const n = unread();
    count.textContent = n > 99 ? "99+" : String(n);
    count.hidden = !n;
    bell.setAttribute("aria-label", n ? `消息，${n} 条未读` : "消息");
  }
  async function load({ silent = false } = {}) {
    scopeBtn.firstChild.textContent = scopeTitle(scope);
    fab.lastChild.textContent = groupById(scope) ? "在组内写观点" : "写观点";
    if (!silent) body.replaceChildren(skeleton(5));
    try {
      const data = await read(() => ({ hot: hotOf(scope), items: visiblePosts(scope) }), { main: true });
      render(data);
    } catch (error) { body.replaceChildren(errorState(error, load, { group: groupById(scope) })); }
  }
  function render(data) {
    observer?.disconnect();
    body.replaceChildren();
    const group = groupById(scope);
    if (data.empty || !data.items.length) {
      body.append(stateBlock({ title: group ? `「${group.name}」还没有观点` : "还没有同事发布观点", text: group ? "组内观点只有组内成员能看到，回复也只在组内。" : "读文章时划线，再从划线分享到这里；也可以直接写观点。", action: group ? "在组内写观点" : "写第一条观点", onAction: () => fab.click() }));
      return;
    }
    if (data.hot.length) {
      const hot = el("section", "hot", el("div", "hot-h", group ? `${group.name} · 近 7 天讨论最多` : "近 7 天讨论最多", el("small", null, "每位同事只计一次"), button("link", ["全部热门", icon("chevronRight")], () => go(`/plaza/hot`))));
      data.hot.forEach((post, i) => hot.append(button("rank", [el("b", null, String(i + 1)), el("p", null, firstLine(post)), el("small", null, `${person(post.author).name} · ${scopeName(post)} · ${post.comments} 讨论`)], () => go(`/plaza/post/${post.id}`))));
      body.append(hot);
    }
    list = data.items; shown = 0; lastDay = null;
    stream = el("div"); tail = el("div", "more"); const sentinel = el("div");
    body.append(stream, tail, sentinel);
    observer = new IntersectionObserver((entries) => { if (entries[0].isIntersecting) more(); }, { rootMargin: "240px" });
    observer.observe(sentinel);
    more(true);
    if (flashId) { const node = stream.querySelector(`[data-id="${flashId}"]`); flashId = null; if (node) { node.classList.add("flash"); node.scrollIntoView({ block: "center" }); } }
    if (!synced) { synced = true; setTimeout(arrive, 24000); }
  }
  let loading = false;
  async function more(first = false) {
    if (loading || shown >= list.length) { if (shown >= list.length && list.length) tail.textContent = "没有更早的观点了"; return; }
    loading = true;
    if (!first) { tail.textContent = "正在加载…"; await new Promise((resolve) => setTimeout(resolve, 360)); }
    for (const post of list.slice(shown, shown + PAGE)) {
      const key = dayKey(post.at);
      if (key !== lastDay) { lastDay = key; const label = dayLabel(post.at); stream.append(el("h2", "day", label.name, el("small", null, label.sub))); }
      stream.append(opItem(post));
    }
    shown += PAGE;
    tail.textContent = shown >= list.length ? "没有更早的观点了" : "";
    loading = false;
  }
  // 定时同步：有新观点时不打断阅读，只在顶部提示。
  function arrive() {
    if (posts.some((post) => post.id === "p17")) return;
    posts.push({ id: "p17", author: "u4", group: null, kind: "original", at: Date.now(), body: "11 月社零 3.2% 比预期好一点，但汽车和家电还是拖累项，以旧换新的边际效果在减弱。#消费", likes: 0, comments: 0, score: 0 });
    if (page.hidden || !inScope(postById("p17"), scope)) return;
    pill.replaceChildren(button(null, "有 1 条新观点", () => { pill.hidden = true; flashId = "p17"; window.scrollTo({ top: 0 }); load({ silent: true }); }));
    pill.hidden = false;
  }
  // 下拉刷新（只在页面顶端触发）。
  let startY = null;
  page.addEventListener("touchstart", (event) => { startY = window.scrollY <= 0 ? event.touches[0].clientY : null; }, { passive: true });
  page.addEventListener("touchmove", (event) => {
    if (startY == null) return;
    const dy = event.touches[0].clientY - startY;
    ptr.classList.toggle("show", dy > 24);
    ptr.textContent = dy > 72 ? "松开刷新" : "下拉刷新";
  }, { passive: true });
  page.addEventListener("touchend", async () => {
    if (startY == null) return;
    startY = null;
    if (ptr.textContent !== "松开刷新") { ptr.classList.remove("show"); return; }
    ptr.textContent = "正在刷新…";
    await load({ silent: true });
    ptr.classList.remove("show");
    toast("已是最新");
  });
  let lastY = 0;
  window.addEventListener("scroll", () => {
    if (page.hidden) return;
    const y = window.scrollY;
    if (y > lastY + 6 && y > 160) fab.classList.add("tucked");
    else if (y < lastY - 6) fab.classList.remove("tucked");
    lastY = y;
  }, { passive: true });
  document.addEventListener("plaza-changed", () => { if (!page.hidden) load({ silent: true }); else page.dataset.stale = "1"; });
  paintBell();
  load();
  return {
    onShow() { paintBell(); if (page.dataset.stale) { delete page.dataset.stale; load({ silent: true }); } },
    reselect() { window.scrollTo({ top: 0, behavior: "smooth" }); },
    reload: () => load(),
  };
}

// ── 热门 ──
export function plazaHot(page) {
  const scopeBtn = button("tb-text", scopeTitle(scope), () => scopeSheet(scope, (value) => { scope = value; scopeBtn.textContent = scopeTitle(scope); load(); }));
  const body = el("div");
  page.append(topbar("近 7 天热门", { fallback: "/plaza", actions: [scopeBtn] }), body);
  async function load() {
    body.replaceChildren(skeleton(4));
    try {
      const items = await read(() => hotOf(scope, 20), { main: true });
      body.replaceChildren(banner("info", "按近 7 天的互动计分：赞 1 分、讨论 2 分、引用 3 分；每位同事对同一条观点只取最高的一项，作者本人的互动不计。"));
      if (!items.length) { body.append(stateBlock({ title: "近 7 天还没有热门观点", text: "有同事讨论、引用后会出现在这里。" })); return; }
      const list = el("div");
      items.forEach((post) => list.append(opItem(post)));
      body.append(list, el("div", "end-note", "只显示你有权查看的观点"));
    } catch (error) { body.replaceChildren(errorState(error, load, { group: groupById(scope) })); }
  }
  load();
}

// ── 搜索 ──
export function plazaSearch(page, { query }) {
  const input = el("input");
  input.type = "search"; input.placeholder = "搜索观点、作者或 #话题"; input.maxLength = 120; input.enterKeyHint = "search";
  input.setAttribute("aria-label", "搜索观点");
  input.value = query.get("q") || "";
  let order = "recent";
  const seg = el("div", "seg");
  for (const [value, label] of [["recent", "最新"], ["hot", "热门"]]) seg.append(button(null, label, () => { order = value; for (const b of seg.children) b.setAttribute("aria-pressed", String(b.textContent === label)); run(); }, { "aria-pressed": String(value === order) }));
  seg.style.width = "132px";
  const scopeChip = button("chip", [icon("people"), el("span", null, scopeTitle(scope)), icon("chevronDown")], () => scopeSheet(scope, (value) => { scope = value; scopeChip.children[1].textContent = scopeTitle(scope); run(); }));
  const tools = el("div", "filters", seg, scopeChip);
  tools.style.alignItems = "center";
  const body = el("div");
  const head = el("header", "topbar sub-top", button("icon-btn", icon("back"), () => back("/plaza"), { "aria-label": "返回" }), el("label", "search", icon("search"), input));
  page.append(head, tools, body);
  let timer;
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, 320); });
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") { clearTimeout(timer); run(); input.blur(); } });
  function idle() {
    const chips = el("div", "filters", ...["#降准", "#信用债", "#出口数据", "#光伏产能", "林珂"].map((word) => button("chip", word, () => { input.value = word; run(); })));
    body.replaceChildren(el("p", "sec-h", "可以这样搜", el("small", null, "不记录搜索历史")), chips, el("p", "foot-note", "只会搜到你有权查看的观点：企业公开的，以及你所在群组的。"));
  }
  async function run() {
    const q = input.value.trim();
    history.replaceState(null, "", `#/plaza/search${q ? `?q=${encodeURIComponent(q)}` : ""}`);
    if (!q) return idle();
    body.replaceChildren(skeleton(3));
    try {
      const word = q.replace(/^#/, "");
      const found = await read(() => visiblePosts(scope).filter((post) => post.body.includes(word) || person(post.author).name.includes(word)), { main: true });
      const sorted = order === "hot" ? [...found].sort((a, b) => b.score - a.score) : found;
      if (!sorted.length) { body.replaceChildren(stateBlock({ title: `没有找到与「${q}」相关的观点`, text: scope === "all" ? "试试更短的关键词或换一个话题。" : "当前只搜了一个范围，可以切换到「全部可见」再试。" })); return; }
      const list = el("div");
      sorted.slice(0, 6).forEach((post) => list.append(opItem(post, { query: word })));
      body.replaceChildren(el("p", "sec-h", `${sorted.length} 条结果`, el("small", null, order === "hot" ? "按热度" : "按时间")), list, el("div", "end-note", sorted.length > 6 ? "继续下滑加载更多" : "没有更多结果了"));
    } catch (error) { body.replaceChildren(errorState(error, run)); }
  }
  q0();
  function q0() { if (input.value) run(); else idle(); setTimeout(() => input.focus(), 60); }
}

// ── 讨论线程（观点讨论与文章评论共用，两者数据分开） ──
export function threadView(items, { onReply, emptyText = "还没有讨论，来说第一句。" } = {}) {
  const box = el("div", "thread");
  const byId = Object.fromEntries(items.map((c) => [c.id, c]));
  const roots = items.filter((c) => !c.parent);
  const rootOf = (c) => { let at = c; while (at.parent && byId[at.parent]) at = byId[at.parent]; return at; };
  if (!roots.length) { box.append(el("p", "end-note", emptyText)); return box; }
  for (const root of roots) {
    const node = commentNode(root, { onReply, byId });
    const replies = items.filter((c) => c.parent && rootOf(c) === root).sort((a, b) => a.at - b.at);
    if (replies.length) {
      const holder = el("div", "replies");
      replies.forEach((reply, i) => { const r = commentNode(reply, { reply: true, onReply, byId }); if (i >= 2) r.hidden = true; holder.append(r); });
      if (replies.length > 2) holder.append(button("show-replies", `展开 ${replies.length - 2} 条回复`, (event) => { for (const r of holder.children) r.hidden = false; event.currentTarget.remove(); }));
      node.querySelector(".cmt-main").append(holder);
    }
    box.append(node);
  }
  return box;
}
function commentNode(c, { reply = false, onReply, byId }) {
  const who = person(c.author);
  const node = el("div", `cmt${reply ? " reply" : ""}`);
  node.dataset.id = c.id;
  const by = el("div", "cmt-by", el("b", null, who.name));
  if (c.author === session.me.id) by.append(el("span", "me-tag", "我"));
  if (c.group && groupById(c.group)) by.append(el("span", "grp", icon("lock"), groupById(c.group).name));
  by.append(el("time", null, stamp(c.at)));
  const quoteLine = c.quote && c.status !== "deleted" ? el("q", "cmt-quote", c.quote) : null;
  const text = el("p", "cmt-text");
  const parent = c.parent && byId[c.parent];
  if (reply && parent && parent.parent) text.append(el("span", "to", `回复 ${person(parent.author).name}：`));
  text.append(c.status === "deleted" ? "（评论已删除）" : c.body);
  const like = button("act", [icon("like"), el("span", null, c.likes ? String(c.likes) : "赞")], null, { "aria-pressed": String(!!c.liked) });
  like.addEventListener("click", async () => { c.liked = !c.liked; c.likes += c.liked ? 1 : -1; like.setAttribute("aria-pressed", String(c.liked)); like.lastChild.textContent = c.likes ? String(c.likes) : "赞"; try { await write(() => true, { delay: 300 }); } catch (error) { c.liked = !c.liked; c.likes += c.liked ? 1 : -1; like.setAttribute("aria-pressed", String(c.liked)); like.lastChild.textContent = c.likes ? String(c.likes) : "赞"; toast(failText(error, "点赞")); } });
  const acts = el("div", "acts", like, button("act", [icon("comment"), el("span", null, "回复")], () => onReply?.(c)));
  const mine = c.author === session.me.id;
  acts.append(button("act push", icon("more"), () => {
    const list = el("div");
    if (mine) list.append(button("opt danger", [icon("trash"), el("span", null, "删除评论", el("small", null, "已有回复保留，显示为「评论已删除」"))], async () => { handle.close(); if (await confirmSheet({ title: "删除这条评论？", text: "删除后不能恢复。", ok: "删除", danger: true })) { try { await write(() => { c.status = "deleted"; }); text.lastChild.textContent = "（评论已删除）"; toast("已删除"); } catch (error) { toast(failText(error, "删除")); } } }));
    else list.append(button("opt", [icon("flag"), el("span", null, "举报评论")], () => { handle.close(); reportSheet({ kind: "评论", excerpt: c.body }); }));
    if (c.post) list.append(button("opt", [icon("bookmark"), el("span", null, c.saved ? "取消收藏评论" : "收藏评论", el("small", null, "在「我的 · 收藏 · 评论」里找到"))], async () => { handle.close(); c.saved = !c.saved; toast(c.saved ? "已收藏评论" : "已取消收藏"); }));
    const handle = sheet({ title: "评论操作", body: list });
  }, { "aria-label": "更多操作" }));
  node.append(avatar(who, reply ? "xs" : "sm"), el("div", "cmt-main", by, quoteLine, text, acts));
  if (reply) node.firstChild.style.cssText = "width:24px;height:24px;font-size:11.5px";
  return node;
}

// 底部输入：回复对象提示、发送中、失败保留文字、群组内容先确认范围。
export function composerBar({ audience, placeholder = "写下你的看法…", onSend, groupName }) {
  const bar = el("div", "composer");
  const to = el("div", "reply-to");
  to.hidden = true;
  const ta = el("textarea");
  ta.rows = 1; ta.placeholder = placeholder; ta.maxLength = 5000;
  ta.setAttribute("aria-label", "输入评论");
  const send = button("send", "发送", () => submit(), { disabled: "" });
  const status = el("div");
  let target = null, confirmed = !groupName;
  ta.addEventListener("input", () => { send.disabled = !ta.value.trim(); ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 132) + "px"; });
  bar.append(status, to, el("div", "cbox", ta, send), el("div", "aud", icon(groupName ? "lock" : "building"), audience));
  async function submit() {
    const text = ta.value.trim();
    if (!text) return;
    if (!confirmed) {
      status.replaceChildren(banner("warn", `将发送到「${groupName}」，只有组内成员能看到。`, { label: "确认发送", run: () => { confirmed = true; status.replaceChildren(); submit(); } }));
      return;
    }
    await busy(send, async () => {
      try {
        await onSend(text, target);
        ta.value = ""; ta.style.height = ""; send.disabled = true; setTarget(null); status.replaceChildren();
      } catch (error) { status.replaceChildren(banner("danger", failText(error, "发送"), { label: "重试", run: submit })); }
    }, "发送中");
  }
  function setTarget(comment) {
    target = comment;
    to.hidden = !comment;
    if (comment) { to.replaceChildren(el("span", null, "回复 ", el("b", null, person(comment.author).name)), button("icon-btn", icon("close"), () => setTarget(null), { "aria-label": "取消回复" })); ta.placeholder = `回复 ${person(comment.author).name}`; ta.focus(); }
    else ta.placeholder = placeholder;
  }
  // 软键盘：让输入条贴在键盘上方。
  const vv = window.visualViewport;
  if (vv) { const fit = () => bar.style.setProperty("--kb", Math.max(0, window.innerHeight - vv.height - vv.offsetTop) + "px"); vv.addEventListener("resize", fit); vv.addEventListener("scroll", fit); }
  return { bar, setTarget, focus: () => ta.focus() };
}

// ── 观点详情 ──
export function plazaDetail(page, { params, query }) {
  const post = postById(params.id);
  const more = button("icon-btn", icon("more"), () => post && moreMenu(post, { onChange: load }), { "aria-label": "更多操作" });
  const body = el("div");
  page.append(topbar("观点", { fallback: "/plaza", actions: [more] }), body);
  let composer;
  async function load() {
    body.replaceChildren(skeleton(3));
    composer?.bar.remove();
    try {
      await read(() => { if (!post || post.status || !canSee(post)) throw new ApiError(404, "不可见"); return post; }, { main: true });
      render();
    } catch (error) { body.replaceChildren(errorState(error, load)); }
  }
  function render() {
    const author = person(post.author);
    const box = el("article", "detail");
    box.append(el("div", "d-author", avatar(author, "md"), el("div", null, el("b", null, author.name), el("small", null, `${stamp(post.at)}${kindLabel[post.kind] ? " · " + kindLabel[post.kind] : ""}`))));
    // 撤回、删除、下架的观点由 load() 按 404 处理（服务端直接返回 404），这里只渲染已发布的观点。
    box.append(el("div", "d-text", richText(post.body)));
    if (post.image) { const img = el("img"); img.src = post.image; img.alt = "观点配图"; box.append(button("op-img", img, () => import("./opinion.js").then((m) => m.viewImage(post.image)), { "aria-label": "查看大图" })); }
    const cite = citation(post, { full: true });
    if (cite) box.append(cite);
    box.append(el("div", "d-scope", icon(post.group ? "lock" : "building"), post.group ? `仅「${groupById(post.group).name}」成员可见，回复也只在组内` : "企业内部公开 · 全体同事可见"));
    box.append(actions(post, { detail: true }));
    const list = comments.filter((c) => c.post === post.id);
    const older = Math.max(0, post.comments - list.length);
    const head = el("h2", "sec-h rule", `讨论 ${post.comments}`, el("small", null, "按时间"));
    body.replaceChildren(box, head);
    if (older) body.append(el("div", "thread", button("show-replies", `查看更早的 ${older} 条讨论`, (event) => { event.currentTarget.replaceWith(el("p", "end-note", "（示例数据只准备了最近的讨论）")); })));
    const thread = threadView(list, { onReply: (c) => composer?.setTarget(c) });
    body.append(thread);
    const group = post.group && groupById(post.group);
    composer = composerBar({
      audience: group ? `回复仅「${group.name}」成员可见` : "回复企业内部公开",
      groupName: group?.name,
      onSend: async (text, target) => {
        const c = await write(() => { const item = { id: "c" + Date.now(), post: post.id, author: session.me.id, parent: target?.id, at: Date.now(), body: text, likes: 0 }; comments.push(item); post.comments += 1; return item; });
        render();
        const node = body.querySelector(`[data-id="${c.id}"]`);
        node?.classList.add("flash");
        node?.scrollIntoView({ block: "center", behavior: "smooth" });
      },
    });
    page.append(composer.bar);
    if (query.get("reply")) setTimeout(() => composer.focus(), 80);
  }
  load();
  return { onLeave() { composer?.bar.remove(); } };
}

// ── 写观点 ──
let pending = null;
export const setPending = (value) => { pending = value; };

function quoteFrom(query) {
  const raw = query.get("quote");
  if (!raw) return null;
  if (raw === "pending" && pending) return pending;
  const [type, id] = raw.split(":");
  if (type === "post") return { type: "post", post: postById(id) };
  if (type === "article") return { type: "article", article: articles[id], version: articles[id]?.version };
  if (type === "highlight") { const h = highlights.find((x) => x.id === id); return h && { type: "highlight", highlight: h, article: articles[h.article], version: articles[h.article].version, text: quoteOf(h), missing: h.status === "missing" }; }
  return null;
}

export function plazaCompose(page, { query }) {
  const me = session.me;
  let quote = quoteFrom(query);
  let audience = query.get("group") && joined(groupById(query.get("group"))) ? query.get("group") : "org";
  let image = null, mode = "edit", previewAt = 0;
  const notices = el("div");
  let lock = null;
  if (quote?.type === "post" && quote.post?.group) { audience = quote.post.group; lock = `引用了群组内的观点，只能发布在「${groupById(quote.post.group).name}」`; }
  if (quote?.missing) {
    const h = quote.highlight;
    notices.append(banner("warn", "这条划线在最新版原文里找不到原来的位置，需要先重新关联才能分享。", { label: "去重新关联", run: () => go(`/a/${h.article}?relink=${h.id}`) }));
    quote = null;
  }
  if (quote && quote.article) {
    const source = articleSource(quote.article);
    if (!source.allow) { notices.append(banner("warn", `「${source.name}」暂未开通引用（${source.basis}）。可以发布不带引用的观点，或请管理员按来源开通。`)); quote = null; }
    else if (quote.text && quote.text.length > source.max) notices.append(banner("warn", `摘录有 ${quote.text.length} 字，超过该来源允许的 ${source.max} 字，请回到原文缩短选择。`));

  }
  const ta = el("textarea", "c-text");
  ta.placeholder = quote?.type === "post" ? "说说你对这条观点的补充或不同看法" : "说说你的判断。可以用 #话题 方便同事检索";
  ta.maxLength = 5000;
  ta.setAttribute("aria-label", "观点正文");
  const counter = el("span", "counter", "0 / 5000");
  const previewBtn = button("tb-text primary", "预览", () => toPreview(), { disabled: "" });
  const cancel = button("tb-text", "取消", () => leave());
  const head = el("header", "topbar sub-top", cancel, el("h1", "tb-title", "写观点"), previewBtn);
  head.style.paddingLeft = "calc(var(--left) - 4px)";
  const audRow = button("aud-row", null, () => { if (!lock) pickAudience(); });
  const attach = el("div");
  const file = el("input");
  file.type = "file"; file.accept = "image/jpeg,image/png,image/webp"; file.hidden = true;
  const imgTool = button("tool", [icon("image"), "图片"], () => file.click());
  const tools = el("div", "c-tools", imgTool, button("tool", [el("b", null, "#"), "话题"], () => { ta.setRangeText("#", ta.selectionStart, ta.selectionEnd, "end"); ta.focus(); sync(); }), counter);
  const editor = el("div", "compose", audRow, notices, ta, attach, tools, el("p", "hint", "不保存草稿：离开本页后已写内容会清除。私人笔记和划线颜色永远不会随观点公开。"));
  const body = el("div");
  page.classList.add("composing");
  page.append(head, body, file);
  body.append(editor);
  paintAudience(); paintAttach(); sync();
  ta.addEventListener("input", sync);
  file.addEventListener("change", () => {
    const f = file.files[0];
    file.value = "";
    if (!f) return;
    if (f.size > 1.2 * 1024 * 1024) { notices.replaceChildren(banner("danger", "图片超过 1.2 MB，请压缩后再选。支持 JPG、PNG、WebP。")); return; }
    image = URL.createObjectURL(f); paintAttach(); sync();
  });
  function sync() {
    const n = ta.value.length;
    counter.textContent = `${n} / 5000`;
    counter.classList.toggle("over", n > 5000);
    previewBtn.disabled = !(ta.value.trim() || image) || notices.querySelector(".banner.warn") && quote?.text && quote.text.length > articleSource(quote.article).max;
    imgTool.disabled = !!image || !!quote;
    imgTool.title = quote ? "引用类观点不能带图片" : image ? "每条观点最多 1 张图片" : "";
  }
  function paintAudience() {
    const g = groupById(audience);
    audRow.replaceChildren(icon(lock ? "lock" : g ? "people" : "building"), el("span", null, "发布到 ", el("b", null, g ? g.name : "企业内部公开")), el("span", "hint", g ? " · 仅组内成员可见" : " · 全体同事可见"), ...(lock ? [] : [icon("chevronRight", "chev")]));
    audRow.classList.toggle("locked", !!lock);
    if (lock) audRow.title = lock;
    if (lock && !notices.dataset.lock) { notices.dataset.lock = "1"; notices.append(banner("info", lock)); }
  }
  function pickAudience() {
    const list = el("div");
    const add = (value, label, note) => list.append(button("opt", [icon(value === "org" ? "building" : "people"), el("span", null, label, el("small", null, note))], () => { audience = value; paintAudience(); handle.close(); }, { role: "menuitemradio", "aria-checked": String(audience === value) }));
    add("org", "企业内部公开", "全体同事可见，可被其他同事引用");
    for (const g of groupsJoined()) add(g.id, g.name, "仅组内成员可见；组内内容不能被引用到企业公开区或其他群组");
    const handle = sheet({ title: "发布到", body: list });
  }
  function paintAttach() {
    attach.replaceChildren();
    if (quote) {
      const fake = { kind: quote.type === "post" ? "quote_post" : quote.text ? "quote_highlight" : "quote_article", quotes: quote.post?.id, article: quote.article?.id, version: quote.version, quote: quote.text };
      const card = el("div", "attach", citation(fake), button("x-btn on-paper", icon("close"), () => { quote = null; lock = null; notices.replaceChildren(); paintAudience(); paintAttach(); sync(); }, { "aria-label": "移除引用" }));
      attach.append(card);
      if (quote.type === "highlight") attach.append(banner("private", "只公开所选原文和你写的观点；这条划线的颜色和私人笔记不会公开，删除私人划线也不会删除这条观点。"));
    }
    if (image) {
      const img = el("img"); img.src = image; img.alt = "待发布图片";
      attach.append(el("div", "c-img", img, button("x-btn", icon("close"), () => { image = null; paintAttach(); sync(); }, { "aria-label": "移除图片" })));
    }
  }
  function draft() {
    return { id: "draft", author: me.id, group: audience === "org" ? null : audience, kind: quote ? (quote.type === "post" ? "quote_post" : quote.text ? "quote_highlight" : "quote_article") : "original", at: Date.now(), body: ta.value.trim(), image, quotes: quote?.post?.id, article: quote?.article?.id, version: quote?.version, quote: quote?.text, likes: 0, comments: 0, score: 0 };
  }
  function toPreview() {
    mode = "preview"; previewAt = Date.now();
    const d = draft();
    const g = groupById(audience);
    const item = opItem(d, { onOpen: () => {} });
    item.querySelector(".acts")?.remove();
    const status = el("div");
    const confirm = button("btn primary", "确认发布", () => publish(confirm, status));
    const meta = el("dl", "pv-meta",
      el("div", null, el("dt", null, "发布到"), el("dd", null, g ? g.name : "企业内部公开")),
      el("div", null, el("dt", null, "谁能看到"), el("dd", null, g ? "仅组内成员；回复和引用也只在组内" : "全体同事")),
      quote?.article ? el("div", null, el("dt", null, "引用版本"), el("dd", null, `原文第 ${quote.version} 版，原文更新后仍显示这一版`)) : null,
      el("div", null, el("dt", null, "之后"), el("dd", null, "可以撤回或仅撤销引用，不能修改正文")));
    head.replaceChildren(button("icon-btn", icon("back"), () => toEdit(), { "aria-label": "返回修改" }), el("h1", "tb-title", "预览"));
    head.style.paddingLeft = "";
    body.replaceChildren(el("div", "compose", banner("info", "这是发布后同事看到的样子。预览 5 分钟内有效，过期需要重新预览。"), status, el("div", "pv-frame", item), meta), el("div", "sheet-foot", button("btn ghost", "返回修改", () => toEdit()), confirm));
  }
  function toEdit() {
    mode = "edit";
    head.replaceChildren(cancel, el("h1", "tb-title", "写观点"), previewBtn);
    head.style.paddingLeft = "calc(var(--left) - 4px)";
    body.replaceChildren(editor);
  }
  async function publish(btn, status) {
    if (Date.now() - previewAt > 5 * 60e3) { status.replaceChildren(banner("warn", "预览已过期，请返回修改后重新预览。")); return; }
    await busy(btn, async () => {
      try {
        const d = await write(() => { const p = { ...draft(), id: "p" + Date.now() }; posts.push(p); return p; }, { delay: 700 });
        flashId = d.id;
        document.dispatchEvent(new Event("plaza-changed"));
        toast(d.group ? `已发布到「${groupById(d.group).name}」` : "已发布到企业内部公开");
        mode = "done";
        if (d.group) { replace(`/plaza/group/${d.group}`); } else { scope = scope === "org" || scope === "all" ? scope : "all"; replace("/plaza"); }
      } catch (error) { status.replaceChildren(banner("danger", failText(error, "发布"), { label: "重试", run: () => publish(btn, status) })); }
    }, "发布中…");
  }
  async function leave() {
    if ((ta.value.trim() || image) && !(await confirmSheet({ title: "放弃这条观点？", text: "已写的文字和图片不会保存。", ok: "放弃", danger: true, cancel: "继续编辑" }))) return;
    mode = "done";
    back("/plaza");
  }
  setTimeout(() => ta.focus(), 80);
  return { onLeave() { page.classList.remove("composing"); } };
}
const groupsJoined = () => groupsAll().filter((g) => joined(g) && !g.archived_at);
import { groups as groupsData } from "./data.js";
const groupsAll = () => groupsData;
export { flashId };
export const markFlash = (id) => { flashId = id; };
