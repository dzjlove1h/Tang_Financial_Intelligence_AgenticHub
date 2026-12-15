// 阅读：文章列表（真实内容）与阅读器（中台 /v2 正文块，复用手机端的解析）。
// 划线、见解和转发需要知识社区后端，按 021 方案接入前只展示说明，不在本地保存。
import { api } from "./api.mjs";
import { readArticle } from "/mobile/data.mjs";
import { planBlocks, markSegments, headImage } from "/mobile/reader-model.mjs";
import { LIVE, platformOf, when } from "./model.mjs";
import { esc, icon, pfIcon, toast, errorText, errorBlock, loading } from "./ui.mjs";

export const reading = { platform: "", query: "", checked: new Map(), list: null };
const SUMMARY = { succeeded: ["已生成", "ai"], completed: ["已生成", "ai"], processing: ["生成中", "off"], queued: ["生成中", "off"], failed: ["失败", "bad"] };
const STATUS = { ready: ["可读", ""], partial: ["部分媒体不可读", "warn"], unavailable: ["只有引用", "off"], missing: ["缺正文", "off"] };
export const BOT_CONTEXT = "lk.pc.bot.context";

function bodyFacts(item) {
  if (item.body_chars > 0) return `${item.body_chars.toLocaleString("zh-CN")} 字${item.image_count ? ` · ${item.image_count} 图` : ""}`;
  if (item.image_count) return `${item.image_count} 张图`;
  if (item.video_count) return "视频";
  return "—";
}

let token = 0;
export async function readingList(view, rerender, { member = false } = {}) {
  const mine = ++token;
  view.className = "view";
  const key = `${reading.platform}|${reading.query}`;
  if (reading.list?.key !== key) {
    view.innerHTML = `<section class="pane">${loading(8)}</section>`;
    try {
      const data = await api.contentsPage({ platform: reading.platform || undefined, query: reading.query || undefined });
      reading.list = { key, items: data.items ?? [], cursor: data.next_cursor ?? null };
    } catch (error) {
      if (mine === token) view.innerHTML = `<section class="pane"><div class="head"><div><h1>阅读</h1></div></div>${errorBlock(error)}</section>`;
      return;
    }
  }
  if (mine !== token) return;
  const { items, cursor } = reading.list;
  const n = reading.checked.size;
  view.innerHTML = `<section class="pane">
    <div class="head"><div><h1>阅读</h1><p class="sub">${member ? "按时间倒序排列。打开文章后可查看正式摘要和手动分析范围。" : "你能看到的全部内容，按时间倒序。勾选几篇可以带进 Tang-Bot。"}</p></div></div>
    <div class="section-head" style="margin-bottom:12px">
      <div class="chips" role="group" aria-label="平台">${[["", "全部"], ...LIVE.map((p) => [p.id, p.name])].map(([k, l]) => `<button class="chip" data-rp="${k}" aria-pressed="${reading.platform === k}">${esc(l)}</button>`).join("")}</div>
      <div class="tools"><form class="field" data-search role="search">${icon("search")}<input id="rq" placeholder="搜索标题和正文" value="${esc(reading.query)}" aria-label="搜索内容"></form></div></div>
    ${items.length ? `<div class="table-wrap"><table class="grid t-reading"><thead><tr><th style="width:36px"></th><th>标题</th><th>时间</th><th>正文</th><th>状态</th><th>AI 摘要</th></tr></thead>
      <tbody>${items.map((a) => {
        const [st, stc] = STATUS[a.content_status] ?? ["—", "off"];
        const label=document.querySelector('meta[name="reader-fusion"]') && a.analysis_preview?.origin==="simulation" ? a.analysis_preview:null;
        const [sm, smc] = label ? [esc("模拟 · "+label.coverage_label+(label.upgrade_available?" · 可更新":"")),"ai"] : SUMMARY[a.summary_status] ?? ["未生成", ""];
        return `<tr class="article-row" data-open="${a.id}" tabindex="0">
          <td>${member ? "" : `<input type="checkbox" data-pick="${a.id}" aria-label="选择《${esc(a.title)}》" ${reading.checked.has(a.id) ? "checked" : ""}>`}</td>
          <td class="main wrap"><span>${esc(a.title || "未命名内容")}</span><small class="pf-line">${pfIcon(a.platform, { size: "xs" })}${esc(a.author_name || "未知作者")} · ${esc(platformOf(a.platform).name)}</small></td>
          <td>${when(a.display_time || a.published_at || a.collected_at)}</td><td>${bodyFacts(a)}</td>
          <td><span class="state ${stc}">${esc(st)}</span></td><td>${smc ? `<span class="tag ${smc}">${sm}</span>` : `<span class="sample">${sm}</span>`}</td></tr>`;
      }).join("")}</tbody></table></div>
      ${cursor ? '<div style="text-align:center;margin-top:14px"><button class="btn" data-act="more">加载更多</button></div>' : ""}`
      : `<div class="empty"><b>${reading.query ? "没有搜到相关内容" : "还没有内容"}</b>${reading.query ? "换个关键词试试" : "采集到内容后会出现在这里"}</div>`}
    ${n ? `<div class="bulk" role="region" aria-label="已选文章"><b>已选 ${n} 篇</b><button class="btn ghost" data-act="clear-pick">取消选择</button>
      <button class="btn ai" data-act="to-bot">${icon("bot")}带进 Tang-Bot</button></div>` : ""}
  </section>`;
  view.querySelectorAll("[data-rp]").forEach((b) => (b.onclick = () => { reading.platform = b.dataset.rp; rerender(); }));
  view.querySelector("[data-search]").onsubmit = (e) => { e.preventDefault(); reading.query = view.querySelector("#rq").value.trim(); rerender(); };
  view.querySelectorAll("[data-open]").forEach((tr) => {
    const open = (e) => { if (e.target.closest("input")) return; location.hash = `#/read/${tr.dataset.open}`; };
    tr.onclick = open; tr.onkeydown = (e) => e.key === "Enter" && open(e);
  });
  view.querySelectorAll("[data-pick]").forEach((c) => (c.onchange = () => {
    const item = items.find((a) => a.id === c.dataset.pick);
    c.checked ? reading.checked.set(item.id, { id: item.id, title: item.title, platform: item.platform }) : reading.checked.delete(item.id);
    rerender();
  }));
  view.querySelector('[data-act="clear-pick"]')?.addEventListener("click", () => { reading.checked.clear(); rerender(); });
  view.querySelector('[data-act="to-bot"]')?.addEventListener("click", () => {
    sessionStorage.setItem(BOT_CONTEXT, JSON.stringify([...reading.checked.values()]));
    reading.checked.clear();
    location.hash = "#/bot";
  });
  view.querySelector('[data-act="more"]')?.addEventListener("click", async (e) => {
    e.target.disabled = true;
    try {
      const data = await api.contentsPage({ platform: reading.platform || undefined, query: reading.query || undefined, cursor });
      reading.list.items.push(...(data.items ?? []));
      reading.list.cursor = data.next_cursor ?? null;
      rerender();
    } catch (error) { e.target.disabled = false; toast(esc(errorText(error)), { tone: "bad" }); }
  });
}

// ── 阅读器 ──
function inline(block) {
  if (block.paragraphs) return block.paragraphs.map(inline).join("<br>");
  return markSegments(block.text, block.marks).map((s) => {
    let html = esc(s.text);
    if (s.bold) html = `<b>${html}</b>`;
    if (s.italic) html = `<i>${html}</i>`;
    if (s.highlight) html = `<mark class="src">${html}</mark>`;
    if (s.href) html = `<a href="${esc(s.href)}" target="_blank" rel="noopener noreferrer">${html}</a>`;
    return html;
  }).join("");
}
function media(block) {
  const ratio = block.width && block.height ? ` style="aspect-ratio:${block.width}/${block.height}"` : "";
  if (block.availability === "ready" && block.type === "image") {
    return `<figure class="fig"><img src="${esc(block.url)}" alt="${esc(block.alt)}" loading="lazy" decoding="async"${block.width ? ` width="${block.width}" height="${block.height}"` : ""}>${block.alt ? `<figcaption>${esc(block.alt)}</figcaption>` : ""}</figure>`;
  }
  if (block.availability === "ready" && block.type === "video") return `<figure class="fig"><video controls preload="none" src="${esc(block.url)}"${ratio}></video></figure>`;
  const word = { reference_only: "只登记了引用，去原文查看", pending: "还在处理", unavailable: "暂不可用" }[block.availability] ?? "暂不可用";
  return `<figure class="fig missing"${ratio}>${icon(block.type === "video" ? "play" : "image")}<span>${block.type === "video" ? "视频" : "图片"}${word}</span></figure>`;
}
function proseHtml(plan) {
  return plan.map((part) => {
    switch (part.kind) {
      case "heading": return `<h${Math.min(4, part.block.level + 1)} data-pid="${esc(part.block.id)}" id="h-${esc(part.block.id)}">${inline(part.block)}</h${Math.min(4, part.block.level + 1)}>`;
      case "paragraph": return `<p data-pid="${esc(part.block.id)}">${inline(part.block)}</p>`;
      case "caption": return `<p class="caption" data-pid="${esc(part.block.id)}">${inline(part.block)}</p>`;
      case "quote": return `<blockquote>${part.items.map((b) => `<p data-pid="${esc(b.id)}">${inline(b)}</p>`).join("")}</blockquote>`;
      case "list": return `<${part.ordered ? "ol" : "ul"}>${part.items.map((b) => `<li data-pid="${esc(b.id)}">${inline(b)}</li>`).join("")}</${part.ordered ? "ol" : "ul"}>`;
      case "divider": return "<hr>";
      case "table": return `<div class="table-scroll"><table class="plain">${part.head.length ? `<thead>${part.head.map((row) => `<tr>${row.map((c) => `<th>${c ? inline(c) : ""}</th>`).join("")}</tr>`).join("")}</thead>` : ""}
        <tbody>${part.body.map((row) => `<tr>${row.map((c) => `<td>${c ? inline(c) : ""}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
      case "media": return media(part.block);
      case "group": return `<section class="media-group"><h3>${esc(part.label)}</h3><div class="media-grid">${part.items.map(media).join("")}</div></section>`;
      default: return "";
    }
  }).join("");
}

export async function reader(view, id, { showOfficial } = {}) {
  const mine = ++token;
  view.className = "view";
  view.innerHTML = `<div class="reader"><section class="pane"><div class="article">${loading(10)}</div></section><aside class="margin">${loading(3)}</aside></div>`;
  let article;
  try { article = await readArticle(id); } catch (error) {
    if (mine !== token) return;
    view.innerHTML = `<section class="pane"><div class="head"><div><h1>打不开这篇内容</h1><p class="sub">${esc(errorText(error))}</p></div></div>${errorBlock(error)}<p style="margin-top:14px"><a class="btn" href="#/reading">${icon("left")}回到阅读列表</a></p></section>`;
    return;
  }
  if (mine !== token) return;
  const p = platformOf(article.platform);
  const plan = planBlocks(article.blocks, article.layout === "text" ? "original" : article.layout);
  const headings = plan.filter((part) => part.kind === "heading");
  const cover = headImage(article);
  const facts = [article.readingMinutes ? `${article.readingMinutes} 分钟` : "", article.bodyChars ? `${article.bodyChars.toLocaleString("zh-CN")} 字` : "",
    article.imageCount ? `${article.imageCount} 图` : "", article.videoCount ? "视频" : ""].filter(Boolean);
  const status = STATUS[article.contentStatus];
  view.innerHTML = `<div class="reader${headings.length ? " has-outline" : ""}">
    ${headings.length ? `<nav class="outline" aria-label="文章目录"><h3>目录</h3>${headings.map((h) => `<a href="#" data-jump="${esc(h.block.id)}"><span>${esc(h.block.text)}</span></a>`).join("")}</nav>` : ""}
    <section class="pane" id="reading-pane"><article class="article">
      <nav class="crumbs"><a href="#/reading">阅读</a>${icon("right")}<span>${esc(article.author || p.name)}</span></nav>
      <h1>${esc(article.title || "未命名内容")}</h1>
      <div class="byline"><span class="pf-line">${pfIcon(article.platform, { size: "sm" })}${esc(article.author || "未知作者")}</span><span>${esc(p.name)}</span>
        <span>${article.dateOnly ? esc(article.displayTime) : when(article.displayTime)}</span>${article.version ? `<span>第 ${article.version} 版</span>` : ""}${facts.map((f) => `<span>${f}</span>`).join("")}
        <span class="byline-tools">${article.sourceUrl ? `<a class="btn small" href="${esc(article.sourceUrl)}" target="_blank" rel="noopener noreferrer">${icon("out")}原文</a>` : ""}
        ${showOfficial ? "" : `<button class="btn small" disabled title="广场待开放">${icon("share")}转发文章</button>`}</span></div>
      ${status && status[1] ? `<div class="version-note">${icon("alert")}<span>${esc(status[0])}：部分内容需要到原文查看。</span></div>` : ""}
      ${cover ? `<figure class="fig cover"><img src="${esc(cover.url)}" alt="" ${cover.width ? `width="${cover.width}" height="${cover.height}"` : ""}></figure>` : ""}
      <div class="prose" id="prose">${plan.length ? proseHtml(plan) : '<div class="empty"><b>这篇没有可显示的正文</b>去原文查看</div>'}</div>
    </article></section>
    <aside class="margin" aria-label="${showOfficial ? "摘要与出处" : "划线与见解"}">
      ${showOfficial ? "" : `<h3>我的划线 <small>待开放</small></h3>
      <div class="callout off"><b>划线、见解和转发还没开放</b>这些记录要存在知识社区后端，并和手机端用同一个登录身份。按 021 方案接入后，在正文里选中文字就能划线、写见解、转发到广场，重新打开会自动复现。</div>`}
      <dl class="facts"><dt>平台</dt><dd class="pf-line">${pfIcon(article.platform, { size: "xs" })}${esc(p.name)}</dd><dt>作者</dt><dd>${esc(article.author || "—")}</dd>
        <dt>版本</dt><dd>${article.version ? `第 ${article.version} 版` : "—"}</dd><dt>正文</dt><dd>${status ? esc(status[0]) : "—"}</dd>
        <dt>段落</dt><dd>${article.blocks.filter((b) => b.type === "paragraph").length} 段</dd></dl>
      ${showOfficial ? "" : `<a class="btn ai" href="#/bot" data-ask="${esc(article.id)}">${icon("bot")}带这篇去问 Tang-Bot</a>`}
    </aside></div>`;
  view.querySelectorAll("[data-jump]").forEach((a) => (a.onclick = (e) => {
    e.preventDefault();
    view.querySelector(`[data-pid="${CSS.escape(a.dataset.jump)}"]`)?.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }));
  if (!showOfficial) view.querySelector("[data-ask]").onclick = () => sessionStorage.setItem(BOT_CONTEXT, JSON.stringify([{ id: article.id, title: article.title, platform: article.platform }]));
  if (document.querySelector('meta[name="reader-fusion"]') && article.version) {
    const host=document.createElement("div");
    host.style.flex="none";
    view.querySelector(".margin").prepend(host);
    const {mountFusion}=await import("/mobile/fusion-panel.mjs");
    if (mine!==token || !host.isConnected) return;
    mountFusion(host, article, {
      article: view.querySelector("#reading-pane"),
      legacy: showOfficial ? () => showOfficial(article) : undefined,
    });
  }
  document.title = `${article.title || "阅读"} · 领宽科技 信息广场`;
}
