// 个人知识的共用弹层：划线详情、笔记编辑、收藏夹选择与管理。阅读页与「我的」共用。全部仅自己可见。
import { banner, busy, button, confirmSheet, el, failText, go, icon, platformBadge, sheet, toast, when, write } from "./core.js";
import { articleSource, articles, bookmarks, colors, folders, highlights, notes, quoteOf } from "./data.js";

export const noteOf = (h) => notes.find((n) => n.highlight === h.id);

export function swatches(value, onPick) {
  const row = el("div", "colors-row");
  for (const [key, name] of Object.entries(colors)) {
    const b = button(`swatch c-${key}`, el("i"), () => { for (const peer of row.children) peer.setAttribute("aria-pressed", String(peer === b)); onPick(key); }, { "aria-pressed": String(key === value), "aria-label": `${name}色` });
    row.append(b);
  }
  return row;
}

export function highlightSheet(h, { onChange, inReader = false } = {}) {
  const article = articles[h.article];
  const source = articleSource(article);
  const note = noteOf(h);
  const body = el("div", "hl-card");
  const quote = el("span", `cite-quote hl-inline c-${h.color}`, quoteOf(h));
  body.append(el("div", "cite", quote, el("span", "cite-src", platformBadge(article.platform), el("span", null, `${source.name} · ${article.title}`))));
  if (h.status === "missing") body.append(banner("warn", `原文已更新到第 ${article.version} 版，这条划线在新版里找不到原来的位置。`, { label: "重新关联", run: () => { handle.close(); go(`/a/${article.id}?relink=${h.id}`); } }));
  body.append(el("h4", "sec-h", "颜色", el("small", null, "只是给自己看的标记")));
  body.lastChild.style.padding = "14px 0 0";
  body.append(swatches(h.color, async (color) => {
    const before = h.color;
    h.color = color; quote.className = `cite-quote hl-inline c-${color}`;
    try { await write(() => true, { delay: 260 }); onChange?.(); } catch (error) { h.color = before; quote.className = `cite-quote hl-inline c-${before}`; toast(failText(error, "改颜色")); }
  }));
  const noteBox = el("div");
  paintNote();
  body.append(noteBox);
  const list = el("div");
  list.style.marginTop = "10px";
  const opt = (name, label, sub, run, cls = "") => list.append(button(`opt ${cls}`, [icon(name), el("span", null, label, sub ? el("small", null, sub) : null)], run));
  if (!inReader) opt("text", "回到原文位置", h.status === "missing" ? `打开第 ${h.version || 1} 版对照` : "打开文章并定位到这条划线", () => { handle.close(); go(`/a/${article.id}?${h.status === "missing" ? `v=${h.version || 1}&` : ""}hl=${h.id}`); });
  if (h.status === "missing") opt("forward", "分享到企业广场", "先重新关联位置才能分享", () => { handle.close(); go(`/a/${article.id}?relink=${h.id}`); }, "muted");
  else if (source.allow) opt("forward", "分享到企业广场", "公开原文片段和你写的观点，不公开颜色和笔记", () => { handle.close(); go(`/plaza/compose?quote=highlight:${h.id}`); });
  else opt("forward", "分享到企业广场", `「${source.name}」未开通引用，暂不能公开`, () => toast(`「${source.name}」暂未开通引用（${source.basis}），可以请管理员按来源开通`), "muted");
  opt("trash", "删除划线", "已分享到企业广场的观点不受影响", () => remove(), "danger");
  body.append(list);
  const handle = sheet({ title: "我的划线", body });
  function paintNote() {
    const n = noteOf(h);
    noteBox.replaceChildren(el("h4", "sec-h", "笔记", el("small", null, "仅自己可见，管理员也无法查看")));
    noteBox.firstChild.style.padding = "14px 0 4px";
    if (n) noteBox.append(button("note-item", [el("p", null, n.body), el("small", null, `${when(n.at)} · 点按编辑`)], () => noteEditor(h, { onSave: () => { paintNote(); onChange?.(); } })));
    else noteBox.append(button("btn ghost small", [icon("note"), "写笔记"], () => noteEditor(h, { onSave: () => { paintNote(); onChange?.(); } })));
    if (noteBox.lastChild.classList.contains("note-item")) noteBox.lastChild.style.padding = "8px 0";
  }
  async function remove() {
    const n = noteOf(h);
    let keep = true;
    const extra = n ? el("div", null, el("label", "check", (() => { const c = el("input"); c.type = "checkbox"; c.checked = true; c.addEventListener("change", () => { keep = c.checked; }); return c; })(), "保留这条笔记（与划线解除关联）")) : null;
    if (!(await confirmSheet({ title: "删除这条划线？", text: "删除只影响你自己的划线。已经分享到企业广场的观点会保留发布时的原文片段，不会被删除。", ok: "删除划线", danger: true, extra }))) return;
    try {
      await write(() => {
        highlights.splice(highlights.indexOf(h), 1);
        if (n) { if (keep) n.highlight = null; else notes.splice(notes.indexOf(n), 1); }
      });
      handle.close(); toast(n && keep ? "已删除划线，笔记已保留" : "已删除划线"); onChange?.();
    } catch (error) { toast(failText(error, "删除")); }
  }
}

export function noteEditor(h, { onSave } = {}) {
  const n = noteOf(h);
  const ta = el("textarea", "input");
  ta.value = n?.body || ""; ta.maxLength = 10000; ta.placeholder = "写下你的想法、待核实的数据或下一步";
  ta.style.minHeight = "150px";
  const counter = el("p", "counter", `${ta.value.length} / 10000`);
  const status = el("div");
  ta.addEventListener("input", () => { counter.textContent = `${ta.value.length} / 10000`; save.disabled = !ta.value.trim(); });
  const save = button("btn primary", "保存笔记", () => busy(save, async () => {
    try {
      await write(() => { if (n) { n.body = ta.value.trim(); n.at = Date.now(); } else notes.push({ id: "n" + Date.now(), highlight: h.id, article: h.article, at: Date.now(), body: ta.value.trim() }); });
      handle.close(); toast("笔记已保存"); onSave?.();
    } catch (error) { status.replaceChildren(banner("danger", failText(error, "保存"))); }
  }, "保存中…"), ta.value.trim() ? {} : { disabled: "" });
  const del = n ? button("btn ghost", "删除笔记", async () => {
    if (!(await confirmSheet({ title: "删除这条笔记？", text: "划线会保留。删除后不能恢复。", ok: "删除", danger: true }))) return;
    try { await write(() => notes.splice(notes.indexOf(n), 1)); handle.close(); toast("已删除笔记"); onSave?.(); } catch (error) { toast(failText(error, "删除")); }
  }) : null;
  const handle = sheet({ title: n ? "编辑笔记" : "写笔记", body: el("div", null, el("p", "cite-quote hl-inline c-" + h.color, quoteOf(h)), ta, counter, status, banner("private", "笔记只有你自己能看到，管理员也无法查看；不会随观点公开。")), foot: [del, save] });
  handle.node.querySelector(".cite-quote").style.marginBottom = "12px";
  setTimeout(() => ta.focus(), 60);
}

export const bookmarkOf = (articleId) => bookmarks.find((b) => b.article === articleId);

export function folderSheet(articleId, { onChange } = {}) {
  const mark = bookmarkOf(articleId);
  const list = el("div");
  const paint = () => {
    list.replaceChildren();
    const add = (id, label, sub) => list.append(button("opt", [icon(id ? "folder" : "bookmark"), el("span", null, label, sub ? el("small", null, sub) : null)], async () => {
      try {
        await write(() => { const b = bookmarkOf(articleId); if (b) b.folder = id; else bookmarks.unshift({ article: articleId, folder: id, at: Date.now() }); }, { delay: 300 });
        handle.close(); toast(`已收藏到「${label}」`); onChange?.();
      } catch (error) { toast(failText(error, "收藏")); }
    }, { role: "menuitemradio", "aria-checked": String(!!bookmarkOf(articleId) && bookmarkOf(articleId).folder === id) }));
    add(null, "未分类", "默认位置");
    for (const f of [...folders].sort((a, b) => a.sort - b.sort)) add(f.id, f.name, `${bookmarks.filter((b) => b.folder === f.id).length} 篇`);
  };
  paint();
  const name = el("input", "input");
  name.placeholder = "新收藏夹名称（最多 48 字）"; name.maxLength = 48;
  const create = button("btn ghost small", [icon("plus"), "新建"], () => busy(create, async () => {
    const value = name.value.trim();
    if (!value) { name.setAttribute("aria-invalid", "true"); name.focus(); return; }
    if (folders.some((f) => f.name === value)) { toast("已经有同名收藏夹"); return; }
    try { await write(() => folders.push({ id: "f" + Date.now(), name: value, sort: folders.length + 1 })); name.value = ""; paint(); } catch (error) { toast(failText(error, "新建")); }
  }, null));
  const row = el("div", "cbox", name, create);
  row.style.marginTop = "12px";
  const foot = mark ? [button("btn ghost", "取消收藏", async () => {
    try { await write(() => bookmarks.splice(bookmarks.indexOf(bookmarkOf(articleId)), 1), { delay: 300 }); handle.close(); toast("已取消收藏", { label: "撤销", run: () => { bookmarks.unshift(mark); onChange?.(); } }); onChange?.(); }
    catch (error) { toast(failText(error, "取消收藏")); }
  })] : null;
  const handle = sheet({ title: mark ? "移动到收藏夹" : "收藏到", body: el("div", null, list, row, el("p", "sheet-note", "收藏只有你自己能看到。")), foot });
}

export function manageFolders({ onChange } = {}) {
  const list = el("div");
  const paint = () => {
    list.replaceChildren();
    const sorted = [...folders].sort((a, b) => a.sort - b.sort);
    if (!sorted.length) list.append(el("p", "end-note", "还没有收藏夹"));
    sorted.forEach((f, i) => {
      const input = el("input", "input");
      input.value = f.name; input.maxLength = 48; input.setAttribute("aria-label", "收藏夹名称");
      input.addEventListener("change", async () => { const v = input.value.trim(); if (!v) { input.value = f.name; return; } try { await write(() => { f.name = v; }, { delay: 260 }); toast("已重命名"); onChange?.(); } catch (error) { input.value = f.name; toast(failText(error, "重命名")); } });
      const up = button("icon-btn", icon("chevronDown"), () => swap(sorted, i, i - 1), { "aria-label": "上移", disabled: i === 0 ? "" : null });
      up.firstChild.style.transform = "rotate(180deg)";
      const down = button("icon-btn", icon("chevronDown"), () => swap(sorted, i, i + 1), { "aria-label": "下移", disabled: i === sorted.length - 1 ? "" : null });
      const del = button("icon-btn", icon("trash"), async () => {
        const count = bookmarks.filter((b) => b.folder === f.id).length;
        if (!(await confirmSheet({ title: `删除「${f.name}」？`, text: count ? `里面的 ${count} 篇文章会移到「未分类」，不会取消收藏。` : "这个收藏夹是空的。", ok: "删除", danger: true }))) return;
        try { await write(() => { for (const b of bookmarks) if (b.folder === f.id) b.folder = null; folders.splice(folders.indexOf(f), 1); }); paint(); onChange?.(); } catch (error) { toast(failText(error, "删除")); }
      }, { "aria-label": `删除${f.name}` });
      del.style.color = "var(--danger)";
      const row = el("div", "cbox", input, up, down, del);
      row.style.cssText = "align-items:center;margin-top:8px";
      list.append(row);
    });
  };
  async function swap(sorted, a, b) {
    const x = sorted[a], y = sorted[b];
    [x.sort, y.sort] = [y.sort, x.sort];
    paint();
    try { await write(() => true, { delay: 240 }); onChange?.(); } catch (error) { [x.sort, y.sort] = [y.sort, x.sort]; paint(); toast(failText(error, "调整顺序")); }
  }
  paint();
  sheet({ title: "管理收藏夹", body: el("div", null, list, el("p", "sheet-note", "改名后离开输入框即保存；删除收藏夹不会取消其中文章的收藏。")) });
}
