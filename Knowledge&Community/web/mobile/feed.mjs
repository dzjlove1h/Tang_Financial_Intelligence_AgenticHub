// 信息广场：频道 + 按天分组的信息流，滚动到底自动加载下一页。
import { listContents } from "./data.mjs";
import { button, contentItem, dayKey, dayLabel, el, errorText, icon, platforms, publicationAge, skeleton, sourceLink, stateBlock } from "./ui.mjs";

export function createFeed({ channels, root, onOpen }) {
  const tabs = [["", "全部"], ...platforms];
  const items = [];
  const rows = new Map();
  const feedPage = root.closest(".page");
  let clockDay = dayKey(Date.now());
  let clockTimer;
  let platform = "";
  let cursor = null;
  let request = null;
  let failed = null;
  let lastDay = null;
  const list = el("div");
  const tail = el("div", "more");
  const sentinel = el("div");
  root.replaceChildren(list, tail, sentinel);

  for (const [value, label] of tabs) {
    const tab = button("channel", label, () => {
      if (platform === value) return refresh();
      platform = value;
      paintTabs();
      window.scrollTo(0, 0);
      reset();
      void load("initial");
      tab.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" });
    }, { "aria-pressed": "false" });
    tab.dataset.value = value;
    channels.append(tab);
  }
  function paintTabs() {
    for (const tab of channels.children) tab.setAttribute("aria-pressed", String(tab.dataset.value === platform));
  }
  paintTabs();

  // 整个列表只保留一个计时器，到下一条时间变化或北京时间零点才更新，不重新请求列表。
  function syncClock() {
    clearTimeout(clockTimer);
    if (!items.length || document.hidden || feedPage?.hidden) return;
    const now = Date.now();
    const today = dayKey(now);
    if (today !== clockDay) {
      clockDay = today;
      for (const heading of list.querySelectorAll(".day[data-day]")) {
        const label = dayLabel(new Date(heading.dataset.day), now);
        heading.replaceChildren(label.name, el("small", null, label.sub));
      }
    }
    let next = Date.parse(`${today}T00:00:00+08:00`) + 86_400_000;
    for (const stamp of list.querySelectorAll(".item-age")) {
      const age = publicationAge(stamp.dateTime, now);
      if (stamp.textContent !== age.label) stamp.textContent = age.label;
      stamp.hidden = !age.label;
      const meta = stamp.parentElement;
      meta.hidden = !age.label && meta.childElementCount === 1;
      next = Math.min(next, age.next);
    }
    clockTimer = setTimeout(syncClock, next - now);
  }
  document.addEventListener("visibilitychange", syncClock);
  window.addEventListener("pageshow", syncClock);
  if (feedPage) new MutationObserver(syncClock).observe(feedPage, { attributeFilter: ["hidden"] });

  function reset() {
    clearTimeout(clockTimer);
    request?.controller.abort();
    request = null;
    items.length = 0;
    rows.clear();
    cursor = null;
    lastDay = null;
    list.replaceChildren();
  }

  function append(page) {
    for (const item of page) {
      if (rows.has(item.id)) continue;
      const date = new Date(item.displayTime);
      const key = Number.isNaN(date.getTime()) ? "unknown" : dayKey(date);
      if (key !== lastDay) {
        lastDay = key;
        const label = key === "unknown" ? { name: "日期未知", sub: "" } : dayLabel(date);
        const heading = el("h2", "day", label.name, el("small", null, label.sub));
        if (key !== "unknown") heading.dataset.day = key;
        list.append(heading);
      }
      const row = contentItem(item, onOpen);
      if (item.analysisPreview && document.querySelector('meta[name="reader-fusion"]')) {
        const a=item.analysisPreview;
        row.querySelector(".item-text")?.append(el("small","flag","模拟摘要 · "+a.coverage_label+(a.upgrade_available?" · 可更新":"")));
      }
      rows.set(item.id, row);
      items.push(item);
      // 文章卡片仍打开站内阅读器，原文链接是独立的点击目标。
      const original = sourceLink(item, "source-link", "原文", icon("external"));
      list.append(el("div", original ? "feed-row has-source" : "feed-row", row, original));
    }
    syncClock();
  }

  function paintTail() {
    if (request?.action === "initial" || request?.action === "refresh") {
      tail.replaceChildren();
      if (!items.length) list.replaceChildren(skeleton(5));
      return;
    }
    if (failed) {
      const text = errorText(failed.error);
      if (!items.length) {
        list.replaceChildren(stateBlock({ title: "信息广场暂时打不开", text, action: "重新加载", onAction: () => load(failed.action) }));
        tail.replaceChildren();
      } else tail.replaceChildren(button("btn small ghost", `${text} · 点此重试`, () => load(failed.action)));
      return;
    }
    if (!items.length) {
      list.replaceChildren(stateBlock({
        title: "这里还没有内容", text: platform ? `${platforms.get(platform)}暂无文章` : "稍后再来看看",
        action: platform ? "查看全部" : "刷新", onAction: () => platform ? channels.firstElementChild.click() : refresh(),
      }));
      tail.replaceChildren();
      return;
    }
    tail.replaceChildren(request ? el("span", "spinner") : cursor ? "" : "已经到底了");
  }

  async function load(action) {
    if (request || (action === "more" && !cursor)) return;
    const pending = { controller: new AbortController(), action };
    request = pending;
    failed = null;
    paintTail();
    try {
      const page = await listContents({ platform, cursor: action === "more" ? cursor : null, signal: pending.controller.signal });
      if (request !== pending) return;
      if (action !== "more") { items.length = 0; rows.clear(); lastDay = null; list.replaceChildren(); }
      append(page.items);
      cursor = page.nextCursor && page.nextCursor !== cursor ? page.nextCursor : null;
    } catch (error) {
      if (pending.controller.signal.aborted) return;
      failed = { action, error };
    } finally {
      if (request === pending) {
        request = null;
        paintTail();
        // 一页不够填满屏幕时，哨兵一直可见、观察器不会再次触发，这里主动接着加载。
        requestAnimationFrame(() => { if (nearEnd() && cursor && !failed && !request) void load("more"); });
      }
    }
  }

  function refresh() {
    window.scrollTo({ top: 0, behavior: "smooth" });
    void load("refresh");
  }

  const nearEnd = () => !feedPage?.hidden && sentinel.getBoundingClientRect().top < innerHeight + 600;

  new IntersectionObserver((entries) => {
    if (entries.some((entry) => entry.isIntersecting) && cursor && !failed) void load("more");
  }, { rootMargin: "600px 0px" }).observe(sentinel);

  return {
    start() { void load("initial"); },
    refresh,
    items: () => items,
    platform: () => platform,
    more: () => cursor ? load("more").then(() => items) : Promise.resolve(items),
    markPlaying(id, paused) {
      for (const [key, row] of rows) {
        row.classList.toggle("playing", key === id);
        row.querySelector(".eq")?.remove();
        if (key === id) {
          const eq = el("span", paused ? "eq paused" : "eq", el("i"), el("i"), el("i"));
          row.querySelector("h3").prepend(eq);
        }
      }
    },
  };
}
