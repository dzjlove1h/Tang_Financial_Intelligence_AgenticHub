// 图集轮播：详情页内直接左右翻页，不必先进全屏。
// 触屏只接管横向手势（touch-action: pan-y），纵向仍滚动页面；拖动跟手，松手吸附，首尾有阻尼。
// 鼠标可按住拖动、点两侧箭头、方向键或触控板横扫；单击图片进入全屏查看。
// 舞台高度按首张图的比例定下后不再变化，其余图在舞台内完整显示（contain），翻页时页面不跳动。
// 只预载当前和前后相邻的图片，其余翻到附近再加载。
import { button, el, icon } from "./ui.mjs";

const MEMORY_KEY = globalThis.tangMember
  ? "lingkuan.mobile.gallery.v1." + tangMember.org_id + "." + tangMember.user_id
  : "lingkuan.mobile.gallery.v1";
const MEMORY_LIMIT = 60;
const DOTS = 7;
const SLOP = 8;          // 判定手势方向前允许的抖动
const EDGE_DAMP = 0.32;  // 首尾继续拖动时的阻尼
const FLICK_PX = 32;     // 快速轻扫至少要移动这么远才翻页，避免手抖误翻
const MIN_RATIO = 0.56;  // 舞台高宽比下限（约 16:9 横图）
const MAX_RATIO = 2.4;

// 动态圆点：最多显示 max 颗，当前页尽量居中；窗口外还有页的一侧，边缘两颗依次缩小。
export function dotWindow(total, index, max = DOTS) {
  if (total <= max) return { start: 0, sizes: Array.from({ length: total }, () => 1) };
  const start = Math.min(Math.max(0, index - Math.floor(max / 2)), total - max);
  const moreLeft = start > 0;
  const moreRight = start + max < total;
  const sizes = Array.from({ length: total }, (_, at) => {
    if (at < start || at >= start + max) return 0;
    const left = at - start;
    const right = start + max - 1 - at;
    if ((moreLeft && left === 0) || (moreRight && right === 0)) return 0.45;
    if ((moreLeft && left === 1) || (moreRight && right === 1)) return 0.7;
    return 1;
  });
  return { start, sizes };
}

export const clampRatio = (ratio) => (Number.isFinite(ratio) && ratio > 0 ? Math.min(MAX_RATIO, Math.max(MIN_RATIO, ratio)) : null);

// 按「文章 ID@版本」记住上次停留的图片和舞台比例，最多保留最近 MEMORY_LIMIT 篇。
export function recall(key, storage = globalThis.localStorage) {
  try {
    const value = JSON.parse(storage?.getItem(MEMORY_KEY) || "{}")[key];
    return value && Number.isSafeInteger(value.i) && value.i >= 0 ? { i: value.i, r: clampRatio(value.r) } : null;
  } catch { return null; }
}

export function remember(key, value, storage = globalThis.localStorage) {
  try {
    const all = JSON.parse(storage?.getItem(MEMORY_KEY) || "{}");
    all[key] = { ...all[key], ...value, t: Date.now() };
    const kept = Object.entries(all).sort((a, b) => (b[1].t || 0) - (a[1].t || 0)).slice(0, MEMORY_LIMIT);
    storage?.setItem(MEMORY_KEY, JSON.stringify(Object.fromEntries(kept)));
  } catch { /* 隐私模式或配额已满时不记忆 */ }
}

/**
 * entries：[{ url, width, height, alt, ready }]，顺序即接口 content_blocks 中图片的顺序。
 * ready=false 的项由 note(entry) 画成卡片，占位不跳过，页码与接口图片数一致。
 */
export function createGallery(entries, { start = 0, ratio = null, label = "图集", note, onOpen, onChange, onRatio } = {}) {
  const total = entries.length;
  let index = Math.min(Math.max(0, start), Math.max(0, total - 1));
  let stageRatio = clampRatio(ratio);
  let drag = null;
  let handled = false;  // 这次按下已拖动或已按点按处理：随后浏览器补发的 click 忽略
  const TAP_MS = 600;   // 超过这个时长算长按（留给系统的保存图片等菜单），不打开大图

  const wrap = el("section", "gallery");
  wrap.setAttribute("aria-roledescription", "图集");
  wrap.setAttribute("aria-label", total > 1 ? `${label}，共 ${total} 张` : label);
  const stage = el("div", "g-stage");
  const viewport = el("div", "g-viewport");
  viewport.tabIndex = 0;
  viewport.setAttribute("aria-label", total > 1 ? "图片，左右方向键翻页，回车查看大图" : "图片，回车查看大图");
  const track = el("div", "g-track");
  const count = el("span", "g-count");
  count.setAttribute("aria-hidden", "true");
  const prev = button("g-nav g-prev", icon("back"), () => go(index - 1), { "aria-label": "上一张" });
  const next = button("g-nav g-next", icon("chevronRight"), () => go(index + 1), { "aria-label": "下一张" });
  const live = el("span", "sr");
  live.setAttribute("aria-live", "polite");
  const strip = el("div", "g-dots-strip");
  const dots = el("div", "g-dots", el("div", "g-dots-win", strip));
  dots.setAttribute("aria-hidden", "true");

  const slides = entries.map((entry, at) => {
    const node = el("div", "g-slide");
    node.setAttribute("role", "group");
    node.setAttribute("aria-roledescription", "图片");
    node.setAttribute("aria-label", `第 ${at + 1} 张，共 ${total} 张`);
    node.dataset.state = entry.ready ? "idle" : "note";
    if (!entry.ready && note) node.append(note(entry));
    track.append(node);
    strip.append(el("i"));
    return { entry, node, started: false };
  });

  viewport.append(track);
  stage.append(viewport);
  if (total > 1) stage.append(count, prev, next);
  wrap.append(stage);
  if (total > 1) wrap.append(dots);
  wrap.append(live);
  // 舞台比例：记忆值 → 接口给出的首张尺寸 → 首张加载完成后的实际尺寸（之前先按 3:4 占位）。
  if (!stageRatio) {
    const sized = entries.find((entry) => entry.ready && entry.width && entry.height);
    stageRatio = sized ? clampRatio(sized.height / sized.width) : null;
  }
  applyRatio(stageRatio || 4 / 3, false);

  function applyRatio(value, notify = true) {
    stage.style.setProperty("--g-ratio", String(Math.round(value * 1000) / 1000));
    if (notify) onRatio?.(value);
  }

  // ── 图片加载：当前与相邻页优先，失败只影响这一张 ──
  function draw(at) {
    const slide = slides[at];
    const { entry, node } = slide;
    const image = el("img", "g-img");
    image.alt = entry.alt && entry.alt !== "图片" ? entry.alt : `配图 ${at + 1}`;
    image.decoding = "async";
    image.draggable = false;
    if (at === index) image.fetchPriority = "high";
    if (entry.width && entry.height) { image.width = entry.width; image.height = entry.height; }
    image.addEventListener("load", () => {
      node.dataset.state = "loaded";
      // 接口的 width / height 可能为空：用实际像素补齐，供全屏查看器和舞台比例使用。
      if (!entry.width || !entry.height) { entry.width = image.naturalWidth; entry.height = image.naturalHeight; }
      const natural = image.naturalHeight / Math.max(1, image.naturalWidth);
      if (!stageRatio) { stageRatio = clampRatio(natural); applyRatio(stageRatio); }
      node.classList.toggle("tall", natural > stageRatio * 1.35);
    }, { once: true });
    image.addEventListener("error", () => {
      node.dataset.state = "failed";
      const retry = button("btn small", [icon("refresh"), "重试"], () => draw(at));
      node.replaceChildren(el("div", "g-failed", el("span", null, "这张图没有加载出来"), retry));
    }, { once: true });
    node.dataset.state = "loading";
    image.src = entry.url;
    node.replaceChildren(image, el("span", "g-tall", "长图，点开查看"));
    slide.started = true;
  }

  function preload() {
    for (const at of [index, index + 1, index - 1]) {
      const slide = slides[at];
      if (slide && slide.entry.ready && !slide.started) draw(at);
    }
  }

  // ── 位置与指示 ──
  function paint(offset = 0) {
    track.style.transform = `translate3d(calc(${-index * 100}% + ${Math.round(offset)}px), 0, 0)`;
  }

  function sync(announce) {
    count.textContent = `${index + 1}/${total}`;
    prev.disabled = index === 0;
    next.disabled = index === total - 1;
    slides.forEach((slide, at) => slide.node.setAttribute("aria-hidden", String(at !== index)));
    const { start: from, sizes } = dotWindow(total, index);
    strip.style.transform = `translateX(${-from * 12}px)`;
    [...strip.children].forEach((dot, at) => {
      dot.classList.toggle("on", at === index);
      dot.style.setProperty("--s", String(sizes[at]));
    });
    dots.firstChild.style.width = `${Math.min(total, DOTS) * 12}px`;
    if (announce) live.textContent = `第 ${index + 1} 张，共 ${total} 张`;
    preload();
  }

  function go(target, { instant = false } = {}) {
    const to = Math.min(Math.max(0, target), total - 1);
    const changed = to !== index;
    index = to;
    if (instant) {
      wrap.classList.add("dragging");
      paint();
      void track.offsetWidth;
      wrap.classList.remove("dragging");
    } else paint();
    sync(changed);
    if (changed) onChange?.(index);
  }

  // ── 手势：先判断方向，横向才接管；纵向交给页面滚动 ──
  // 点按在 pointerup 时自己判定：连续滑动后浏览器有时不再合成 click，不能依赖它。
  viewport.addEventListener("pointerdown", (event) => {
    handled = false;
    drag = null;
    if ((event.pointerType === "mouse" && event.button !== 0) || event.target.closest("button, a")) return;
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, t: event.timeStamp, axis: null, offset: 0, samples: [{ x: event.clientX, t: event.timeStamp }] };
  });
  viewport.addEventListener("pointermove", (event) => {
    if (!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!drag.axis) {
      if (Math.abs(dx) < SLOP && Math.abs(dy) < SLOP) return;
      // 纵向（或只有一张时的任何移动）都不是翻页，也不再算点按。
      drag.axis = Math.abs(dx) > Math.abs(dy) && total > 1 ? "x" : "none";
      if (drag.axis === "none") return;
      viewport.setPointerCapture?.(event.pointerId);
      wrap.classList.add("dragging");
    }
    if (drag.axis !== "x") return;
    event.preventDefault();
    const atEdge = (index === 0 && dx > 0) || (index === total - 1 && dx < 0);
    drag.offset = atEdge ? dx * EDGE_DAMP : dx;
    drag.samples.push({ x: event.clientX, t: event.timeStamp });
    if (drag.samples.length > 6) drag.samples.shift();
    paint(drag.offset);
  });
  const release = (event, cancelled) => {
    if (!drag || event.pointerId !== drag.id) return;
    const done = drag;
    drag = null;
    if (!done.axis) {
      if (!cancelled && event.type === "pointerup" && event.timeStamp - done.t < TAP_MS) { handled = true; open(); }
      return;
    }
    if (done.axis !== "x") return;
    wrap.classList.remove("dragging");
    handled = true;
    if (cancelled) { paint(); return; }
    const first = done.samples[0];
    const last = done.samples[done.samples.length - 1];
    const velocity = (last.x - first.x) / Math.max(1, last.t - first.t);  // px/ms
    const width = viewport.clientWidth || 1;
    const dx = event.clientX - done.x;
    let target = index;
    if (Math.abs(dx) > width * 0.18 || (Math.abs(velocity) > 0.45 && Math.abs(dx) > FLICK_PX && Math.sign(velocity) === Math.sign(dx))) target = index + (dx < 0 ? 1 : -1);
    go(target);
  };
  viewport.addEventListener("pointerup", (event) => release(event, false));
  viewport.addEventListener("pointercancel", (event) => release(event, true));
  // 触屏按下时指针隐式捕获在 img 上，转交给 viewport 时 img 的 lostpointercapture 会冒泡上来，只认 viewport 自己的。
  viewport.addEventListener("lostpointercapture", (event) => { if (event.target === viewport && drag?.axis && event.pointerId === drag.id) release(event, true); });
  viewport.addEventListener("dragstart", (event) => event.preventDefault());

  function open() {
    const slide = slides[index];
    if (slide?.entry.ready && slide.node.dataset.state !== "failed") onOpen?.(index);
  }

  // 拖动、按钮点按都不算点开大图；指针点按已在 pointerup 处理，这里只接键盘和辅助技术触发的 click。
  viewport.addEventListener("click", (event) => {
    if (handled) { handled = false; return; }
    if (event.target.closest("button, a")) return;
    open();
  });

  // 触控板横向轻扫：一次手势只翻一页，惯性滚动不连翻。
  let lastWheel = 0;
  let armed = true;
  viewport.addEventListener("wheel", (event) => {
    if (total < 2 || Math.abs(event.deltaX) <= Math.abs(event.deltaY)) return;
    event.preventDefault();
    const now = performance.now();
    if (now - lastWheel > 220) armed = true;
    lastWheel = now;
    if (armed && Math.abs(event.deltaX) > 8) { armed = false; go(index + (event.deltaX > 0 ? 1 : -1)); }
  }, { passive: false });

  // 方向键：图集所在页面可见、没有弹窗、焦点不在输入框时翻页；节点移除后自动解绑。
  function onKey(event) {
    if (!wrap.isConnected) { document.removeEventListener("keydown", onKey); return; }
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (wrap.closest("[hidden]") || document.querySelector("dialog[open]")) return;
    const target = event.target;
    if (target?.closest?.("input, textarea, select, [contenteditable='true']")) return;
    if (event.key === "ArrowRight" && index < total - 1) { event.preventDefault(); go(index + 1); }
    else if (event.key === "ArrowLeft" && index > 0) { event.preventDefault(); go(index - 1); }
    else if (event.key === "Enter" && target === viewport) { event.preventDefault(); viewport.click(); }
  }
  document.addEventListener("keydown", onKey);

  paint();
  sync(false);

  return {
    node: wrap,
    go,
    get index() { return index; },
    destroy() { document.removeEventListener("keydown", onKey); },
  };
}
