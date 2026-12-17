// 文章详情：整页长文阅读，严格按 /v2 的 content_blocks 顺序排版段落、图片、视频。
// original 和 reconstructed 均保留块顺序与重复位置。grouped 时正文在前，配图与视频放在文末。
// 小红书笔记单独排版：图集贴顶、页内左右翻，标题与描述在图下（见 renderNote）。
// 署名区、文末来源和右下角「原」共用当前文章的原文地址。
import { readArticle } from "./data.mjs";
import { createGallery, recall, remember } from "./gallery.mjs";
import { headImage, markSegments, mediaFacts, planBlocks, readable, readingEstimate } from "./reader-model.mjs";
import { originalText, setContinuation } from "./selection.mjs";
import { button, byline, displayTitle, el, errorText, fullTime, icon, platformBadge, platforms, sourceLink, stateBlock, toast } from "./ui.mjs";

// 标题在句中被截断时，余下的正文以省略号衔接。
function continuation(rest) {
  const trimmed = rest.replace(/^\s+/, "");
  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  if (!trimmed || /^[，。,.!！?？；;]/.test(trimmed)) return trimmed.replace(/^[，。,.!！?？；;\s]+/, "");
  return `…${trimmed}`;
}

// 用文本节点拼出加粗、斜体、高亮和链接，不注入原站 HTML。
function rich(node, block, override) {
  const value = override ?? block.text;
  if (override != null && globalThis.privateReader) {
    setContinuation(node, block.text, value, () => {
      node.replaceChildren();
      rich(node, block);
    });
  }
  const marks = override == null ? block.marks : [];
  for (const segment of markSegments(value, marks)) {
    if (segment.isUrl) {
      const link = sourceLink({ sourceUrl: segment.href }, "source-link", "查看原文", icon("external"));
      link.title = new URL(segment.href).hostname;
      link.dataset.urlText = segment.text;
      node.append(link);
      continue;
    }
    let child = document.createTextNode(segment.text);
    if (segment.highlight) child = el("mark", null, child);
    if (segment.italic) child = el("em", null, child);
    if (segment.bold) child = el("strong", null, child);
    if (segment.href) child = sourceLink({ sourceUrl: segment.href }, null, child);
    node.append(child);
  }
  if (node.lastChild?.matches?.("a[data-url-text]")) node.lastChild.classList.add("trailing-url");
  if (block.id) node.dataset.pid = block.id;
  return node;
}

function articleError(error, version) {
  if (error?.status === 404) return { title: version ? "这个版本不存在" : "这篇内容不存在或无权查看", text: version ? `第 ${version} 版已不可读，可返回查看当前版本` : "可能已被撤下，或你暂无查看权限", retry: false };
  if (error?.status === 403) return { title: "暂无查看权限", text: "这篇内容的来源未向你开放", retry: false };
  return { title: "正文没有加载出来", text: errorText(error), retry: error?.status !== 401 };
}

export function createReader(page, { onBack, onSummary, onListen, viewer, listeningId = () => null }) {
  let request;
  let current;
  let lastY = 0;
  let activeGallery = null;

  const who = el("div", "who");
  const progress = el("i", "progress");
  const aa = button("icon-btn", el("span", null, "Aa"), () => { pop.hidden = !pop.hidden; }, { "aria-label": "阅读设置" });
  aa.firstChild.style.cssText = "font:600 16px/1 var(--sans)";
  const top = el("header", "topbar", button("icon-btn", icon("back"), onBack, { "aria-label": "返回" }), who, aa, progress);
  const pop = readingPanel();
  const body = el("div");
  const listen = button("fab", "听", () => current && onListen(current), { "aria-label": "听这篇文章" });
  const unavailable = button("fab", "原", null, { "aria-label": "暂无原文链接", disabled: "" });
  const comment = globalThis.community
    ? button("fab", "评", () => current?.version && community.article(current), { "aria-label": "文章评论与转发" })
    : button("fab", "评", () => toast("评论暂未开放"), { "aria-label": "评论（暂未开放）", "aria-disabled": "true" });
  const fabs = el("div", "fab-bar", listen, unavailable, comment);
  fabs.setAttribute("role", "group");
  fabs.setAttribute("aria-label", "文章操作");
  page.append(top, pop, body, fabs);
  globalThis.privateReader?.toolbar(top, aa);

  function updateOriginal(item) {
    const link = sourceLink(item, "fab", "原");
    link?.setAttribute("aria-label", "打开原文");
    fabs.replaceChildren(listen, link || unavailable, comment);
  }

  function addOriginal(parent, item) {
    const link = sourceLink(item, "source-link", "查看原文", icon("external"));
    if (link) parent.append(link);
  }

  window.addEventListener("scroll", () => {
    if (page.hidden) return;
    const y = window.scrollY;
    page.classList.toggle("scrolled", y > 120);
    const max = document.documentElement.scrollHeight - innerHeight;
    progress.style.width = `${Math.min(100, Math.max(0, (y / Math.max(1, max)) * 100))}%`;
    const nearEnd = y > max - 140;
    if (Math.abs(y - lastY) > 6) fabs.classList.toggle("tucked", y > lastY && y > 200 && !nearEnd);
    lastY = y;
    pop.hidden = true;
  }, { passive: true });

  // ── 媒体 ──
  const where = (item) => platforms.get(item.platform) || "原站";

  function notice(item, { kind, title, text, retry, compact }) {
    const card = el("div", `media-note ${kind}${compact ? " compact" : ""}`, el("span", "mn-icon", icon(kind === "video" ? "play" : "doc")),
      el("span", "mn-text", el("b", null, title), text ? el("small", null, text) : null));
    const actions = el("span", "mn-actions");
    if (retry) actions.append(button("btn small ghost", [icon("refresh"), "重试"], retry));
    if (item.sourceUrl) actions.append(sourceLink(item, "btn small ghost", icon("external"), `去${where(item)}${kind === "video" ? "观看" : "查看"}`));
    if (actions.childElementCount) card.append(actions);
    return card;
  }

  function pendingNote(item, block) {
    const card = mediaNote(item, block);
    card.dataset.mediaId = block.mediaId || "";
    return card;
  }

  // count > 1：grouped 版式里连续的同状态配图合成一张卡片（位置本来未知，合并不改变先后）。
  function mediaNote(item, block, count = 1) {
    const video = block.type === "video";
    const what = video ? (count > 1 ? `${count} 个视频` : "视频") : count > 1 ? `${count} 张配图` : "这张图";
    if (block.availability === "reference_only") {
      return notice(item, { kind: block.type, title: video ? `${what}在${where(item)}原文中` : `${what}未归档到中台`,
        text: item.sourceUrl ? (video ? "需要到原文播放" : "可到原文查看") : "原文链接暂缺", compact: !video });
    }
    if (block.availability === "pending") {
      return notice(item, { kind: block.type, title: `${what}处理中`, text: "处理完成后可在这里直接" + (video ? "播放" : "查看"), compact: !video });
    }
    return notice(item, { kind: block.type, title: `${what}暂不可用`, text: "可重新加载，或到原文查看", retry: () => reload(), compact: !video });
  }

  function groupMedia(item, items, ctx) {
    const nodes = [];
    for (let index = 0; index < items.length; index++) {
      const block = items[index];
      if (block.availability === "ready") { nodes.push(media(item, block, ctx)); continue; }
      let end = index;
      while (end + 1 < items.length && items[end + 1].availability === block.availability && items[end + 1].type === block.type) end++;
      const run = items.slice(index, end + 1);
      const card = mediaNote(item, block, run.length);
      card.dataset.mediaId = run.map((entry) => entry.mediaId).join(" ");
      card.dataset.count = String(run.length);
      nodes.push(card);
      index = end;
    }
    return nodes;
  }

  function imageFigure(item, block, ctx) {
    if (block.availability !== "ready" || !block.url) return pendingNote(item, block);
    const texture = item.platform === "wechat" && block.purpose === "background" && block.backgroundChars != null;
    const at = texture ? -1 : ctx.gallery.push({ url: block.url, width: block.width, height: block.height, alt: block.alt }) - 1;
    const figure = el("figure", "fig");
    if (item.platform === "wechat" && block.purpose === "background") figure.classList.add("source-background");
    if (texture) {
      figure.dataset.texture = String(block.backgroundChars);
      figure.setAttribute("aria-hidden", "true");
    }
    let retryOnce = item.platform === "wechat";
    const draw = () => {
      const open = texture ? el("div", "fig-btn") : button("fig-btn", null, () => viewer(ctx.gallery, at), { "aria-label": `查看大图 ${at + 1}` });
      const image = el("img");
      image.alt = texture ? "" : block.alt && block.alt !== "图片" ? block.alt : `配图 ${at + 1}`;
      image.loading = ctx.eager-- > 0 ? "eager" : "lazy";
      image.decoding = "async";
      if (block.width && block.height) {
        image.width = block.width;
        image.height = block.height;
        image.style.aspectRatio = `${block.width} / ${block.height}`;
        // 原图比版心窄时按原尺寸显示，不放大小图标和分隔线。
        const width = item.platform === "wechat" && block.displayWidth ? Math.min(block.width, block.displayWidth) : block.width;
        if (!texture) open.style.maxWidth = `${width}px`;
        if (block.height / block.width > 2.2) figure.classList.add("tall");
      }
      if (block.mediaType === "image/gif") figure.classList.add("gif");
      image.addEventListener("load", () => figure.classList.add("loaded"), { once: true });
      image.addEventListener("error", () => {
        if (retryOnce) {
          retryOnce = false;
          setTimeout(() => { if (image.isConnected) draw(); }, 800);
          return;
        }
        figure.replaceChildren(notice(item, { kind: "image", title: "图片加载失败", text: "可能是网络波动或资源已过期", retry: draw, compact: true }));
      }, { once: true });
      image.src = block.url;
      open.append(image);
      figure.replaceChildren(open);
    };
    draw();
    figure.dataset.mediaId = block.mediaId || "";
    return figure;
  }

  function videoFigure(item, block, hero = false) {
    if (block.availability !== "ready" || !block.url) {
      const card = pendingNote(item, block);
      if (hero) card.classList.add("hero");
      if (block.poster) {
        const image = el("img");
        image.alt = "原文视频海报";
        image.loading = "lazy";
        image.addEventListener("error", () => image.remove(), { once: true });
        image.src = block.poster;
        return el("figure", "video-preview", image, card);
      }
      return card;
    }
    const figure = el("figure", hero ? "vid hero" : "vid");
    const draw = () => {
      const video = el("video");
      Object.assign(video, { controls: true, playsInline: true, preload: "metadata", src: block.url });
      if (block.poster) video.poster = block.poster;
      video.setAttribute("playsinline", "");
      if (block.width && block.height) { video.width = block.width; video.height = block.height; video.style.aspectRatio = `${block.width} / ${block.height}`; }
      video.setAttribute("aria-label", "原文视频");
      video.addEventListener("error", () => figure.replaceChildren(notice(item, { kind: "video", title: "视频加载失败", text: "可能是网络波动或资源已过期", retry: draw })), { once: true });
      figure.replaceChildren(video);
    };
    draw();
    figure.dataset.mediaId = block.mediaId || "";
    return figure;
  }

  function media(item, block, ctx) {
    return block.type === "video" ? videoFigure(item, block) : imageFigure(item, block, ctx);
  }

  // ── 段落与结构 ──
  function tableNode(entry) {
    const wrap = el("div", "table-wrap");
    wrap.tabIndex = 0;
    wrap.setAttribute("role", "region");
    wrap.setAttribute("aria-label", "表格，可左右滑动");
    const table = el("table");
    const row = (cells, head) => {
      const tr = el("tr");
      for (const cell of cells) {
        const node = el(cell?.header || head ? "th" : "td");
        if (head) node.scope = "col";
        if (cell?.paragraphs) {
          for (const block of cell.paragraphs) node.append(rich(el("div"), block));
        } else if (cell) rich(node, cell);
        tr.append(node);
      }
      return tr;
    };
    if (entry.head.length) table.append(el("thead", null, ...entry.head.map((cells) => row(cells, true))));
    table.append(el("tbody", null, ...entry.body.map((cells) => row(cells, false))));
    wrap.append(table);
    return wrap;
  }

  // 底纹只覆盖和原网页字数完全一致的相邻块。出现合并段落等歧义时保留窄分隔图。
  function placeTextures(prose) {
    for (const figure of [...prose.querySelectorAll(":scope > .fig[data-texture]")].reverse()) {
      let remaining = Number(figure.dataset.texture);
      if (!remaining) continue;
      const content = [];
      for (let node = figure.nextElementSibling; node && remaining > 0 && content.length < 200; node = node.nextElementSibling) {
        if (node.matches(".vid,.media-note,.texture-panel")) break;
        if (!node.matches(".fig")) remaining -= Array.from(originalText(node).replace(/\s/g, "")).length;
        content.push(node);
      }
      if (remaining !== 0) continue;
      const panel = el("section", "texture-panel");
      figure.before(panel);
      panel.append(figure, ...content);
    }
  }

  // 段落、表格、列表等按阅读计划排进 prose；非原文版式时去掉与标题重复的首段。
  function proseOf(item, article, blocks, heading, ctx) {
    const ordered = article.layout === "original" || article.layout === "reconstructed";
    const prose = el("div", "prose");
    let sawText = false;
    for (const entry of planBlocks(blocks, article.layout)) {
      if (entry.kind === "media") prose.append(media(item, entry.block, ctx));
      else if (entry.kind === "group") {
        prose.append(el("div", "figures-head", `${entry.label} · ${entry.items.length}`));
        prose.append(...groupMedia(item, entry.items, ctx));
      } else if (entry.kind === "table") prose.append(tableNode(entry));
      else if (entry.kind === "list") prose.append(el(entry.ordered ? "ol" : "ul", null, ...entry.items.map((block) => rich(el("li"), block))));
      else if (entry.kind === "quote") prose.append(el("blockquote", null, ...entry.items.map((block) => rich(el("p"), block))));
      else if (entry.kind === "divider") {
        const rule = el("hr");
        if (entry.block.id) rule.dataset.pid = entry.block.id;
        prose.append(rule);
      }
      else if (entry.kind === "heading") prose.append(rich(el(`h${Math.min(entry.block.level + 1, 6)}`), entry.block));
      else if (entry.kind === "caption") prose.append(rich(el("p", "caption"), entry.block));
      else {
        // 抖音、X 等的标题常就是正文首段，非原文版式时避免重复展示。
        const raw = entry.block.text.trim();
        const repeated = !ordered && !sawText && heading.length >= 12 && raw.startsWith(heading.trim());
        const value = repeated ? continuation(raw.slice(heading.trim().length)) : null;
        if (repeated && !value) {
          if (globalThis.privateReader) {
            const full = rich(el("p"),entry.block);
            full.hidden = true;
            prose.append(full);
          }
          continue;
        }
        // 旧版正文有时用普通段落写明图源。只给图片后紧邻的短署名加图注样式。
        const credit = item.platform === "wechat" && ordered
          && prose.lastElementChild?.classList.contains("fig") && raw.length <= 140
          && /^(?:图片来源|图源|图片版权|摄影|供图|图注|Photo credit)\s*[：:]/i.test(raw);
        prose.append(rich(el("p", credit ? "caption" : null), entry.block, value));
        sawText = true;
      }
    }
    if (!readable(article.blocks)) {
      const empty = stateBlock({ title: "暂无可展示的正文", text: item.sourceUrl ? "中台还没有留存这篇内容的正文或媒体，可以到原文阅读。" : "中台还没有留存这篇内容的正文或媒体。", inline: true });
      if (item.sourceUrl) empty.append(sourceLink(item, "btn small ghost", `去${where(item)}阅读原文`, icon("external")));
      prose.append(empty);
    }
    if (item.platform === "wechat" && ordered) placeTextures(prose);
    return prose;
  }

  function ending(item, article) {
    const label = `来源：${platforms.get(item.platform) || "未知平台"}${item.author ? ` · ${item.author}` : ""}`;
    const source = sourceLink(item, "source-link", label, icon("external")) || label;
    return [el("div", "end", "完"), el("p", "source-line", source, article.version > 1 ? ` · 第 ${article.version} 版` : "")];
  }

  const isNote = (item, article) => item.platform === "xiaohongshu" && article.blocks.some((block) => block.type === "image");

  function render(item, article) {
    if (isNote(item, article)) return renderNote(item, article);
    who.replaceChildren(byline(item).firstChild, el("span", null, item.author || platforms.get(item.platform) || ""));
    const ctx = { gallery: [], eager: 2 };
    const box = el("article", "article");
    const heading = displayTitle(item);
    const title = el("h1", heading.length > 48 ? "long" : null, heading);
    title.tabIndex = -1;
    let blocks = article.blocks;

    // 抖音（以及没有图片的小红书视频笔记）视频放在最前；其余平台按 content_blocks 顺序。
    let hero = null;
    if (["douyin", "xiaohongshu"].includes(item.platform) && article.layout !== "original" && blocks.some((block) => block.type === "video")) {
      const first = blocks.find((block) => block.type === "video");
      hero = videoFigure(item, first, true);
      blocks = blocks.filter((block) => block !== first);
    } else {
      const cover = headImage(article);
      if (cover) {
        const figure = imageFigure(item, { ...cover, alt: cover.alt || "原封面" }, ctx);
        figure.classList.add("head");
        hero = figure;
      }
    }
    if (hero) box.append(hero);

    const meta = byline(item, { time: fullTime(item) });
    addOriginal(meta, item);
    box.append(title, meta);
    const facts = mediaFacts(article);
    const estimate = readingEstimate(article);
    if (estimate) facts.unshift(estimate);
    if (article.previewChars != null) {
      const scope = article.previewChars ? `原文网页仅展示前 ${article.previewChars} 字` : "原文网页仅提供预览";
      facts.push(article.continued ? `${scope}，后文沿用已保存的文字` : scope);
      if (article.reconstructedSlots) facts.push(`${article.reconstructedSlots} 处配图位置根据图注和版式推定`);
      if (article.unplacedSlots) facts.push(`${article.unplacedSlots} 处配图尚未定位`);
    } else if (article.contentStatus === "partial") facts.push("部分媒体暂不可读");
    if (facts.length) box.append(el("div", "read-facts", ...facts.map((fact) => el("span", null, fact))));
    box.append(summaryEntry(item));
    box.append(proseOf(item, article, blocks, heading, ctx), ...ending(item, article));
    body.replaceChildren(box);
    title.focus({ preventScroll: true });
  }

  // 小红书笔记：图集贴顶，在详情页内直接左右翻；作者常驻顶栏；标题、描述、时间、AI 摘要在图下。
  // 图片严格按 content_blocks 顺序，封面不另外展示（gallery 封面就是正文第一张）。
  // 未归档或处理中的图片在原位置显示为卡片，页码与接口图片数一致。
  function renderNote(item, article) {
    page.classList.add("xhs-note");
    const name = item.author || platforms.get(item.platform) || "作者";
    who.replaceChildren(el("span", "who-avatar", Array.from(name)[0]), el("span", null, name), platformBadge(item.platform));
    const ctx = { gallery: [], eager: 2 };
    const heading = displayTitle(item);
    const title = el("h1", heading.length > 48 ? "long" : null, heading);
    title.tabIndex = -1;

    const entries = article.blocks.filter((block) => block.type === "image").map((block) => ({
      url: block.url, width: block.width, height: block.height, alt: block.alt, ready: block.availability === "ready" && Boolean(block.url), block }));
    const ready = entries.filter((entry) => entry.ready);
    const key = `${item.id}@${article.version}`;
    const memory = recall(key);
    activeGallery?.destroy();
    const gallery = createGallery(entries, {
      start: memory?.i ?? 0, ratio: memory?.r, label: heading,
      note: (entry) => mediaNote(item, entry.block),
      // 全屏查看只含可读的图；退出时回到查看器里停留的那一张。
      onOpen: (at) => viewer(ready, Math.max(0, ready.indexOf(entries[at])), {
        onClose: (shown) => { const back = entries.indexOf(ready[shown]); if (back >= 0) gallery.go(back, { instant: true }); },
      }),
      onChange: (at) => remember(key, { i: at }),
      onRatio: (ratio) => remember(key, { r: ratio }),
    });
    activeGallery = gallery;

    const info = el("div", "note-info", title);
    const prose = proseOf(item, article, article.blocks.filter((block) => block.type !== "image"), heading, ctx);
    if (prose.childElementCount) info.append(prose);
    const meta = el("p", "note-meta");
    const time = fullTime(item);
    if (time) {
      const stamp = el("time", null, time);
      if (item.displayTime) stamp.dateTime = item.displayTime;
      meta.append(stamp);
    }
    const estimate = readingEstimate(article);
    if (estimate) meta.append(el("span", null, estimate));
    if (article.contentStatus === "partial") meta.append(el("span", "warn", "部分图片暂不可读"));
    addOriginal(meta, item);
    if (meta.childElementCount) info.append(meta);
    info.append(summaryEntry(item));
    body.replaceChildren(el("article", "article note-article", gallery.node, info, ...ending(item, article)));
    title.focus({ preventScroll: true });
  }

  function summaryEntry(item) {
    const entry = button("ai-entry", [el("i", "spark", icon("spark")), el("span", null, el("b", null, "AI 摘要"), el("small", null, "查看当前版本已发布的摘要")), icon("chevronRight")],
      () => onSummary(current || item));
    const fusion = document.querySelector('meta[name="reader-fusion"]')?.content;
    if (document.querySelector('meta[name="reader-summary"]')?.content === "live") {
      const video = item.blocks?.some(block => block.type === "video") || item.videoCount > 0;
      entry.querySelector("small").textContent = item.platform === "x"
        ? "点击实时生成 · 按本帖权限使用材料"
        : video
        ? "点击实时生成 · 复用已有结果，按需确认原片分析"
        : "点击实时生成 · 仅本页可见，不保存";
    } else if (fusion === "manual") {
      entry.querySelector("small").textContent = "第 " + item.version + " 版 · 手动分析或查看正式摘要";
    } else if (fusion === "simulation") {
      const tag=item.analysisPreview;
      entry.querySelector("small").textContent="第 "+item.version+" 版 · "+(tag?"模拟摘要 · "+tag.coverage_label:"查看模拟预览或正式摘要");
    }
    entry.querySelector(".spark").style.fontStyle = "normal";
    return entry;
  }

  let lastLoad = null;
  function reload() {
    if (lastLoad) void load(lastLoad.item, window.scrollY, lastLoad.version);
  }

  async function load(item, scrollTop = 0, version) {
    request?.abort();
    request = new AbortController();
    const { signal } = request;
    lastLoad = { item, version };
    current = { ...item };
    updateOriginal(null);
    activeGallery?.destroy();
    activeGallery = null;
    page.classList.remove("xhs-note");
    listen.classList.toggle("on", listeningId() === item.id);
    page.classList.remove("scrolled");
    fabs.classList.remove("tucked");
    pop.hidden = true;
    who.replaceChildren();
    body.replaceChildren(el("article", "article", el("h1", null, displayTitle(item)), byline(item, { time: fullTime(item) }),
      stateBlock({ text: "正在加载正文…", busy: true, inline: true })));
    if (!scrollTop) window.scrollTo(0, 0);
    try {
      const article = await readArticle(item.id, { version, signal });
      if (signal.aborted) return;
      current = { ...item, ...article, analysisPreview: item.version===article.version?item.analysisPreview:null, author: article.author || item.author, title: article.title || item.title,
        displayTime: item.displayTime || article.displayTime, dateOnly: item.dateOnly ?? article.dateOnly,
        precision: item.precision ?? article.precision,
        sourceUrl: article.sourceUrl || (item.version === article.version ? item.sourceUrl : "") || "",
        preview: item.preview || article.bodyText.slice(0, 120) };
      updateOriginal(current);
      const privateState = globalThis.privateReader?.prepare(current);
      render(current, article);
      globalThis.privateReader?.open(body, current, signal, privateState);
      if (scrollTop) window.scrollTo(0, scrollTop);
      globalThis.community?.track?.(body,current,signal);
    } catch (error) {
      if (signal.aborted) return;
      const problem = articleError(error, version);
      body.replaceChildren(stateBlock({ title: problem.title, text: problem.text,
        action: problem.retry ? "重试" : version ? "查看当前版本" : null,
        onAction: problem.retry ? () => load(item, 0, version) : () => load(item) }));
    }
  }

  // 企业广场演示文章：不请求接口，直接排版。
  function openDemo(story) {
    request?.abort();
    current = null;
    updateOriginal(null);
    activeGallery?.destroy();
    activeGallery = null;
    page.classList.remove("scrolled", "xhs-note");
    who.replaceChildren(el("span", null, story.author));
    const box = el("article", "article", el("h1", null, story.title),
      el("div", "byline", platformBadge("demo"), el("b", null, story.author), el("span", "dot", "·"), el("span", null, `${story.source} · 演示数据`)));
    const prose = el("div", "prose");
    for (const paragraph of story.body) prose.append(el("p", null, paragraph));
    box.append(prose, el("div", "end", "完"), el("p", "source-line", "企业广场演示内容"));
    body.replaceChildren(box);
    window.scrollTo(0, 0);
  }

  return {
    open: load,
    openDemo,
    close() { request?.abort(); },
    current: () => current,
    setListening(active) { listen.classList.toggle("on", active); },
  };
}

function readingPanel() {
  const panel = el("div", "aa-pop");
  panel.hidden = true;
  const root = document.documentElement;
  const sizes = el("div", "seg");
  ["小", "标准", "大"].forEach((label, index) => sizes.append(button(null, label, () => {
    root.dataset.readingSize = String(index);
    localStorage.setItem("lingkuan.mobile.reading-size.v2", String(index));
    paint();
  })));
  const themes = el("div", "seg");
  [["light", "浅色"], ["dark", "暗灰"]].forEach(([value, label]) => themes.append(button(null, label, () => {
    document.dispatchEvent(new CustomEvent("theme-change", { detail: value }));
    paint();
  })));
  function paint() {
    const size = Number(root.dataset.readingSize ?? 1);
    [...sizes.children].forEach((node, index) => node.setAttribute("aria-pressed", String(index === size)));
    [...themes.children].forEach((node, index) => node.setAttribute("aria-pressed", String((index === 1) === (root.dataset.theme === "dark"))));
  }
  paint();
  document.addEventListener("theme-applied", paint);
  panel.append(el("h4", null, "字号"), sizes, el("h4", null, "主题"), themes);
  return panel;
}
