// 内容与社区页面：阅读列表、文章阅读（划线复现、见解、转发）、我的划线、广场、Tang-Bot 入口。
// 划线按中台 021 的定位规则保存：版本 + 段落 ID + 码点区间 + 前后文；跨段选区按段拆开保存。
import { articles, articleBody, seededHighlights, otherHighlights, posts as seedPosts, platforms, botThreads } from "./data.js";
import { esc, icon, toast, sampleToast, store, pfIcon } from "./ui.js";

const HL_KEY = "lk.pc.highlights.v1";
const POST_KEY = "lk.pc.posts.v1";
const cp = (s) => Array.from(s);
const pfName = Object.fromEntries(platforms.map((p) => [p.id, p.name]));
const cs = { current: null, editing: null, pending: null, plazaSel: "post1", plazaTab: "new", hlFilter: "all", readChecked: new Set(), readPf: "all", botContext: [], botMessages: [], liked: {} };

/* 划线数据：首次打开时把第 2 版的划线定位到第 3 版，模拟 POST /v1/contents/{id}/anchors/resolve */
function loadHighlights() {
  let list = store.get(HL_KEY, null);
  if (list) return list;
  list = seededHighlights.map((h) => {
    if (h.status === "missing") return { ...h, version: null };
    const block = articleBody.blocks.find((b) => b.id === h.paragraph);
    const chars = cp(block.text);
    const at = cp(block.text.slice(0, block.text.indexOf(h.text))).length;
    return { ...h, version: articleBody.version, start: at, end: at + cp(h.text).length, prefix: chars.slice(Math.max(0, at - 24), at).join(""), suffix: chars.slice(at + cp(h.text).length, at + cp(h.text).length + 24).join("") };
  });
  store.set(HL_KEY, list);
  return list;
}
let highlights = loadHighlights();
const saveHighlights = () => store.set(HL_KEY, highlights);
const userPosts = () => store.get(POST_KEY, []);
const allPosts = () => [...userPosts(), ...seedPosts];

export function community(page, arg, params, view) {
  hideSelbar();
  ({ reading: readingList, read: () => reader(arg || "a1", params), highlights: highlightsPage, plaza: plazaPage, bot: botPage }[page] || readingList)(view, params);
}

/* 阅读列表 */
function readingList(view) {
  view.className = "view";
  const list = articles.filter((a) => cs.readPf === "all" || a.platform === cs.readPf);
  const n = cs.readChecked.size;
  const count = (id) => (id === "a1" ? highlights.length : otherHighlights.filter((h) => h.articleId === id).length);
  const body = (a) => (a.chars ? `${a.chars.toLocaleString()} 字` : a.images ? `${a.images} 张图` : "视频");
  const status = { ready: ["可读", ""], partial: ["部分媒体不可读", "warn"], unavailable: ["只有引用", "off"] };
  view.innerHTML = `<section class="pane">
    <div class="head"><div><h1>阅读</h1><p class="sub">今天入库的文章，按发布时间排列。勾选两篇以上可以交给 Tang-Bot 对比分析。示例数据。</p></div></div>
    <div class="chips" style="margin-bottom:12px" role="group" aria-label="平台">${[["all", "全部"], ...platforms.filter((p) => !p.planned).map((p) => [p.id, p.name])].map(([id, l]) => `<button class="chip" data-rpf="${id}" aria-pressed="${cs.readPf === id}">${l}</button>`).join("")}</div>
    <div class="table-wrap"><table class="grid t-reading"><thead><tr><th style="width:36px"></th><th>标题</th><th>时间</th><th>正文</th><th>状态</th><th>AI 摘要</th><th class="num">我的划线</th></tr></thead>
    <tbody>${list.map((a) => `<tr class="article-row" data-read="${a.id}" tabindex="0"><td><input type="checkbox" data-rc="${a.id}" aria-label="选择${esc(a.title)}" ${cs.readChecked.has(a.id) ? "checked" : ""}></td>
      <td class="main wrap"><span>${esc(a.title)}</span><small class="pf-line">${pfIcon(a.platform, { size: "xs" })}${esc(a.source)} · ${pfName[a.platform]}</small></td><td>${a.time}</td><td>${body(a)}</td>
      <td><span class="state ${status[a.status][1]}">${status[a.status][0]}</span></td><td>${a.summary ? '<span class="tag ai">已生成</span>' : '<span class="sample">未生成</span>'}</td><td class="num">${count(a.id) || ""}</td></tr>`).join("")}</tbody></table></div>
    ${n ? `<div class="bulk"><b>已选 ${n} 篇</b>${n < 2 ? '<span style="opacity:.7">请选择至少两篇文章</span>' : ""}<button class="btn ghost" data-rclear>取消选择</button><button class="btn primary" data-tobot ${n < 2 ? "disabled" : ""}>${icon("bot")}交给 Tang-Bot 对比分析</button></div>` : ""}
  </section>`;
  view.querySelectorAll("[data-rpf]").forEach((b) => (b.onclick = () => { cs.readPf = b.dataset.rpf; readingList(view); }));
  view.querySelectorAll("[data-read]").forEach((tr) => { const open = (e) => { if (!e.target.closest("input")) location.hash = `#/read/${tr.dataset.read}`; }; tr.onclick = open; tr.onkeydown = (e) => e.key === "Enter" && open(e); });
  view.querySelectorAll("[data-rc]").forEach((c) => (c.onchange = () => { c.checked ? cs.readChecked.add(c.dataset.rc) : cs.readChecked.delete(c.dataset.rc); readingList(view); }));
  view.querySelector("[data-rclear]")?.addEventListener("click", () => { cs.readChecked.clear(); readingList(view); });
  view.querySelector("[data-tobot]")?.addEventListener("click", () => {
    cs.botContext = [...cs.readChecked].map((id) => ({ kind: "文章", text: articles.find((a) => a.id === id).title }));
    cs.readChecked.clear(); location.hash = "#/bot";
  });
}

/* 文章阅读 */
function proseHtml() {
  return articleBody.blocks.map((b) => {
    const chars = cp(b.text);
    const marks = highlights.filter((h) => h.paragraph === b.id && h.status !== "missing").sort((x, y) => x.start - y.start);
    const cuts = [...new Set([0, chars.length, ...marks.flatMap((h) => [h.start, h.end])])].sort((x, y) => x - y);
    let html = "";
    for (let i = 0; i < cuts.length - 1; i += 1) {
      const [a, z] = [cuts[i], cuts[i + 1]];
      const text = esc(chars.slice(a, z).join(""));
      const hit = marks.find((h) => h.start <= a && h.end >= z);
      html += hit ? `<mark class="hl${hit.note ? " noted" : ""}" data-hl="${hit.id}">${text}</mark>` : text;
    }
    return b.style === "heading" ? `<h2 data-pid="${b.id}">${html}</h2>` : `<p data-pid="${b.id}" class="${b.style === "quote" ? "quote" : ""}">${html}</p>`;
  }).join("");
}
function hlCard(h, { withArticle = false } = {}) {
  const missing = h.status === "missing";
  const statusTag = { moved: '<span class="tag ok">已随改版找到新位置</span>', missing: '<span class="tag warn">找不到原位置</span>', resolved: "", new: "" }[h.status] || "";
  const editing = cs.editing === h.id;
  return `<div class="hl-card${missing ? " missing" : ""}" data-card="${h.id}" aria-current="${cs.current === h.id}">
    ${withArticle ? `<a class="sample" href="#/read/${h.articleId}">${esc(h.articleTitle || articleBody.blocks && "降准落地之后：银行间流动性的三个观察")}</a>` : ""}
    <q>${esc(h.text)}</q>
    ${missing ? `<p class="note-text">第 ${articleBody.version} 版里找不到这段文字，原文第 ${h.originalVersion} 版的这一段已被删除。划线和见解仍然保留。</p>` : ""}
    ${editing ? `<textarea data-note="${h.id}" placeholder="写下你的见解，只有你自己能看到">${esc(h.note)}</textarea>
      <div class="edit-actions"><button class="btn small ghost" data-cancel>取消</button><button class="btn small primary" data-save="${h.id}" ${h.note ? "" : "disabled"}>保存见解</button></div>`
      : h.note ? `<p class="note-text">${esc(h.note)}</p>` : ""}
    <div class="row">${statusTag || `<span>${esc(h.createdAt)}</span>`}
      ${editing ? "" : `<button class="btn small ghost" data-edit="${h.id}">${icon("note")}${h.note ? "编辑" : "写见解"}</button>
      ${missing ? `<button class="btn small ghost" data-old="${h.id}">看第 ${h.originalVersion} 版</button>` : `<button class="btn small ghost" data-share="${h.id}">${icon("share")}转发</button>`}
      <button class="btn small ghost" data-del="${h.id}" aria-label="删除划线">${icon("trash")}</button>`}</div></div>`;
}
function reader(id, params, view = document.getElementById("view")) {
  view.className = "view";
  const meta = articles.find((a) => a.id === id) || articles[0];
  const full = meta.id === "a1";
  if (params?.get?.("h")) cs.current = params.get("h");
  const mine = full ? highlights : otherHighlights.filter((h) => h.articleId === meta.id);
  const placed = mine.filter((h) => h.status !== "missing");
  const lost = mine.filter((h) => h.status === "missing");
  const old = mine.filter((h) => h.originalVersion && h.originalVersion < meta.version);
  view.innerHTML = `<div class="reader">
    ${full ? outline(mine) : ""}
    <section class="pane" id="reading-pane"><article class="article">
      <div class="crumbs"><a href="#/reading">阅读</a>${icon("right")}<span>${esc(meta.source)}</span></div>
      <h1>${esc(meta.title)}</h1>
      <div class="byline"><span class="pf-line">${pfIcon(meta.platform, { size: "sm" })}${esc(meta.source)}</span><span>${pfName[meta.platform]}</span><span>${meta.time}</span><span>第 ${meta.version} 版</span>${meta.chars ? `<span>${meta.chars.toLocaleString()} 字</span>` : ""}
        <span style="margin-left:auto;display:flex;gap:8px"><button class="btn small" data-act-src>${icon("out")}原文</button><button class="btn small" data-share-article>${icon("share")}转发文章</button><button class="btn small ai" data-ask-article>${icon("bot")}问 Tang-Bot</button></span></div>
      ${full && old.length ? `<div class="version-note">${icon("version")}<span>这篇文章 12 月 14 日更新到第 ${meta.version} 版。你在第 2 版留下的 ${old.length} 处划线：${old.length - lost.length} 处已对上新位置，${lost.length} 处找不到原位置，列在右侧最下面。</span></div>` : ""}
      ${meta.summary ? `<div class="summary"><b>AI 摘要</b><p>${esc(full ? articleBody.summary : "作者从现金流、估值和股东回报三方面判断回购能否持续，认为回购占自由现金流比例过高会限制后续空间。")}</p></div>` : ""}
      ${full ? `<div class="prose" id="prose">${proseHtml()}</div>` : `<div class="empty"><b>原型只为一篇文章排了完整正文</b>打开<a href="#/read/a1">《降准落地之后》</a>试试划线、写见解和转发。</div>`}
    </article></section>
    <aside class="margin" aria-label="我的划线">
      <h3>我的划线 <small>${mine.length} 处 · 只有你可见</small></h3>
      ${placed.length ? placed.map((h) => hlCard(h)).join("") : '<p class="sample">选中正文里的文字就能划线</p>'}
      ${lost.length ? `<h3 style="margin-top:8px">找不到原位置 <small>${lost.length} 处</small></h3>${lost.map((h) => hlCard(h)).join("")}` : ""}
    </aside></div>`;
  bindReader(view, meta, full);
  if (cs.current) {
    const mark = view.querySelector(`mark[data-hl="${cs.current}"]`);
    const card = view.querySelector(`[data-card="${cs.current}"]`);
    mark?.scrollIntoView({ block: "center" }); mark?.classList.add("flash");
    card?.scrollIntoView({ block: "nearest" });
  }
  view.querySelector("textarea[data-note]")?.focus();
}
function outline(mine) {
  let section = { title: "导语", count: 0, id: "p1" };
  const sections = [section];
  for (const b of articleBody.blocks) {
    if (b.style === "heading") { section = { title: b.text, count: 0, id: b.id }; sections.push(section); }
    section.count += mine.filter((h) => h.paragraph === b.id && h.status !== "missing").length;
  }
  return `<nav class="outline" aria-label="文章目录"><h3>目录</h3>${sections.map((s) => `<a href="#" data-jump="${s.id}"><span>${esc(s.title)}</span>${s.count ? `<em>${s.count}</em>` : ""}</a>`).join("")}
    <p class="hint">数字是这一节里你的划线数</p></nav>`;
}
function bindReader(view, meta, full) {
  view.querySelectorAll("[data-jump]").forEach((a) => (a.onclick = (e) => { e.preventDefault(); view.querySelector(`[data-pid="${a.dataset.jump}"]`)?.scrollIntoView({ block: "start", behavior: "smooth" }); }));
  const rerender = () => reader(meta.id, null, view);
  view.querySelector("[data-act-src]").onclick = () => sampleToast("打开公众号原文");
  view.querySelector("[data-share-article]").onclick = () => shareDialog({ kind: "article", meta });
  view.querySelector("[data-ask-article]").onclick = () => { cs.botContext = [{ kind: "文章", text: meta.title }]; location.hash = "#/bot"; };
  view.querySelectorAll("mark[data-hl]").forEach((m) => (m.onclick = () => { cs.current = m.dataset.hl; cs.editing = null; rerender(); }));
  view.querySelectorAll("[data-card]").forEach((c) => c.addEventListener("click", (e) => {
    if (e.target.closest("button, textarea, a")) return;
    cs.current = c.dataset.card; rerender();
  }));
  view.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => { cs.editing = b.dataset.edit; cs.current = b.dataset.edit; rerender(); }));
  view.querySelector("[data-cancel]")?.addEventListener("click", () => { cs.editing = null; rerender(); });
  const ta = view.querySelector("textarea[data-note]");
  if (ta) ta.oninput = () => { view.querySelector("[data-save]").disabled = !ta.value.trim(); };
  view.querySelector("[data-save]")?.addEventListener("click", (e) => {
    const h = highlights.find((x) => x.id === e.currentTarget.dataset.save);
    h.note = ta.value.trim(); cs.editing = null; saveHighlights(); toast("见解已保存，只有你自己能看到"); rerender();
  });
  view.querySelectorAll("[data-share]").forEach((b) => (b.onclick = () => {
    const h = highlights.find((x) => x.id === b.dataset.share) || otherHighlights.find((x) => x.id === b.dataset.share);
    const group = h.group ? highlights.filter((x) => x.group === h.group) : null;
    shareDialog({ kind: "highlight", h, meta, group: group?.length > 1 ? group : null });
  }));
  view.querySelectorAll("[data-old]").forEach((b) => (b.onclick = () => sampleToast("打开第 2 版原文")));
  view.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => {
    const i = highlights.findIndex((x) => x.id === b.dataset.del);
    if (i < 0) return sampleToast("删除划线");
    const [gone] = highlights.splice(i, 1); saveHighlights(); rerender();
    toast(`已删除划线 <button class="btn small" id="undo">撤销</button>`);
    document.getElementById("undo").onclick = () => { highlights.splice(i, 0, gone); saveHighlights(); document.querySelector(".toast")?.remove(); rerender(); };
  }));
  if (full) bindSelection(view, meta, rerender);
}

/* 选区：计算每段内的码点区间，显示划线工具条 */
let selbar;
function hideSelbar() { selbar?.remove(); selbar = null; cs.pending = null; }
function bindSelection(view, meta, rerender) {
  const prose = view.querySelector("#prose");
  const pane = view.querySelector("#reading-pane");
  pane.addEventListener("scroll", hideSelbar, { passive: true });
  prose.addEventListener("mousedown", hideSelbar);
  prose.addEventListener("mouseup", () => setTimeout(() => {
    const sel = getSelection();
    if (!sel.rangeCount || sel.isCollapsed) return;
    const range = sel.getRangeAt(0);
    if (!prose.contains(range.commonAncestorContainer)) return;
    const segs = [];
    prose.querySelectorAll("[data-pid]").forEach((el) => {
      if (!range.intersectsNode(el)) return;
      const len = cp(el.textContent).length;
      const at = (node, off) => { const r = document.createRange(); r.setStart(el, 0); r.setEnd(node, off); return cp(r.toString()).length; };
      const start = el.contains(range.startContainer) ? at(range.startContainer, range.startOffset) : 0;
      const end = el.contains(range.endContainer) ? at(range.endContainer, range.endOffset) : len;
      const text = cp(el.textContent).slice(start, end).join("");
      if (text.trim()) segs.push({ paragraph: el.dataset.pid, start, end, text, full: cp(el.textContent) });
    });
    if (!segs.length) return;
    cs.pending = segs;
    const box = range.getBoundingClientRect();
    selbar = document.createElement("div");
    selbar.className = "selbar"; selbar.setAttribute("role", "toolbar"); selbar.setAttribute("aria-label", "划线操作");
    selbar.innerHTML = `<button data-s="mark">${icon("highlight")}划线</button><button data-s="note">${icon("note")}写见解</button><button data-s="share">${icon("share")}转发到广场</button><button data-s="bot">${icon("bot")}问 Tang-Bot</button>${segs.length > 1 ? `<span class="split-note">跨 ${segs.length} 段，将按段分别保存</span>` : ""}`;
    selbar.style.left = `${box.left + box.width / 2}px`; selbar.style.top = `${Math.max(64, box.top)}px`;
    document.body.append(selbar);
    selbar.querySelector("button").focus({ preventScroll: true });
    selbar.onclick = (e) => {
      const what = e.target.closest("[data-s]")?.dataset.s; if (!what) return;
      const created = createHighlights(cs.pending);
      getSelection().removeAllRanges(); hideSelbar();
      if (what === "bot") { cs.botContext = [{ kind: "划线", text: created.map((h) => h.text).join("……") }]; location.hash = "#/bot"; return; }
      cs.current = created[0].id; cs.editing = what === "note" ? created[0].id : null;
      rerender();
      if (what === "share") shareDialog({ kind: "highlight", h: created[0], meta, group: created });
      if (what === "mark") toast(created.length > 1 ? `已按段保存 ${created.length} 处划线` : "已划线，下次打开这篇文章会原样复现");
    };
  }, 0));
}
function createHighlights(segs) {
  const group = `g${Date.now().toString(36)}`;
  const made = segs.map((s, i) => ({ id: `${group}-${i}`, group, articleId: "a1", version: articleBody.version, originalVersion: articleBody.version, paragraph: s.paragraph, start: s.start, end: s.end, text: s.text,
    prefix: s.full.slice(Math.max(0, s.start - 24), s.start).join(""), suffix: s.full.slice(s.end, s.end + 24).join(""), note: "", status: "new", createdAt: "刚刚" }));
  highlights.push(...made); saveHighlights();
  return made;
}

/* 转发对话框 */
function shareDialog({ kind, h, meta, group }) {
  const dlg = document.getElementById("dialog");
  const quoteText = group ? group.map((x) => x.text).join("……") : h?.text;
  dlg.innerHTML = `<form class="dlg" method="dialog">
    <h2>${kind === "article" ? "转发文章到广场" : "转发划线到广场"}</h2>
    <div class="quote-card${kind === "article" ? " article-ref" : ""}">
      ${kind === "article" ? `<b>${esc(meta.title)}</b>` : `<blockquote>${esc(quoteText)}</blockquote>`}
      <div class="src">${pfIcon(meta.platform, { size: "xs" })}${esc(meta.source)} · ${pfName[meta.platform]} · 第 ${meta.version} 版</div></div>
    <label for="post-text" class="label" style="margin:0"><span>你的看法</span><span>必填，企业内部同事都能看到</span></label>
    <textarea id="post-text" placeholder="说说你为什么转发、怎么看"></textarea>
    ${h?.note ? `<label class="scope"><input type="checkbox" id="with-note"> 把我的私人见解一起带上：「${esc(h.note.slice(0, 28))}${h.note.length > 28 ? "…" : ""}」</label>` : ""}
    <p class="privacy">只公开你写的看法和所选引文，私人见解默认不带入。原文以后改版，帖子仍保留现在的引文快照。</p>
    <div class="actions"><button class="btn" value="cancel">取消</button><button class="btn primary" value="ok" id="publish" disabled>发布到广场</button></div></form>`;
  const ta = dlg.querySelector("#post-text");
  ta.oninput = () => { dlg.querySelector("#publish").disabled = !ta.value.trim(); };
  dlg.onclose = () => {
    if (dlg.returnValue !== "ok") return;
    const withNote = dlg.querySelector("#with-note")?.checked;
    const post = { id: `u${Date.now().toString(36)}`, author: "我", dept: "管理员", time: "刚刚", type: kind,
      text: ta.value.trim() + (withNote ? `\n\n我的见解：${h.note}` : ""),
      quote: kind === "article" ? { article: meta.title, articleId: meta.id, source: meta.source, platform: pfName[meta.platform], version: meta.version, preview: articleBody.summary }
        : { text: quoteText, article: meta.title, articleId: meta.id, source: meta.source, platform: pfName[meta.platform], version: meta.version, highlight: h.id },
      likes: 0, comments: 0, thread: [] };
    store.set(POST_KEY, [post, ...userPosts()]);
    cs.plazaSel = post.id;
    toast('已发布到广场 <a href="#/plaza">去看看</a>');
  };
  dlg.showModal();
  ta.focus();
}

/* 我的划线 */
function highlightsPage(view) {
  view.className = "view";
  const title = "降准落地之后：银行间流动性的三个观察";
  const all = [...highlights.map((h) => ({ ...h, articleTitle: title, source: "宏观札记" })), ...otherHighlights];
  const f = cs.hlFilter;
  const list = all.filter((h) => f === "all" || (f === "note" ? h.note : h.status === "missing"));
  const groups = [...new Set(list.map((h) => h.articleId))];
  view.innerHTML = `<section class="pane"><div class="hl-page">
    <div class="head"><div><h1>我的划线</h1><p class="sub">只有你自己能看到。文章改版后，划线会按原文和前后文找新位置；找不到的单独标出来，不会悄悄丢掉。</p></div></div>
    <div class="chips" style="margin-bottom:16px" role="group" aria-label="筛选">${[["all", "全部", all.length], ["note", "有见解", all.filter((h) => h.note).length], ["missing", "找不到原位置", all.filter((h) => h.status === "missing").length]]
      .map(([k, l, n]) => `<button class="chip" data-hf="${k}" aria-pressed="${f === k}">${l}<span class="n">${n}</span></button>`).join("")}</div>
    ${groups.length ? `<div class="hl-groups">${groups.map((id) => { const items = list.filter((h) => h.articleId === id); const a = articles.find((x) => x.id === id);
      return `<div class="hl-group"><div class="section-head"><h2><a href="#/read/${id}" style="text-decoration:none">${esc(a.title)}</a></h2><span class="note">${esc(a.source)} · ${pfName[a.platform]} · 第 ${a.version} 版</span></div>
        <div class="hl-grid">${items.map((h) => `<div class="hl-card${h.status === "missing" ? " missing" : ""}"><q>${esc(h.text)}</q>${h.note ? `<p class="note-text">${esc(h.note)}</p>` : ""}
          <div class="row">${{ moved: '<span class="tag ok">已随改版找到新位置</span>', missing: '<span class="tag warn">找不到原位置</span>' }[h.status] || `<span>${esc(h.createdAt)}</span>`}
          <a class="btn small ghost" href="#/read/${id}?h=${h.id}">${icon("read")}回到原文</a></div></div>`).join("")}</div></div>`; }).join("")}</div>`
      : '<div class="empty"><b>没有符合条件的划线</b>换个筛选看看</div>'}
  </div></section>`;
  view.querySelectorAll("[data-hf]").forEach((b) => (b.onclick = () => { cs.hlFilter = b.dataset.hf; highlightsPage(view); }));
}

/* 广场 */
function quoteCard(q) {
  return q.text ? `<div class="quote-card"><blockquote>${esc(q.text)}</blockquote><div class="src"><a href="#/read/${q.articleId}${q.highlight ? `?h=${q.highlight}` : ""}">${esc(q.article)}</a><span class="pf-line">${pfIcon(q.platform, { size: "xs" })}${esc(q.source)} · ${esc(q.platform)}</span><span>引文快照 · 第 ${q.version} 版</span></div></div>`
    : `<div class="quote-card article-ref"><b>${esc(q.article)}</b><p style="color:var(--muted);font-size:13px;line-height:1.7">${esc(q.preview)}</p><div class="src"><a href="#/read/${q.articleId}">阅读原文</a><span class="pf-line">${pfIcon(q.platform, { size: "xs" })}${esc(q.source)} · ${esc(q.platform)}</span><span>第 ${q.version} 版</span></div></div>`;
}
function trend(list) {
  const by = new Map();
  for (const p of list) { const k = p.quote.articleId; const e = by.get(k) || { title: p.quote.article, source: p.quote.source, platform: p.quote.platform, id: k, n: 0, talk: 0 }; e.n += 1; e.talk += p.thread.length; by.set(k, e); }
  const rows = [...by.values()].sort((a, b) => b.n - a.n || b.talk - a.talk);
  return `<h3>被引用最多的文章</h3>${rows.map((r) => `<a class="trend-row" href="#/read/${r.id}"><b>${esc(r.title)}</b><small class="pf-line">${pfIcon(r.platform, { size: "xs" })}${esc(r.source)} · 引用 ${r.n} 次 · ${r.talk} 条讨论</small></a>`).join("")}`;
}
function plazaPage(view) {
  view.className = "view";
  let list = allPosts();
  if (cs.plazaTab === "hot") list = [...list].sort((a, b) => b.likes + b.comments - (a.likes + a.comments));
  const sel = list.find((p) => p.id === cs.plazaSel) || list[0];
  const liked = (p) => cs.liked[p.id] ?? p.liked;
  view.innerHTML = `<div class="plaza">
    <section class="pane"><div class="feed">
      <div class="head" style="margin-bottom:6px"><div><h1>广场</h1><p class="sub">企业内部同事分享的文章、划线和看法。示例数据。</p></div>
        <div class="tools"><div class="chips" role="group" aria-label="排序"><button class="chip" data-tab="new" aria-pressed="${cs.plazaTab === "new"}">最新</button><button class="chip" data-tab="hot" aria-pressed="${cs.plazaTab === "hot"}">热门</button></div></div></div>
      ${list.map((p) => `<article class="post" data-post="${p.id}" aria-selected="${sel.id === p.id}" tabindex="0">
        <div class="who"><span class="avatar">${esc(p.author[0])}</span><span><b>${esc(p.author)}</b><small>${esc(p.dept)} · ${esc(p.time)} · ${p.type === "highlight" ? "转发了一段划线" : "转发了一篇文章"}</small></span></div>
        <p class="text">${esc(p.text).replace(/\n/g, "<br>")}</p>${quoteCard(p.quote)}
        <div class="acts"><span>${icon("plaza")}${p.thread.length || p.comments} 条评论</span><button class="btn ghost small ${liked(p) ? "on" : ""}" data-like="${p.id}" aria-pressed="${liked(p)}">${icon("heart")}${p.likes + (liked(p) && !p.liked ? 1 : !liked(p) && p.liked ? -1 : 0)}</button><span>${icon("book")}收藏</span></div>
      </article>`).join("")}
    </div></section>
    <aside class="trend" aria-label="被引用最多">${trend(list)}</aside>
    <aside class="thread" aria-label="讨论">
      <div class="who"><span class="avatar">${esc(sel.author[0])}</span><span><b>${esc(sel.author)}</b><small>${esc(sel.dept)} · ${esc(sel.time)}</small></span></div>
      <p class="text" style="color:var(--ink);line-height:1.75">${esc(sel.text).replace(/\n/g, "<br>")}</p>${quoteCard(sel.quote)}
      <h3 style="font:600 15px var(--serif)">评论 ${sel.thread.length}</h3>
      <div class="comments">${sel.thread.length ? sel.thread.map((c) => `<div class="comment${c.reply ? " reply" : ""}"><span class="avatar">${esc(c.author[0])}</span><div class="body"><span><b style="color:var(--ink)">${esc(c.author)}</b> <small>${esc(c.time)}</small></span><p>${esc(c.text)}</p></div></div>`).join("") : '<p class="sample">还没有评论，说说你的看法</p>'}</div>
      <div class="composer"><textarea id="cmt" placeholder="写评论，企业内部同事可见" aria-label="写评论"></textarea><div class="row"><span>按 Ctrl + Enter 发送</span><button class="btn small primary" id="send" disabled>评论</button></div></div>
    </aside></div>`;
  view.querySelectorAll("[data-tab]").forEach((b) => (b.onclick = () => { cs.plazaTab = b.dataset.tab; plazaPage(view); }));
  view.querySelectorAll("[data-post]").forEach((a) => { const pick = (e) => { if (e.target.closest("a, button")) return; cs.plazaSel = a.dataset.post; plazaPage(view); }; a.onclick = pick; a.onkeydown = (e) => e.key === "Enter" && pick(e); });
  view.querySelectorAll("[data-like]").forEach((b) => (b.onclick = () => { const p = list.find((x) => x.id === b.dataset.like); cs.liked[p.id] = !liked(p); plazaPage(view); }));
  const ta = view.querySelector("#cmt"); const send = view.querySelector("#send");
  ta.oninput = () => { send.disabled = !ta.value.trim(); };
  const submit = () => {
    if (!ta.value.trim()) return;
    sel.thread.push({ author: "我", time: "刚刚", text: ta.value.trim() });
    if (sel.id.startsWith("u")) store.set(POST_KEY, userPosts().map((p) => (p.id === sel.id ? sel : p)));
    plazaPage(view); view.querySelector("#cmt").focus();
  };
  send.onclick = submit; ta.onkeydown = (e) => { if (e.key === "Enter" && e.ctrlKey) submit(); };
}

/* Tang-Bot：由智能体平台单独开发，这里只是入口和对话外壳 */
function botPage(view) {
  view.className = "view";
  const ctx = cs.botContext;
  view.innerHTML = `<div class="botpage">
    <section class="chat">
      <div class="chat-scroll"><div class="chat-inner">
        <div class="bot-title"><span class="bot-mark">${icon("bot")}</span><div><h1>Tang-Bot</h1><p>问采集、问文章、问划线。示例对话，不会调用模型。</p></div></div>
        <div class="msg user">今天抖音为什么全部失败？要不要先把频率调低？</div>
        <div class="msg botmsg"><span class="bot-mark">${icon("bot")}</span><div>
          <details class="steps"><summary>${icon("tool")}查了 3 项数据</summary><ol>
            <li>读取抖音的失败尝试 <code>collection-failures</code></li><li>对照 3 个来源的任务详情 <code>collection-jobs</code></li><li>比较近 7 天的成功率</li></ol></details>
          <div class="answer"><p>9 个抖音来源从 08:00 开始都在<b>发现作品列表</b>这一步失败，原因相同，都是主页列表不可用<a class="cite" href="#/overview">1</a>。昨天 22:10 之前还正常，所以更像平台侧的页面变化，不是某个账号的问题。</p>
            <ul><li>调低频率帮助不大，失败不会因为间隔变长而消失，只会更晚发现恢复。</li><li>建议先对一个来源手动重试一次<a class="cite" href="#/sources?platform=douyin&source=s1">2</a>，成功后再批量重试；仍失败就需要检查采集器的主页解析。</li></ul></div></div></div>
        <div class="msg user">把降准那篇和债市那篇的观点对比一下<div class="ctx"><span class="ctx-chip">${icon("read")}<span>降准落地之后：银行间流动性的三个观察</span></span><span class="ctx-chip">${icon("read")}<span>信用债利差收窄到历史低位意味着什么</span></span></div></div>
        <div class="msg botmsg"><span class="bot-mark">${icon("bot")}</span><div>
          <details class="steps"><summary>${icon("tool")}读了 2 篇文章</summary><ol><li>读取全文与段落 <code>get_content</code> 第 3 版</li><li>读取全文与段落 <code>get_content</code> 第 2 版</li></ol></details>
          <div class="answer"><p>两篇都认为短端利率继续下行的空间有限，但理由不同：</p>
            <ul><li>降准那篇从银行负债端看，存单利率只从 1.85% 回落到 1.78%，说明年末缺口还在<a class="cite" href="#/read/a1?h=h1">第 3 段</a>。</li>
              <li>债市那篇从估值看，信用利差已经很薄，再下行需要基本面配合<a class="cite" href="#/read/a4">第 6 段</a>。</li>
              <li>两篇都提到一季度政府债供给前置，可能阶段性推高利率。</li></ul></div></div></div>
        ${cs.botMessages.map((m) => `<div class="msg user">${esc(m.text)}${m.ctx.length ? `<div class="ctx">${m.ctx.map((c) => `<span class="ctx-chip">${icon(c.kind === "划线" ? "highlight" : "read")}<span>${esc(c.text)}</span></span>`).join("")}</div>` : ""}</div>
          <div class="msg botmsg"><span class="bot-mark">${icon("bot")}</span><div class="answer"><p>这是设计原型。Tang-Bot 接入后会在这里回答${m.ctx.length ? `，你附带的 ${m.ctx.length} 条材料会作为引用一起交给它` : ""}。</p></div></div>`).join("")}
      </div></div>
      <div class="chat-input"><div class="chat-box">
        ${ctx.length ? `<div class="row" style="flex-wrap:wrap">${ctx.map((c, i) => `<span class="ctx-chip">${icon(c.kind === "划线" ? "highlight" : "read")}<span>${esc(c.kind)}：${esc(c.text)}</span><button class="icon-btn" style="width:20px;height:20px" data-rmctx="${i}" aria-label="移除">${icon("x")}</button></span>`).join("")}</div>` : ""}
        <textarea id="ask" placeholder="问 Tang-Bot，比如：这周哪些来源最活跃？" aria-label="向 Tang-Bot 提问"></textarea>
        <div class="row"><a class="btn small ghost" href="#/reading">${icon("read")}附上文章</a><a class="btn small ghost" href="#/highlights">${icon("highlight")}附上划线</a><button class="btn small primary" id="ask-send" disabled>${icon("send")}发送</button></div></div></div>
    </section>
    <aside class="bot-side">
      <div class="callout ai"><b>Tang-Bot 单独开发</b>Tang-Bot 是一个或一组 Agent，由智能体平台开发。这里是 PC 端的入口和对话外壳：把文章、划线交给它，看它查了哪些数据、引用了哪里。</div>
      <div><h3>对话</h3><div class="history">${botThreads.map((t) => `<button aria-current="${!!t.current}">${esc(t.title)}</button>`).join("")}</div></div>
      <div><h3>它能用的数据</h3><div class="tool-list">
        <div><span>搜索文章</span><code>search_contents</code></div><div><span>读取全文与段落</span><code>get_content</code></div><div><span>生成摘要</span><code>generate_content_summary</code></div>
        <div><span>采集任务与失败</span><span class="sample">待开放</span></div><div><span>我的划线、广场</span><span class="sample">待社区后端</span></div></div>
        <p class="hint">全部按你的成员身份和来源授权读取，Tang-Bot 看不到你无权看的内容。</p></div>
    </aside></div>`;
  const ta = view.querySelector("#ask"); const send = view.querySelector("#ask-send");
  ta.oninput = () => { send.disabled = !ta.value.trim(); };
  const submit = () => { if (!ta.value.trim()) return; cs.botMessages.push({ text: ta.value.trim(), ctx: cs.botContext }); cs.botContext = []; botPage(view); const sc = view.querySelector(".chat-scroll"); sc.scrollTop = sc.scrollHeight; };
  send.onclick = submit; ta.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } };
  view.querySelectorAll("[data-rmctx]").forEach((b) => (b.onclick = () => { cs.botContext.splice(Number(b.dataset.rmctx), 1); botPage(view); }));
  if (ctx.length) ta.focus();
}
