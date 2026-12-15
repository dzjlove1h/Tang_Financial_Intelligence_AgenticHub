// 观点条目与共用交互：引用卡片、操作行、更多菜单、举报、范围选择。企业广场、我的、阅读页共用。
import { avatar, button, confirmSheet, el, failText, go, icon, platformBadge, platforms, sheet, stamp as stampOf, toast, when, write, busy, ApiError, gapTag } from "./core.js";
import { articleSource, articles, canSee, groupById, myGroups, joined, people, postById, posts, saves, session } from "./data.js";

export const person = (id) => people[id];
export const kindLabel = { quote_article: "转发文章", quote_highlight: "分享划线", quote_post: "引用观点" };
export const isMine = (post) => post.author === session.me.id;
export const scopeName = (post) => (post.group ? groupById(post.group).name : "企业内部公开");

// 正文：#话题 可点，搜索词高亮。
export function richText(text, query) {
  const parts = [];
  const re = /#[\p{L}\p{N}_]{1,40}/gu;
  let last = 0;
  for (const hit of text.matchAll(re)) {
    if (hit.index > last) parts.push(...marked(text.slice(last, hit.index), query));
    const tag = hit[0];
    parts.push(button("topic", tag, (event) => { event.stopPropagation(); go(`/plaza/search?q=${encodeURIComponent(tag)}`); }));
    last = hit.index + tag.length;
  }
  if (last < text.length) parts.push(...marked(text.slice(last), query));
  return parts;
}
function marked(text, query) {
  if (!query) return [text];
  const q = query.replace(/^#/, "");
  const out = [];
  let from = 0;
  for (let at = text.indexOf(q); q && at >= 0; at = text.indexOf(q, from)) {
    out.push(text.slice(from, at), el("mark", "hit", q));
    from = at + q.length;
  }
  out.push(text.slice(from));
  return out;
}

// 引用卡片：自己的观点 > 原文摘录 > 来源信息；被引观点只露一层，不再往下嵌套。
export function citation(post, { full = false } = {}) {
  if (post.kind === "original") return null;
  if (post.kind === "quote_post") {
    const quoted = postById(post.quotes);
    if (!quoted || quoted.status || !canSee(quoted)) return el("div", "cite gone", icon("alert"), el("span", null, "原观点已撤回，或你没有查看权限"));
    const card = button("cite", null, (event) => { event.stopPropagation(); go(`/plaza/post/${quoted.id}`); }, { "aria-label": `查看${person(quoted.author).name}的原观点` });
    card.append(el("span", "cite-post", avatar(person(quoted.author), "xs"), el("b", null, person(quoted.author).name), el("span", null, when(quoted.at))));
    card.append(el("span", "cite-body", quoted.body));
    if (quoted.kind !== "original" && quoted.kind !== "quote_post" && quoted.article) card.append(el("span", "cite-note", `原观点还引用了《${articles[quoted.article].title}》`));
    if (full) card.append(el("span", "link", "查看原观点", icon("chevronRight")));
    return card;
  }
  if (post.unavailable || !post.article) return el("div", "cite gone", icon("alert"), el("span", null, "引用已失效：原文已删除，或你暂时没有这篇文章的阅读权限"));
  const article = articles[post.article];
  const source = articleSource(article);
  // 有引用许可、没有阅读权限：只显示获准摘录与出处，不给打开原文的入口。
  if (article.canRead === false) {
    const locked = el("div", "cite");
    if (post.quote) locked.append(el("span", "cite-quote", post.quote));
    locked.append(el("span", "cite-src", platformBadge(article.platform), el("span", null, `${source.name} · 第 ${post.version} 版`)), el("span", "cite-title", article.title || article.preview),
      el("span", "cite-note", "仅可查看获准引文：你没有这篇文章的阅读权限，打不开原文"));
    return locked;
  }
  const open = (version) => go(`/a/${article.id}?v=${version}`);
  const card = el(full ? "div" : "button", "cite");
  if (!full) { card.type = "button"; card.addEventListener("click", (event) => { event.stopPropagation(); open(post.version); }); }
  if (post.quote) card.append(el("span", "cite-quote", post.quote));
  const src = el("span", "cite-src", platformBadge(article.platform), el("span", null, `${source.name} · ${platforms.get(article.platform)}${post.version > 1 ? ` · 第 ${post.version} 版` : ""}`));
  card.append(src, el("span", "cite-title", article.title || article.preview));
  if (full) {
    const links = el("div", "cite-actions", button("link", ["查看发布时原文", icon("chevronRight")], () => open(post.version)));
    if (article.version > post.version) links.append(button("link", [`读最新版（第 ${article.version} 版）`, icon("chevronRight")], () => open(article.version)));
    card.append(links);
  }
  return card;
}

export function opItem(post, { query, onOpen, showGroup = true } = {}) {
  const author = person(post.author);
  const node = el("article", "op");
  node.dataset.id = post.id;
  const main = el("div", "op-main");
  const by = el("div", "byline", el("b", null, author.name));
  if (kindLabel[post.kind] && !post.status) by.append(el("span", "kind", kindLabel[post.kind]));
  if (post.group && showGroup) by.append(el("span", "grp", icon("lock"), groupById(post.group).name));
  const stamp = el("time", null, stampOf(post.at));
  by.append(stamp);
  main.append(by);
  node.append(avatar(author), main);
  if (post.status) {
    main.append(el("p", "op-text gone", "这条观点已不可见：可能已被撤回、删除或下架。"));
    return node;
  }
  const text = el("div", "op-text clamp", richText(post.body, query));
  main.append(text);
  requestAnimationFrame(() => {
    if (text.isConnected && text.scrollHeight > text.clientHeight + 2) {
      const more = button("more-text", "展开全文", (event) => { event.stopPropagation(); text.classList.remove("clamp"); more.remove(); });
      text.after(more);
    }
  });
  if (post.image) {
    const img = el("img");
    img.src = post.image; img.alt = "观点配图"; img.loading = "lazy";
    main.append(button("op-img", img, (event) => { event.stopPropagation(); viewImage(post.image); }, { "aria-label": "查看大图" }));
  }
  const cite = citation(post);
  if (cite) main.append(cite);
  main.append(actions(post));
  const open = onOpen || (() => go(`/plaza/post/${post.id}`));
  node.tabIndex = 0;
  node.setAttribute("aria-label", `${author.name}的观点，${stampOf(post.at)}`);
  node.addEventListener("click", (event) => { if (!event.target.closest("button, a, input, textarea")) open(post); });
  node.addEventListener("keydown", (event) => { if (event.key === "Enter" && event.target === node) open(post); });
  return node;
}

// 赞与收藏先改界面，失败时退回并说明原因。
export function toggle(node, post, field, countField) {
  return async (event) => {
    event.stopPropagation();
    if (node.dataset.busy) return;
    node.dataset.busy = "1";
    const before = post[field];
    post[field] = !before;
    if (countField) post[countField] += post[field] ? 1 : -1;
    paint();
    try {
      await write(() => {
        if (field !== "saved") return;
        const at = saves.findIndex((s) => s.target === "post" && s.id === post.id);
        if (post.saved && at < 0) saves.unshift({ target: "post", id: post.id, at: Date.now() });
        if (!post.saved && at >= 0) saves.splice(at, 1);
      }, { delay: 380 });
      if (field === "saved") toast(post.saved ? "已收藏到「我的 · 收藏 · 观点」" : "已取消收藏");
    }
    catch (error) { post[field] = before; if (countField) post[countField] += before ? 1 : -1; paint(); toast(failText(error, field === "liked" ? "点赞" : "收藏")); }
    finally { delete node.dataset.busy; }
    function paint() {
      node.setAttribute("aria-pressed", String(!!post[field]));
      if (countField) node.lastChild.textContent = post[countField] ? String(post[countField]) : "赞";
      else node.lastChild.textContent = post[field] ? "已收藏" : "收藏";
    }
  };
}

export function actions(post, { detail = false } = {}) {
  const row = el("div", "acts");
  const like = button("act", [icon("like"), el("span", null, post.likes ? String(post.likes) : "赞")], null, { "aria-pressed": String(!!post.liked), "aria-label": "赞" });
  like.addEventListener("click", toggle(like, post, "liked", "likes"));
  const talk = button("act", [icon("comment"), el("span", null, post.comments ? String(post.comments) : "讨论")], (event) => { event.stopPropagation(); go(`/plaza/post/${post.id}?reply=1`); }, { "aria-label": `讨论 ${post.comments} 条` });
  const save = button("act", [icon("bookmark"), el("span", null, post.saved ? "已收藏" : "收藏")], null, { "aria-pressed": String(!!post.saved) });
  save.addEventListener("click", toggle(save, post, "saved"));
  const more = button("act push", icon("more"), (event) => { event.stopPropagation(); moreMenu(post); }, { "aria-label": "更多操作" });
  row.append(like, detail ? button("act", [icon("quote"), el("span", null, "引用")], () => go(`/plaza/compose?quote=post:${post.id}`)) : talk, save, more);
  return row;
}

export function moreMenu(post, { onChange } = {}) {
  const mine = isMine(post);
  const admin = session.me.role === "admin";
  const list = el("div");
  const opt = (iconName, label, note, run, cls = "") => list.append(button(`opt ${cls}`, [icon(iconName), el("span", null, label, note ? el("small", null, note) : null)], () => { handle.close(); run(); }));
  opt("quote", "引用这条观点", post.group ? `只能发布在「${groupById(post.group).name}」内` : "发布一条带原观点的新观点", () => go(`/plaza/compose?quote=post:${post.id}`));
  if (mine) {
    if (post.kind !== "original") opt("link", "仅撤销引用", "保留你写的文字，去掉引用的原文或原观点", async () => {
      if (!(await confirmSheet({ title: "撤销引用？", text: "撤销后这条观点只保留你写的文字，其他同事将看不到引用内容。此操作不能恢复。", ok: "撤销引用" }))) return;
      try { await write(() => { post.kind = "original"; post.quote = null; post.article = null; post.quotes = null; }); toast("已撤销引用"); onChange?.(); }
      catch (error) { toast(failText(error, "撤销引用")); }
    });
    opt("archive", "撤回观点", "观点和下面的讨论对所有人不可见", async () => {
      if (!(await confirmSheet({ title: "撤回这条观点？", text: "撤回后这条观点、配图和下面的讨论对所有人都不可见；引用它的观点会显示「原观点已不可见」。撤回后不能恢复。", ok: "撤回", danger: true }))) return;
      try { await write(() => { post.status = "withdrawn"; }); toast("已撤回"); onChange?.(); }
      catch (error) { toast(failText(error, "撤回")); }
    }, "danger");
  } else {
    opt("flag", "举报", "说明原因，由企业管理员处理", () => reportSheet({ kind: "观点", excerpt: post.body }));
    if (admin) opt("shield", "管理员下架", "对全体成员隐藏，不能恢复", () => hideSheet(post, onChange), "danger");
  }
  const handle = sheet({ title: "观点操作", body: list });
}

const reasons = ["内容不实或误导", "涉及未公开信息", "不友善或人身攻击", "广告或无关内容", "其他"];
export function reportSheet(target) {
  let picked = null;
  const chips = el("div", "filters", ...reasons.map((reason) => {
    const chip = button("chip", reason, () => { picked = reason; for (const peer of chips.children) peer.setAttribute("aria-pressed", String(peer === chip)); submit.disabled = false; }, { "aria-pressed": "false" });
    return chip;
  }));
  chips.style.padding = "4px 0 8px";
  chips.style.flexWrap = "wrap";
  const detail = el("textarea", "input");
  detail.placeholder = "补充说明（选填，最多 500 字）";
  detail.maxLength = 500;
  const status = el("div");
  const submit = button("btn primary", "提交举报", async () => {
    await busy(submit, async () => {
      try {
        await write(() => true);
        handle.close();
        toast("已提交，管理员会尽快处理");
      } catch (error) { status.replaceChildren(el("p", "err", failText(error, "举报"))); }
    });
  }, { disabled: "" });
  const body = el("div", null,
    el("p", "hint", `举报的${target.kind}：「${target.excerpt.slice(0, 40)}${target.excerpt.length > 40 ? "…" : ""}」`),
    el("h4", "hint", "原因"), chips, detail, status,
    el("p", "sheet-note", "同一条内容在处理完成前只能举报一次。举报人不会告知被举报者。"));
  const handle = sheet({ title: "举报", body, foot: [submit] });
}

export function hideSheet(post, onChange) {
  const status = el("div");
  const ok = button("btn danger", "确认下架", async () => {
    await busy(ok, async () => {
      try { await write(() => { post.status = "hidden"; }); handle.close(); toast("已下架"); onChange?.(); }
      catch (error) { status.replaceChildren(el("p", "err", failText(error, "下架"))); }
    });
  });
  const handle = sheet({ title: "管理员下架", body: el("div", null, el("p", "confirm-text", "下架会清空正文和图片，作者和所有成员都看不到，不能恢复。"),
    el("p", "sheet-note", "直接下架不记录原因。需要留下处理理由时，请从举报处理里下架。"), gapTag("G04", "直接下架没有原因字段"), status), foot: [ok] });
}

// 范围选择：全部可见 / 仅企业公开 / 我加入的群组。管理员未加入的群组只列出，不能查看内容。
export function scopeSheet(current, onPick) {
  const list = el("div");
  const add = (value, label, note, disabled) => {
    const node = button("opt", [icon(value === "all" ? "list" : value === "org" ? "building" : "people"), el("span", null, label, note ? el("small", null, note) : null)],
      () => { handle.close(); onPick(value); }, { role: "menuitemradio", "aria-checked": String(current === value) });
    if (disabled) node.disabled = true;
    list.append(node);
  };
  add("all", "全部可见", "企业公开观点 + 你所在群组的观点");
  add("org", "仅企业公开", "全体同事可见的观点");
  for (const group of myGroups().filter((g) => !g.archived_at)) {
    const member = joined(group);
    add(group.id, group.name, member ? "仅组内成员可见" : "你未加入，看不到组内观点（管理员可在群组管理里加入）", !member);
  }
  list.append(button("opt", [icon("sliders"), el("span", null, "管理我的群组")], () => { handle.close(); go("/plaza/groups"); }));
  const handle = sheet({ title: "查看范围", body: list });
}
export function scopeTitle(scope) {
  if (scope === "all") return "全部可见";
  if (scope === "org") return "仅企业公开";
  return groupById(scope)?.name || "全部可见";
}
export function inScope(post, scope) {
  if (!canSee(post) || post.status) return false;
  if (scope === "all") return true;
  if (scope === "org") return !post.group;
  return post.group === scope;
}

export function viewImage(src) {
  const dialog = el("dialog", "viewer");
  const img = el("img");
  img.src = src; img.alt = "观点配图";
  dialog.append(el("div", "viewer-stage", img), button("icon-btn v-close", icon("close"), () => dialog.close(), { "aria-label": "关闭" }));
  dialog.addEventListener("close", () => dialog.remove());
  dialog.addEventListener("click", (event) => { if (event.target.closest(".viewer-stage")) dialog.close(); });
  document.body.append(dialog);
  dialog.showModal();
}

export function visiblePosts(scope) {
  return posts.filter((post) => !post.status && inScope(post, scope)).sort((a, b) => b.at - a.at);
}
export { ApiError };
