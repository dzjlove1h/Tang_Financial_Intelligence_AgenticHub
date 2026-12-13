// 图片查看：点开原图，长图按宽铺满后上下滚动；双击 / 双指 / 按钮缩放，左右滑或方向键切换。
// 打开时压一条历史记录，系统返回键只关闭查看器，回到原来的阅读位置。
// 首尾不循环；关闭时把停留的序号交给 onClose，图集据此回到同一张。
import { button, el, icon } from "./ui.mjs";

const MAX_SCALE = 4;

export function createViewer(dialog) {
  let items = [];
  let index = 0;
  let scale = 1;
  let returnFocus = null;
  let pushed = false;
  let handlers = {};
  let openedAt = 0;

  const stage = el("div", "v-stage");
  const image = el("img", "v-img");
  image.decoding = "async";
  image.draggable = false;
  const failed = el("div", "v-failed", el("span", null, "图片加载失败"));
  const retry = button("btn small", "重试", () => show(index));
  failed.append(retry);
  failed.hidden = true;
  stage.append(image, failed);
  const counter = el("span", "v-count");
  const zoom = button("icon-btn v-zoom", el("span", null, "1:1"), () => setScale(scale > 1 ? 1 : 2.5), { "aria-label": "放大" });
  const close = button("icon-btn v-close", icon("close"), () => dialog.close(), { "aria-label": "关闭图片" });
  const prev = button("icon-btn v-prev", icon("back"), () => step(-1), { "aria-label": "上一张" });
  const next = button("icon-btn v-next", icon("chevronRight"), () => step(1), { "aria-label": "下一张" });
  dialog.replaceChildren(stage, el("div", "v-bar", counter, zoom, close), prev, next);

  function fitWidth() {
    const item = items[index];
    const box = stage.getBoundingClientRect();
    const ratio = item?.width && item?.height ? item.height / item.width : image.naturalWidth ? image.naturalHeight / image.naturalWidth : 1;
    // 长图（比屏幕更“瘦长”）按宽铺满、上下滚动；其余整幅放进屏幕。
    const long = ratio > (box.height / Math.max(1, box.width)) * 1.15;
    const naturalWidth = item?.width || image.naturalWidth || box.width;
    const fit = long ? Math.min(box.width, Math.max(naturalWidth, box.width * 0.6)) : Math.min(box.width, box.height / ratio);
    return { fit, long };
  }

  function layout(keepCenter = false) {
    const { fit, long } = fitWidth();
    const before = keepCenter ? { x: (stage.scrollLeft + stage.clientWidth / 2) / Math.max(1, stage.scrollWidth), y: (stage.scrollTop + stage.clientHeight / 2) / Math.max(1, stage.scrollHeight) } : null;
    image.style.width = `${Math.round(fit * scale)}px`;
    stage.classList.toggle("long", long || scale > 1);
    stage.classList.toggle("zoomed", scale > 1);
    if (before) {
      stage.scrollLeft = before.x * stage.scrollWidth - stage.clientWidth / 2;
      stage.scrollTop = before.y * stage.scrollHeight - stage.clientHeight / 2;
    }
    zoom.setAttribute("aria-label", scale > 1 ? "还原" : "放大");
    zoom.firstChild.textContent = scale > 1 ? "适应" : "放大";
  }

  function setScale(value) {
    scale = Math.min(MAX_SCALE, Math.max(1, value));
    layout(true);
  }

  function show(at) {
    const changed = at !== index;
    index = Math.max(0, Math.min(items.length - 1, at));
    const item = items[index];
    scale = 1;
    failed.hidden = true;
    image.hidden = false;
    image.alt = item.alt || `图片 ${index + 1}`;
    if (item.width && item.height) { image.width = item.width; image.height = item.height; } else { image.removeAttribute("width"); image.removeAttribute("height"); }
    image.removeAttribute("src");
    image.src = item.url;
    counter.textContent = items.length > 1 ? `${index + 1} / ${items.length}` : "";
    prev.hidden = next.hidden = items.length < 2;
    prev.disabled = index === 0;
    next.disabled = index === items.length - 1;
    if (changed) handlers.onChange?.(index);
    stage.scrollTo(0, 0);
    layout();
  }

  function step(delta) {
    const to = index + delta;
    if (items.length > 1 && to >= 0 && to < items.length) show(to);
  }

  image.addEventListener("load", () => layout());
  image.addEventListener("error", () => { image.hidden = true; failed.hidden = false; });
  window.addEventListener("resize", () => { if (dialog.open) layout(); });

  // 双击放大到点按位置。
  let lastTap = 0;
  stage.addEventListener("click", (event) => {
    if (event.target !== image) return;
    const now = Date.now();
    if (now - lastTap < 320) {
      const rect = image.getBoundingClientRect();
      const rx = (event.clientX - rect.left) / rect.width;
      const ry = (event.clientY - rect.top) / rect.height;
      scale = scale > 1 ? 1 : 2.5;
      layout();
      stage.scrollLeft = rx * stage.scrollWidth - stage.clientWidth / 2;
      stage.scrollTop = ry * stage.scrollHeight - stage.clientHeight / 2;
      lastTap = 0;
    } else lastTap = now;
  });

  // 双指缩放；未放大时左右滑动切换。
  const pointers = new Map();
  let pinch = null;
  let swipe = null;
  stage.addEventListener("pointerdown", (event) => {
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      pinch = { distance: Math.hypot(a.x - b.x, a.y - b.y), scale };
      swipe = null;
    } else if (pointers.size === 1 && scale === 1) swipe = { x: event.clientX, y: event.clientY };
  });
  stage.addEventListener("pointermove", (event) => {
    if (!pointers.has(event.pointerId)) return;
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pinch && pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      setScale(pinch.scale * (Math.hypot(a.x - b.x, a.y - b.y) / Math.max(1, pinch.distance)));
    }
  });
  const release = (event) => {
    if (swipe && pointers.size === 1 && !pinch) {
      const dx = event.clientX - swipe.x;
      const dy = event.clientY - swipe.y;
      if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 1.5) step(dx < 0 ? 1 : -1);
    }
    pointers.delete(event.pointerId);
    if (pointers.size < 2) pinch = null;
    if (!pointers.size) swipe = null;
  };
  stage.addEventListener("pointerup", release);
  stage.addEventListener("pointercancel", release);
  stage.addEventListener("wheel", (event) => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    setScale(scale * (event.deltaY < 0 ? 1.15 : 1 / 1.15));
  }, { passive: false });

  dialog.addEventListener("keydown", (event) => {
    if (event.key === "ArrowRight") step(1);
    else if (event.key === "ArrowLeft") step(-1);
  });
  // 刚打开时，触发打开的那次点按可能补发一个 click 落在背景上，不能把查看器又关掉。
  dialog.addEventListener("click", (event) => { if (event.target === stage && scale === 1 && performance.now() - openedAt > 400) dialog.close(); });
  dialog.addEventListener("close", () => {
    image.removeAttribute("src");
    if (pushed && history.state?.viewer) history.back();
    pushed = false;
    const done = handlers;
    handlers = {};
    done.onClose?.(index);
    returnFocus?.focus({ preventScroll: true });
  });
  window.addEventListener("popstate", () => {
    if (!dialog.open) return;
    pushed = false;
    dialog.close();
  });

  return {
    // list：[{ url, width, height, alt }]；options：{ onChange(index), onClose(index) }
    open(list, at = 0, options = {}) {
      items = list.filter((item) => item?.url);
      if (!items.length) return;
      handlers = options || {};
      openedAt = performance.now();
      index = -1;
      returnFocus = document.activeElement;
      if (!dialog.open) {
        dialog.showModal();
        history.pushState({ ...(history.state || {}), viewer: true }, "");
        pushed = true;
      }
      show(Math.max(0, Math.min(at, items.length - 1)));
    },
    close() { if (dialog.open) dialog.close(); },
    get isOpen() { return dialog.open; },
  };
}
