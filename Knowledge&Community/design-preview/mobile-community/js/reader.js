// 信息广场与阅读页：结构与正式版 web/mobile/feed.mjs、article.mjs 一致；阅读页新增收藏、本篇记录、选中菜单、文章讨论、相关观点。
import { age, avatar, banner, busy, button, dayKey, dayLabel, el, failText, go, icon, mast, platformBadge, platforms, read, sampleTag, sheet, skeleton, stateBlock, toast, topbar, when, back, clock, write } from "./core.js";
import { articleComments, articleSource, articles, bookmarks, canSee, feed, flashes, groupById, highlights, joined, myGroups, notes, posts, quoteOf, session } from "./data.js";
import { opItem } from "./opinion.js";
import { bookmarkOf, folderSheet, highlightSheet, noteEditor } from "./knowledge.js";
import { composerBar, threadView } from "./plaza.js";

// ── 信息广场（还原正式页面） ──
export function feedPage(page) {
  let channel = "";
  const bar = el("nav", "channels bar");
  bar.setAttribute("aria-label", "按来源平台筛选");
  const body = el("div", "feed");
  page.append(mast(sampleTag()), bar, body);
  function paintTabs() {
    bar.replaceChildren(...[["", "全部"], ...platforms].map(([value, label]) => button("channel", label, () => { if (channel === value) return load(); channel = value; paintTabs(); load(); }, { "aria-pressed": String(channel === value) })));
  }
  async function load() {
    body.replaceChildren(skeleton(5));
    try {
      const list = await read(() => feed.map((id) => articles[id]).filter((a) => !channel || a.platform === channel), { main: true });
      body.replaceChildren();
      if (!list.length) { body.append(stateBlock({ title: "这个来源暂时没有内容", action: "查看全部", onAction: () => { channel = ""; paintTabs(); load(); } })); return; }
      let day = null;
      for (const a of list) {
        if (dayKey(a.publishedAt) !== day) { day = dayKey(a.publishedAt); const label = dayLabel(a.publishedAt); body.append(el("h2", "day", label.name, el("small", null, label.sub))); }
        body.append(feedItem(a));
      }
      body.append(el("div", "more", "示例数据只准备了最近两天的内容"));
    } catch (error) { body.replaceChildren(stateBlock({ tone: "error", title: "信息流没有加载出来", action: "重试", onAction: load })); }
  }
  paintTabs();
  load();
  return { reselect: () => (window.scrollY > 10 ? window.scrollTo({ top: 0, behavior: "smooth" }) : load()) };
}
export function feedItem(a) {
  const source = articleSource(a);
  const row = button(`item${a.cover ? " has-cover" : ""}`, null, () => go(`/a/${a.id}`));
  row.append(el("div", "byline", platformBadge(a.platform), el("b", null, source.name), el("span", "dot", "·"), el("span", null, platforms.get(a.platform)), el("time", null, clock(a.publishedAt))));
  const words = el("div", "item-text", el("h3", null, a.title || a.preview));
  if (a.title) words.append(el("p", null, a.preview));
  words.append(el("div", "item-meta", el("time", "item-age", age(a.publishedAt)), a.video ? el("span", null, "视频") : null, el("span", null, `约 ${a.minutes} 分钟`)));
  const main = el("div", "item-main", words);
  if (a.cover) { const img = el("img"); img.src = a.cover; img.alt = "示例封面"; main.append(el("span", "thumb", img, a.video ? el("span", "badge play", icon("play")) : null)); }
  row.append(main);
  return row;
}

export function flashPage(page) {
  const bar = el("nav", "channels bar", button("channel", "全部", null, { "aria-pressed": "true" }), button("channel", "财联社"), button("channel", "金十数据"));
  const body = el("div");
  page.append(mast(sampleTag()), bar, banner("info", "财经电报不在本次设计范围，这里只用于检查底栏导航和主题切换。"), body);
  for (const f of flashes) body.append(el("div", "log", el("small", null, `${clock(f.at)} · ${f.src}`), el("p", null, f.text)));
}

// ── 阅读页 ──
export function readerPage(page, { params, query }) {
  page.classList.add("reader");
  const article = articles[params.id];
  const source = article && articleSource(article);
  const version = Number(query.get("v") || article?.version || 1);
  const who = el("div", "who");
  const progress = el("i", "progress");
  const mark = button("icon-btn", icon("bookmark"), () => toggleBookmark(), { "aria-label": "收藏" });
  const recCount = el("span", "count");
  const records = button("icon-btn", [icon("highlighter"), recCount], () => openRecords(), { "aria-label": "本篇划线与笔记" });
  const aa = button("icon-btn", el("span", null, "Aa"), () => { pop.hidden = !pop.hidden; }, { "aria-label": "阅读设置" });
  aa.firstChild.style.cssText = "font:600 16px/1 var(--sans)";
  const top = el("header", "topbar", button("icon-btn", icon("back"), () => back("/"), { "aria-label": "返回" }), who, mark, records, aa, progress);
  const pop = readingPanel();
  const body = el("div");
  const listen = button("fab", "听", () => toast("收听沿用现有播放器，本次不改动"), { "aria-label": "听这篇文章" });
  const original = button("fab", "原", () => toast("打开原文链接（示例）"), { "aria-label": "打开原文" });
  const talkCount = el("span", "n");
  const talk = button("fab", ["评", talkCount], () => openDiscussion("comments"), { "aria-label": "文章讨论与相关观点" });
  const fabs = el("div", "fab-bar", listen, original, talk);
  page.append(top, pop, body, fabs);
  let prose, selBar = null, selTimer, lastY = 0;
  const relink = query.get("relink") && highlights.find((h) => h.id === query.get("relink"));

  async function load() {
    body.replaceChildren(skeleton(6));
    try {
      await read(() => { if (!article) throw Object.assign(new Error("不存在"), { status: 404 }); if (article.canRead === false) throw Object.assign(new Error("无阅读权限"), { status: 403 }); return article; }, { main: true });
      render();
    } catch (error) {
      // 读不到正文时，收藏、划线、阅读设置和听 / 原 / 评都没有意义，一并收起。
      fabs.hidden = true; for (const b of [mark, records, aa]) b.hidden = true;
      body.replaceChildren(error.status === 403 ? stateBlock({ tone: "denied", title: "你没有这篇文章的阅读权限", text: "这篇文章来自需要单独开通阅读的来源。同事分享的获准摘录仍能在企业广场看到；需要阅读全文请联系企业管理员。" })
        : error.status === 404 ? stateBlock({ tone: "denied", title: "文章不存在或已下线" }) : stateBlock({ tone: "error", title: "文章没有加载出来", action: "重试", onAction: load }));
    }
  }
  function render() {
    who.replaceChildren(platformBadge(article.platform), el("span", null, source.name));
    const box = el("article", "article");
    const h1 = el("h1", article.title.length > 48 ? "long" : null, article.title || article.preview);
    const by = el("div", "byline", platformBadge(article.platform), el("b", null, source.name), el("span", "dot", "·"), el("span", null, platforms.get(article.platform)), el("time", null, `${when(article.publishedAt)}`));
    box.append(h1, by, el("div", "read-facts", el("span", null, `约 ${article.minutes} 分钟`), el("span", null, `第 ${version} 版`), sampleTag()));
    if (version < article.version) box.append(banner("warn", `你在看第 ${version} 版（同事引用时的版本），最新是第 ${article.version} 版。`, { label: "读最新版", run: () => go(`/a/${article.id}`) }));
    if (relink) box.append(banner("warn", `为划线选择新位置：在正文中选中对应文字，再点「关联到这里」。原划线：「${quoteOf(relink)}」`));
    box.append(button("ai-entry", [el("i", "spark", icon("spark")), el("span", null, el("b", null, "AI 摘要"), el("small", null, "沿用现有摘要，不在本次改动范围")), icon("chevronRight")], () => toast("AI 摘要沿用现有实现")));
    prose = el("div", "prose");
    paintProse();
    box.append(prose, el("div", "end", "完"));
    const related = posts.filter((p) => p.article === article.id && canSee(p) && !p.status);
    if (related.length) {
      const sec = el("section", "related", el("h2", "sec-h", "企业广场里的相关观点", el("small", null, `${related.length} 条`), button("link", ["全部", icon("chevronRight")], () => openDiscussion("related"))));
      related.slice(0, 2).forEach((p) => sec.append(opItem(p)));
      box.append(sec);
    }
    box.append(el("p", "source-line", `${source.name} · 第 ${version} 版`));
    body.replaceChildren(box);
    paintTop();
    const target = query.get("hl");
    if (target) setTimeout(() => focusMark(target), 120);
    if (query.get("resume")) setTimeout(() => { window.scrollTo({ top: (document.documentElement.scrollHeight - innerHeight) * 0.55 }); toast("已回到上次读到的位置"); }, 120);
    else if (!target) window.scrollTo(0, 0);
  }
  function paintProse() {
    prose.replaceChildren();
    const mine = highlights.filter((h) => h.article === article.id && h.status === "resolved");
    for (const [pid, text] of article.body) {
      if (pid === "h2") { prose.append(el("h2", null, text)); continue; }
      const p = el("p");
      p.dataset.pid = pid;
      const hits = [];
      for (const h of mine) for (const [rp, rt] of h.ranges) { const at = rp === pid ? text.indexOf(rt) : -1; if (at >= 0) hits.push({ at, end: at + rt.length, h }); }
      hits.sort((a, b) => a.at - b.at);
      let from = 0;
      for (const hit of hits) {
        if (hit.at < from) continue;
        p.append(text.slice(from, hit.at));
        const m = el("mark", `hl c-${hit.h.color}${notes.some((n) => n.highlight === hit.h.id) ? " noted" : ""}`, text.slice(hit.at, hit.end));
        m.dataset.h = hit.h.id;
        m.tabIndex = 0;
        m.setAttribute("role", "button");
        m.setAttribute("aria-label", `我的划线：${text.slice(hit.at, hit.end)}`);
        p.append(m);
        from = hit.end;
      }
      p.append(text.slice(from));
      prose.append(p);
    }
  }
  function paintTop() {
    const saved = !!bookmarkOf(article.id);
    mark.setAttribute("aria-pressed", String(saved));
    mark.setAttribute("aria-label", saved ? "已收藏，点按移动收藏夹" : "收藏");
    const count = highlights.filter((h) => h.article === article.id).length;
    const broken = highlights.some((h) => h.article === article.id && h.status === "missing");
    recCount.textContent = String(count);
    recCount.hidden = !count;
    recCount.classList.toggle("dot", false);
    records.setAttribute("aria-label", `本篇划线 ${count} 条${broken ? "，有划线需要重新关联" : ""}`);
    talkCount.textContent = String(articleComments.filter((c) => c.article === article.id).length || "");
    talkCount.hidden = !talkCount.textContent;
  }
  function focusMark(id) {
    const m = prose.querySelector(`mark[data-h="${id}"]`);
    if (!m) { toast("这条划线在当前版本里找不到原位置"); return; }
    m.scrollIntoView({ block: "center" });
    for (const node of prose.querySelectorAll(`mark[data-h="${id}"]`)) { node.classList.remove("focus"); void node.offsetWidth; node.classList.add("focus"); }
  }
  async function toggleBookmark() {
    if (bookmarkOf(article.id)) return folderSheet(article.id, { onChange: paintTop });
    try { await write(() => { bookmarks.unshift({ article: article.id, folder: null, at: Date.now() }); }, { delay: 260 }); paintTop(); toast("已收藏到「未分类」", { label: "选收藏夹", run: () => folderSheet(article.id, { onChange: paintTop }) }); }
    catch (error) { toast(failText(error, "收藏")); }
  }

  // 选中文字：底部菜单代替浮动气泡，避开系统的复制 / 查询气泡；出现时收起听 / 原 / 评。
  function onSelection() {
    clearTimeout(selTimer);
    selTimer = setTimeout(() => {
      const sel = getSelection();
      if (!prose || !sel.rangeCount || sel.isCollapsed || !prose.contains(sel.getRangeAt(0).commonAncestorContainer)) { hideBar(); return; }
      showBar(sel.getRangeAt(0));
    }, 140);
  }
  function rangesOf(range) {
    const out = [];
    for (const p of prose.querySelectorAll("p[data-pid]")) {
      if (!range.intersectsNode(p)) continue;
      const r = document.createRange();
      r.selectNodeContents(p);
      if (range.compareBoundaryPoints(Range.START_TO_START, r) > 0) r.setStart(range.startContainer, range.startOffset);
      if (range.compareBoundaryPoints(Range.END_TO_END, r) < 0) r.setEnd(range.endContainer, range.endOffset);
      const text = r.toString();
      if (text.trim()) out.push([p.dataset.pid, text]);
    }
    return out;
  }
  function showBar(range) {
    const ranges = rangesOf(range);
    if (!ranges.length) return hideBar();
    const text = ranges.map(([, t]) => t).join("");
    hideBar(true);
    fabs.classList.add("tucked");
    selBar = el("div", "sel-bar");
    selBar.setAttribute("role", "toolbar");
    selBar.setAttribute("aria-label", "选中文字");
    const tooLong = text.length > 20000 || ranges.length > 100;
    if (relink) {
      selBar.append(el("div", "sel-acts", button("sel-act public", [icon("link"), "关联到这里", el("small", null, "替换原位置")], async () => {
        try { await write(() => { relink.ranges = ranges; relink.status = "resolved"; }); clear(); toast("已重新关联"); go(`/a/${article.id}?hl=${relink.id}`); } catch (error) { toast(failText(error, "关联")); }
      }), el("span"), el("span"), button("icon-btn", icon("close"), clear, { "aria-label": "取消选择" })));
      document.body.append(selBar);
      reveal(range);
      return;
    }
    const colorsRow = el("div", "sel-colors");
    for (const key of ["yellow", "green", "blue", "pink"]) colorsRow.append(button(`swatch c-${key}`, el("i"), () => create(key, ranges), { "aria-label": `用${{ yellow: "黄", green: "绿", blue: "蓝", pink: "粉" }[key]}色划线` }));
    colorsRow.append(el("small", null, "点颜色即划线 · 仅自己可见"));
    const quoteOk = source.allow && text.length <= source.max;
    const insight = button("sel-act public", [icon("comment"), "见解", el("small", null, "文章讨论")], () => {
      if (!source.allow) { selBar.querySelector(".banner")?.remove(); selBar.append(banner("warn", `「${source.name}」暂未开通引用（${source.basis}）。可以划线或写笔记，不能公开这段原文。`)); return; }
      if (text.length > source.max) { selBar.querySelector(".banner")?.remove(); selBar.append(banner("warn", `选了 ${text.length} 字，该来源每次最多引用 ${source.max} 字，请缩短选择。`)); return; }
      const picked = text.trim();
      clear();
      insightSheet(picked);
    }, quoteOk ? {} : { "aria-disabled": "true" });
    selBar.append(colorsRow, el("div", "sel-acts",
      button("sel-act", [icon("note"), "笔记", el("small", null, "仅自己")], () => create("yellow", ranges, true)),
      insight,
      button("sel-act", [icon("copy"), "复制", el("small", null, "带出处")], async () => { try { await navigator.clipboard.writeText(`${text}\n——${source.name}《${article.title}》`); toast("已复制，含出处"); } catch { toast("复制失败，请用系统菜单复制"); } clear(); }),
      button("icon-btn", icon("close"), clear, { "aria-label": "取消选择" })));
    if (tooLong) selBar.append(banner("warn", "选中的内容过长（超过 100 段或 2 万字），请缩短后再划线。"));
    document.body.append(selBar);
    reveal(range);
  }
  function hideBar(keepFabs) { selBar?.remove(); selBar = null; if (!keepFabs) fabs.classList.remove("tucked"); }
  function clear() { getSelection().removeAllRanges(); hideBar(); }
  // 选择条固定在底部；选区下沿落在条后面时，把正文向上滚开，留 12px 空隙。
  function reveal(range) {
    requestAnimationFrame(() => {
      if (!selBar) return;
      const r = range.getBoundingClientRect();
      // 按选择条的最终位置计算（它有 220ms 上滑动画，此刻的 rect 还没到位）。
      const limit = innerHeight - parseFloat(getComputedStyle(selBar).bottom) - selBar.offsetHeight - 12;
      if (r.bottom > limit) window.scrollBy({ top: r.bottom - limit, behavior: "smooth" });
    });
  }

  async function create(color, ranges, withNote = false) {
    const h = { id: "h" + Date.now(), article: article.id, color, at: Date.now(), ranges, status: "resolved" };
    try {
      await write(() => highlights.push(h), { delay: 260 });
      clear(); paintProse(); paintTop();
      if (withNote) noteEditor(h, { onSave: () => { paintProse(); } });
      else toast("已划线 · 仅自己可见", { label: "笔记或分享", run: () => highlightSheet(h, { inReader: true, onChange: () => { paintProse(); paintTop(); } }) });
    } catch (error) { toast(failText(error, "划线")); }
  }

  function openRecords() {
    let tab = "hl";
    const box = el("div");
    const paint = () => {
      const mine = highlights.filter((h) => h.article === article.id);
      const ns = notes.filter((n) => n.article === article.id);
      box.replaceChildren(el("div", "seg", button(null, `划线 ${mine.length}`, () => { tab = "hl"; paint(); }, { "aria-pressed": String(tab === "hl") }), button(null, `笔记 ${ns.length}`, () => { tab = "note"; paint(); }, { "aria-pressed": String(tab === "note") })));
      box.firstChild.style.margin = "2px 0 6px";
      if (tab === "hl") {
        if (!mine.length) box.append(el("p", "end-note", "还没有划线。选中正文里的文字，点一个颜色就能划线。"));
        const broken = mine.filter((h) => h.status === "missing");
        if (broken.length) box.append(banner("warn", `${broken.length} 条划线的原文已更新，需要重新关联。`));
        for (const h of mine) {
          const item = button("hl-item", [el("q", null, el("span", `hl-inline c-${h.color}`, quoteOf(h))), el("div", "hl-meta", el("span", null, when(h.at)), h.status === "missing" ? el("span", "flag-warn", icon("alert"), "需重新关联") : null)],
            () => { handle.close(); if (h.status === "missing") highlightSheet(h, { inReader: true, onChange: () => { paintProse(); paintTop(); } }); else focusMark(h.id); });
          item.style.paddingInline = "0";
          box.append(item);
        }
      } else {
        if (!ns.length) box.append(el("p", "end-note", "还没有笔记。选中文字后点「笔记」。"));
        for (const n of ns) { const h = highlights.find((x) => x.id === n.highlight); const item = button("note-item", [el("p", null, n.body), h ? el("q", null, quoteOf(h)) : null, el("small", null, when(n.at))], () => { handle.close(); if (h) focusMark(h.id); }); item.style.paddingInline = "0"; box.append(item); }
      }
      box.append(el("p", "sheet-note", "划线和笔记只有你自己能看到。全部记录在「我的 · 划线 / 笔记」。"));
    };
    paint();
    const handle = sheet({ title: "本篇记录", body: box });
  }

  // 选句见解：公开的文章评论，带原文片段；只有能阅读本文的同事（或所选群组里能阅读本文的成员）看得到。
  function insightSheet(text) {
    let audience = "org", mode = "edit", previewAt = 0;
    const ta = el("textarea", "input");
    ta.placeholder = "写下你对这段话的见解"; ta.maxLength = 5000; ta.rows = 4;
    ta.setAttribute("aria-label", "见解正文");
    const counter = el("span", "counter", "0 / 5000");
    const aud = button("aud-row", null, () => pickAudience());
    const status = el("div");
    const quote = el("div", "cite", el("span", "cite-quote", text), el("span", "cite-src", platformBadge(article.platform), el("span", null, `${source.name} · 第 ${version} 版`)));
    const body = el("div", "insight");
    const next = button("btn primary", "预览", () => (mode === "edit" ? toPreview() : publish()), { disabled: "" });
    const backBtn = button("btn ghost", "取消", () => { if (mode === "edit") handle.close(); else { mode = "edit"; paint(); } });
    const handle = sheet({ title: "写见解", body, foot: [backBtn, next], label: "写见解" });
    ta.addEventListener("input", () => { counter.textContent = `${ta.value.length} / 5000`; next.disabled = !ta.value.trim(); });
    paint();
    setTimeout(() => ta.focus(), 120);
    function audText() { const g = audience !== "org" && groupById(audience); return g ? [`「${g.name}」里能阅读本文的成员`, "people"] : ["能阅读本文的同事", "building"]; }
    function paint() {
      const [label, ic] = audText();
      aud.replaceChildren(icon(ic), el("span", null, "发到 ", el("b", null, "文章讨论")), el("span", "hint", ` · ${label}可见`), icon("chevronRight", "chev"));
      if (mode === "edit") {
        body.replaceChildren(aud, quote, ta, el("div", "c-tools", el("span", "hint", "不进入企业广场。想发到广场，先划线，再从划线分享。"), counter), status);
        backBtn.textContent = "取消"; next.textContent = "预览"; next.disabled = !ta.value.trim();
      } else {
        const me = session.me;
        body.replaceChildren(banner("info", "这是同事在文章讨论里看到的样子。预览 5 分钟内有效。"),
          el("div", "pv-frame", el("div", "cmt", avatar(me, "sm"), el("div", "cmt-main", el("div", "cmt-by", el("b", null, me.name), el("time", null, "刚刚")), el("q", "cmt-quote", text), el("p", "cmt-text", ta.value.trim())))),
          el("dl", "pv-meta", el("div", null, el("dt", null, "发到"), el("dd", null, "这篇文章的讨论，不进入企业广场")), el("div", null, el("dt", null, "谁能看到"), el("dd", null, audText()[0])), el("div", null, el("dt", null, "引用版本"), el("dd", null, `原文第 ${version} 版，原文更新后仍显示这一版`))), status);
        backBtn.textContent = "返回修改"; next.textContent = "确认发布"; next.disabled = false;
      }
    }
    async function toPreview() {
      await busy(next, async () => {
        try { await write(() => true, { delay: 320 }); previewAt = Date.now(); mode = "preview"; status.replaceChildren(); paint(); }
        catch (error) { status.replaceChildren(banner("danger", failText(error, "生成预览"), { label: "重试", run: toPreview })); }
      }, "生成预览…");
    }
    async function publish() {
      if (Date.now() - previewAt > 5 * 60e3) { status.replaceChildren(banner("warn", "预览已过期，请返回修改后重新预览。")); return; }
      await busy(next, async () => {
        try {
          await write(() => { articleComments.push({ id: "ac" + Date.now(), article: article.id, author: session.me.id, at: Date.now(), kind: "selection", quote: text, body: ta.value.trim(), group: audience === "org" ? null : audience, likes: 0 }); });
          handle.close(); paintTop();
          toast("见解已发到文章讨论", { label: "查看", run: () => openDiscussion("comments") });
        } catch (error) { status.replaceChildren(banner("danger", failText(error, "发布") + "，内容已保留。", { label: "重试", run: publish })); }
      }, "发布中…");
    }
    function pickAudience() {
      const list = el("div");
      const add = (value, label, note, ic) => list.append(button("opt", [icon(ic), el("span", null, label, el("small", null, note))], () => { audience = value; pick.close(); paint(); }, { role: "menuitemradio", "aria-checked": String(audience === value) }));
      add("org", "能阅读本文的同事", "企业内部，有这篇文章阅读权限的同事", "building");
      for (const g of myGroups()) add(g.id, g.name, "只给组内有本文阅读权限的成员", "people");
      const pick = sheet({ title: "谁能看到这条见解", body: list });
    }
  }

  function openDiscussion(start) {
    let tab = start;
    const content = el("div");
    const foot = el("div");
    const own = articleComments.filter((c) => c.article === article.id && (!c.group || joined(groupById(c.group))));
    const related = posts.filter((p) => p.article === article.id && canSee(p) && !p.status);
    const seg = el("div", "seg");
    seg.style.marginBottom = "4px";
    let composer;
    const paint = () => {
      seg.replaceChildren(button(null, `文章评论 ${own.length}`, () => { tab = "comments"; paint(); }, { "aria-pressed": String(tab === "comments") }), button(null, `相关观点 ${related.length}`, () => { tab = "related"; paint(); }, { "aria-pressed": String(tab === "related") }));
      if (tab === "comments") {
        composer = composerBar({ audience: "评论只在这篇文章下，能阅读本文的同事可见", placeholder: "评论这篇文章…", onSend: async (text, target) => { const c = await write(() => { const item = { id: "ac" + Date.now(), article: article.id, author: session.me.id, parent: target?.id, at: Date.now(), body: text, likes: 0 }; articleComments.push(item); own.push(item); return item; }); paint(); paintTop(); content.querySelector(`[data-id="${c.id}"]`)?.classList.add("flash"); } });
        composer.bar.style.cssText = "position:static;padding:0;border:0;background:none;backdrop-filter:none;flex:1";
        const t = threadView(own, { onReply: (c) => composer.setTarget(c), emptyText: "还没有评论。" });
        t.style.padding = "0";
        content.replaceChildren(banner("info", "文章评论只挂在这篇文章下，不会出现在企业广场。", { label: "改为转发", run: forwardArticle }), t);
        content.firstChild.style.margin = "6px 0 4px";
        foot.replaceChildren(composer.bar);
      } else {
        const list = el("div");
        related.forEach((p) => { const node = opItem(p); node.style.paddingInline = "0"; list.append(node); });
        content.replaceChildren(related.length ? list : el("p", "end-note", "企业广场里还没有引用这篇文章的观点。"));
        const forward = button("btn primary", [icon("forward"), "转发到企业广场"], forwardArticle);
        foot.replaceChildren(forward);
        foot.firstChild.style.flex = "1";
      }
    };
    function forwardArticle() {
      if (!source.allow) { toast(`「${source.name}」暂未开通引用（${source.basis}），可以请管理员按来源开通`); return; }
      handle.close(); go(`/plaza/compose?quote=article:${article.id}`);
    }
    paint();
    const handle = sheet({ title: "文章讨论", body: el("div", null, seg, content), foot: [foot] });
    foot.style.cssText = "display:flex;flex:1";
  }

  const onScroll = () => {
    if (page.hidden) return;
    const y = window.scrollY;
    page.classList.toggle("scrolled", y > 80);
    progress.style.width = Math.min(100, (y / Math.max(1, document.documentElement.scrollHeight - innerHeight)) * 100) + "%";
    if (!selBar) { if (y > lastY + 6 && y > 200) fabs.classList.add("tucked"); else if (y < lastY - 6) fabs.classList.remove("tucked"); }
    lastY = y;
  };
  prose = null;
  document.addEventListener("selectionchange", onSelection);
  window.addEventListener("scroll", onScroll, { passive: true });
  page.addEventListener("click", (event) => {
    const m = event.target.closest("mark.hl");
    if (m && getSelection().isCollapsed) highlightSheet(highlights.find((h) => h.id === m.dataset.h), { inReader: true, onChange: () => { paintProse(); paintTop(); } });
    if (!event.target.closest(".aa-pop, .topbar")) pop.hidden = true;
  });
  page.addEventListener("keydown", (event) => { const m = event.target.closest?.("mark.hl"); if (m && event.key === "Enter") m.click(); });
  load();
  return { onLeave() { document.removeEventListener("selectionchange", onSelection); window.removeEventListener("scroll", onScroll); hideBar(); } };
}

function readingPanel() {
  const root = document.documentElement;
  const panel = el("div", "aa-pop");
  panel.hidden = true;
  const seg = (options, current, onPick) => {
    const node = el("div", "seg");
    for (const [value, label] of options) node.append(button(null, label, (e) => { for (const b of node.children) b.setAttribute("aria-pressed", String(b === e.currentTarget)); onPick(value); }, { "aria-pressed": String(value === current) }));
    return node;
  };
  panel.append(el("h4", null, "字号"), seg([["0", "小"], ["1", "标准"], ["2", "大"]], root.dataset.readingSize || "1", (v) => { root.dataset.readingSize = v; }),
    el("h4", null, "主题"), seg([["light", "浅色"], ["dark", "暗灰"]], root.dataset.theme || "light", (v) => document.dispatchEvent(new CustomEvent("theme-change", { detail: v }))));
  return panel;
}
