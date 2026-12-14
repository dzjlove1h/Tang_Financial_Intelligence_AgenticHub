// 文章详情：整页长文阅读，按 /v2 的 content_blocks 顺序排版段落、图片、视频。
// 没有正文但有图片或视频的文章照常展示媒体。顶部只有返回 / 账号 / 字号，原文入口只在右下角「原」。
import { readArticle } from "./data.mjs";
import { button, byline, displayTitle, el, errorText, fullTime, icon, platformBadge, platforms, stateBlock, toast } from "./ui.mjs";

// 标题在句中被截断时，余下的正文以省略号衔接。
function continuation(rest) {
  const trimmed = rest.replace(/^\s+/, "");
  if (!trimmed || /^[，。,.!！?？；;]/.test(trimmed)) return trimmed.replace(/^[，。,.!！?？；;\s]+/, "");
  return `…${trimmed}`;
}

const mediaNote = {
  pending: "正在归档，稍后可在这里查看",
  reference_only: "未归档到中台，可点「原」到原文查看",
  unavailable: "暂不可用",
};

export function createReader(page, { onBack, onSummary, onListen, viewer, listeningId = () => null }) {
  let request;
  let current;
  let lastY = 0;

  const who = el("div", "who");
  const progress = el("i", "progress");
  const aa = button("icon-btn", el("span", null, "Aa"), () => { pop.hidden = !pop.hidden; }, { "aria-label": "阅读设置" });
  aa.firstChild.style.cssText = "font:600 16px/1 var(--sans)";
  const top = el("header", "topbar", button("icon-btn", icon("back"), onBack, { "aria-label": "返回" }), who, aa, progress);
  const pop = readingPanel();
  const body = el("div");
  const listen = button("fab", "听", () => current && onListen(current), { "aria-label": "听这篇文章" });
  const original = button("fab", "原", openOriginal, { "aria-label": "打开原文" });
  const comment = button("fab", "评", () => toast("评论暂未开放"), { "aria-label": "评论（暂未开放）", "aria-disabled": "true" });
  const fabs = el("div", "fab-bar", listen, original, comment);
  fabs.setAttribute("role", "group");
  fabs.setAttribute("aria-label", "文章操作");
  page.append(top, pop, body, fabs);

  function openOriginal() {
    if (current?.sourceUrl) window.open(current.sourceUrl, "_blank", "noopener,noreferrer");
    else toast("这篇内容暂无原文链接");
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

  // 媒体块
  function imageBlock(block, index, gallery) {
    if (block.availability !== "ready" || !block.url) {
      return el("div", "figure broken", icon("doc"), `图片${mediaNote[block.availability] || mediaNote.unavailable}`);
    }
    const box = button("figure", null, () => viewer(gallery, gallery.indexOf(block.url)), { "aria-label": `查看配图 ${index + 1}` });
    const image = el("img");
    image.alt = `配图 ${index + 1}`;
    image.loading = "lazy";
    image.decoding = "async";
    image.addEventListener("load", () => { box.style.minHeight = "0"; }, { once: true });
    image.addEventListener("error", () => { box.classList.add("broken"); box.replaceChildren("这张配图暂不可用"); }, { once: true });
    image.src = block.url;
    box.append(image);
    return box;
  }

  function videoBlock(block, item, hero) {
    if (block.availability === "ready" && block.url) {
      const video = el("video", hero ? "video hero" : "video");
      Object.assign(video, { controls: true, playsInline: true, preload: "metadata", src: block.url });
      video.setAttribute("aria-label", "原文视频");
      return video;
    }
    const where = platforms.get(item.platform) || "原站";
    const card = el("div", hero ? "video-card hero" : "video-card",
      el("span", "play-ring", icon("play")),
      el("b", null, block.availability === "pending" ? "视频归档中" : block.availability === "reference_only" ? `视频在${where}` : "视频暂不可用"),
      el("small", null, block.availability === "pending" ? "归档完成后可在这里直接播放" : "可点「原」打开原视频观看"));
    if (block.availability !== "pending" && item.sourceUrl) card.append(button("btn small", [icon("external"), `去${where}观看`], openOriginal));
    return card;
  }

  function render(item, article) {
    who.replaceChildren(byline(item).firstChild, el("span", null, item.author || platforms.get(item.platform) || ""));
    const blocks = article.blocks;
    const gallery = blocks.filter((block) => block.type === "image" && block.availability === "ready" && block.url).map((block) => block.url);
    const box = el("article", "article");
    const heading = displayTitle(item);
    const title = el("h1", heading.length > 48 ? "long" : null, heading);
    title.tabIndex = -1;

    // 小红书：图片在前做轮播；抖音：视频在前。其余平台按原文顺序图文穿插。
    let rest = blocks;
    let hero = null;
    if (item.platform === "xiaohongshu" && gallery.length) {
      hero = carousel(gallery, viewer);
      rest = blocks.filter((block) => !(block.type === "image" && block.availability === "ready"));
    } else if (item.platform === "douyin" && blocks.some((block) => block.type === "video")) {
      const first = blocks.find((block) => block.type === "video");
      hero = videoBlock(first, item, true);
      rest = blocks.filter((block) => block !== first);
    }
    if (hero) {
      box.append(hero);
      title.style.marginTop = "16px";
    }
    box.append(title, byline(item, { time: fullTime(item) }), summaryEntry(item));

    const prose = el("div", "prose");
    let imageIndex = 0;
    let sawText = false;
    let dividerShown = false;
    for (const block of rest) {
      if (block.type === "paragraph") {
        // 抖音、X 的标题常就是正文首段，避免重复展示。
        const text = !sawText && heading.length >= 12 && block.text.trim().startsWith(heading.trim())
          ? continuation(block.text.trim().slice(heading.trim().length)) : block.text;
        if (!text.trim()) continue;
        prose.append(el("p", null, text));
        sawText = true;
      } else if (block.type === "image") {
        // v1 兜底时配图都在文末，加一条分隔；v2 按原文位置穿插，不加。
        if (article.via === "v1" && sawText && !dividerShown) {
          prose.append(el("div", "figures-head", `原文配图 · ${gallery.length}`));
          dividerShown = true;
        }
        prose.append(imageBlock(block, imageIndex++, gallery));
      } else if (block.type === "video") {
        prose.append(videoBlock(block, item, false));
      }
    }
    if (!blocks.length) prose.append(el("p", "empty-body", "这篇内容暂无可展示的正文或媒体，可点右下角「原」查看原文。"));
    box.append(prose);
    if (article.via === "v1") box.append(el("p", "note", "当前为旧版详情接口数据，图文穿插位置和视频以 v2 接口为准"));
    box.append(el("div", "end", "完"), el("p", "source-line", `来源：${platforms.get(item.platform) || "未知平台"}${item.author ? ` · ${item.author}` : ""}`));
    body.replaceChildren(box);
    title.focus({ preventScroll: true });
  }

  function summaryEntry(item) {
    const entry = button("ai-entry", [el("i", "spark", icon("spark")), el("span", null, el("b", null, "AI 摘要"), el("small", null, "点击即时生成，30 秒读懂要点")), icon("chevronRight")],
      () => onSummary(current || item));
    entry.querySelector(".spark").style.fontStyle = "normal";
    return entry;
  }

  async function load(item, scrollTop = 0) {
    request?.abort();
    request = new AbortController();
    const { signal } = request;
    current = { ...item };
    listen.classList.toggle("on", listeningId() === item.id);
    page.classList.remove("scrolled");
    fabs.classList.remove("tucked");
    pop.hidden = true;
    who.replaceChildren();
    body.replaceChildren(el("article", "article", el("h1", null, displayTitle(item)), byline(item, { time: fullTime(item) }),
      stateBlock({ text: "正在加载正文…", busy: true, inline: true })));
    window.scrollTo(0, 0);
    try {
      const article = await readArticle(item.id, signal);
      if (signal.aborted) return;
      current = { ...item, ...article, author: article.author || item.author, title: article.title || item.title,
        displayTime: item.displayTime || article.displayTime, dateOnly: item.dateOnly ?? article.dateOnly,
        preview: item.preview || article.bodyText.slice(0, 120) };
      render(current, article);
      if (scrollTop) window.scrollTo(0, scrollTop);
    } catch (error) {
      if (signal.aborted) return;
      body.replaceChildren(stateBlock({ title: "正文没有加载出来", text: errorText(error), action: "重试", onAction: () => load(item) }));
    }
  }

  // 企业广场演示文章：不请求接口，直接排版。
  function openDemo(story) {
    request?.abort();
    current = null;
    page.classList.remove("scrolled");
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

export function carousel(images, viewer, start = 0) {
  const wrap = el("div", "carousel");
  const track = el("div", "carousel-track");
  const count = el("span", "carousel-count", `${start + 1}/${images.length}`);
  const dots = el("div", "carousel-dots");
  images.forEach((url, index) => {
    const slide = button(null, null, viewer ? () => viewer(images, index) : null, { "aria-label": `查看配图 ${index + 1}` });
    const image = el("img");
    image.alt = `配图 ${index + 1}`;
    image.loading = index < 2 ? "eager" : "lazy";
    image.src = url;
    slide.append(image);
    track.append(slide);
    if (images.length <= 12) dots.append(el("i", index === start ? "on" : null));
  });
  track.addEventListener("scroll", () => {
    const index = Math.round(track.scrollLeft / Math.max(1, track.clientWidth));
    count.textContent = `${index + 1}/${images.length}`;
    [...dots.children].forEach((dot, at) => dot.classList.toggle("on", at === index));
  }, { passive: true });
  wrap.append(track);
  if (images.length > 1) wrap.append(count);
  if (images.length > 1 && dots.childElementCount) wrap.append(dots);
  if (start) requestAnimationFrame(() => { track.scrollLeft = start * track.clientWidth; });
  return wrap;
}
