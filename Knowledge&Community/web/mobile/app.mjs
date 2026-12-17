// 应用外壳：四个底部入口（信息广场 / 财经电报 / 企业广场 / 我的）+ 整页文章详情 + 摘要抽屉 + 播放器。
// 用 hash 路由，系统返回键能从文章回到列表原位置。
import { createReader } from "./article.mjs";
import { createFeed } from "./feed.mjs";
import { createFlash } from "./flash.mjs";
import { createPlayer } from "./player.mjs";
import { createMe } from "./me.mjs";
import { createPlaza } from "./plaza.mjs";
import { createSummary } from "./summary.mjs";
import { liveEnabled } from "./summary-live.mjs";
import { unifiedReader } from "./reader-route.mjs";
import { icon } from "./ui.mjs";
import { createViewer } from "./viewer.mjs";

const $ = (selector) => document.querySelector(selector);
const app = $("#app");
const pages = { feed: $("#page-feed"), flash: $("#page-flash"), plaza: $("#page-plaza"), me: $("#page-me"), article: $("#page-article") };

// 品牌字样滚出视口后，吸顶的频道栏补齐顶部安全区。
const stuck = new IntersectionObserver((entries) => {
  for (const entry of entries) entry.target.closest(".page").classList.toggle("stuck", !entry.isIntersecting && entry.boundingClientRect.top < 0);
});
for (const mast of document.querySelectorAll(".mast")) stuck.observe(mast);
const dock = $("#dock");
const scroll = new Map();
let tab = "feed";
let shown = null;

// ── 主题 ──
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem("lingkuan.mobile.appearance.v1", JSON.stringify({ theme })); } catch { /* 无存储时仅本页生效 */ }
  $('meta[name="theme-color"]').content = getComputedStyle(document.documentElement).getPropertyValue("--paper").trim();
  for (const toggle of document.querySelectorAll(".theme-toggle")) {
    toggle.replaceChildren(icon(theme === "dark" ? "sun" : "moon"));
    toggle.setAttribute("aria-label", theme === "dark" ? "切换为浅色" : "切换为暗灰");
  }
  document.dispatchEvent(new Event("theme-applied"));
}
for (const toggle of document.querySelectorAll(".theme-toggle")) {
  toggle.addEventListener("click", () => applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
}
document.addEventListener("theme-change", (event) => applyTheme(event.detail));
applyTheme(document.documentElement.dataset.theme || "light");

// ── 图片查看 ──
const imageViewer = createViewer($("#viewer"));
const viewer = (images, index, options) => imageViewer.open(images, index, options);

// ── 模块 ──
const feed = createFeed({ channels: $("#channels"), root: $("#feed"), onOpen: (item) => go(`#/a/${item.id}`, item) });
const flash = createFlash({ tabs: $("#flash-tabs"), cats: $("#flash-cats"), root: $("#flash") });
const plaza = createPlaza({ tabs: $("#plaza-tabs"), root: $("#plaza"), onOpenStory: (story) => go(`#/demo/${story.id}`, story) });
const me = createMe($("#me"));
const summary = createSummary($("#summary-sheet"), {
  // 从摘要卡片进入播放器：收起播放器时回到摘要卡片。
  onListenSummary: (item, previous) => player.listen(item, "summary", { origin: "summary", previous }),
  onReadOriginal: () => window.scrollTo({ top: 0, behavior: "smooth" }),
});
const reader = createReader(pages.article, {
  // 只有从应用内进入时才后退；从分享链接直接打开时回到信息广场，不离开应用。
  onBack: () => (inAppSteps > 0 ? history.back() : replace("#/")),
  onSummary: (item) => summary.open(item),
  onListen: (item) => player.listen(item, "article"),
  listeningId: () => player.current()?.id,
  viewer,
});
const player = createPlayer({
  dialog: $("#player-sheet"), mini: $("#mini"),
  queue: () => feed.items(),
  onOpenArticle: (item) => { if (reader.current()?.id !== item.id) go(`#/a/${item.id}`, item); },
  onBackToSummary: (item, previous) => summary.reopen(item, previous),
  onChange: ({ item, phase }) => {
    feed.markPlaying(item?.id, phase !== "playing");
    reader.setListening(Boolean(item && reader.current()?.id === item.id));
  },
});

// ── 路由 ──
const pending = new Map();
let inAppSteps = 0;      // 应用内前进的步数，决定返回键是后退还是回到首页
let navigating = false;
function go(hash, payload) {
  if (payload) pending.set(hash, payload);
  if (location.hash === hash) return route();
  navigating = true;
  inAppSteps++;
  location.hash = hash;
}
function replace(hash) {
  navigating = true;
  location.replace(hash);
}

function showPage(name) {
  if (shown && shown !== "article") scroll.set(shown, window.scrollY);
  for (const [key, node] of Object.entries(pages)) node.hidden = key !== name;
  app.classList.toggle("reading", name === "article");
  if (name !== "article") {
    tab = name;
    dock.querySelector("[aria-current]")?.removeAttribute("aria-current");
    dock.querySelector(`[data-go="${name}"]`).setAttribute("aria-current", "page");
    // 先取出要恢复的位置：隐藏旧页面引起的滚动事件可能在下一帧前到达，会把这里的记录改成 0。
    const top = scroll.get(name) || 0;
    requestAnimationFrame(() => window.scrollTo(0, top));
  }
  shown = name;
}

function route(restoreScroll = 0) {
  const hash = location.hash || "#/";
  // #/a/<id> 读当前版本；#/a/<id>/v/<n> 固定读历史版本（引用、划线定位用）。
  const article = /^#\/a\/([0-9a-f-]{36})(?:\/v\/([1-9]\d{0,8}))?$/i.exec(hash);
  const demo = /^#\/demo\/([a-z]+)$/.exec(hash);
  if (article) {
    flash.leave();
    showPage("article");
    reader.open(pending.get(hash) || feed.items().find((entry) => entry.id === article[1]) || { id: article[1] }, restoreScroll,
      article[2] ? Number(article[2]) : undefined);
  } else if (demo && pending.has(hash)) {
    showPage("article");
    reader.openDemo(pending.get(hash));
  } else {
    reader.close();
    const name = { "#/flash-news": "flash", "#/plaza": "plaza", "#/me": "me" }[hash] || "feed";
    showPage(name);
    // 财经电报只在页面可见时保持一个订阅，离开即关闭连接与请求。
    if (name === "flash") flash.enter(); else flash.leave();
    if (hash === "#/plaza") plaza.start();
    if (hash === "#/me") me.render();
  }
}

// 记住列表位置：离开列表前保存。
window.addEventListener("scroll", () => { if (shown && shown !== "article") scroll.set(shown, window.scrollY); }, { passive: true });
window.addEventListener("hashchange", () => {
  // 系统返回键等非 go() 触发的跳转，视为后退一步。
  if (!navigating) inAppSteps = Math.max(0, inAppSteps - 1);
  navigating = false;
  route();
});
dock.addEventListener("click", (event) => {
  const target = event.target.closest("[data-go]")?.dataset.go;
  if (!target) return;
  if (target === tab && shown === tab) {
    if (target === "feed") feed.refresh();
    else if (target === "flash") flash.jumpToLatest();
    else window.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }
  go({ flash: "#/flash-news", plaza: "#/plaza", me: "#/me" }[target] || "#/");
});

// 本机热更新：脚本改动后整页刷新，回到刚才的页面和阅读位置。
function captureState() {
  return { hash: location.hash, scroll: window.scrollY, page: shown };
}

function start(state) {
  feed.start();
  if (state?.hash === location.hash && Number.isFinite(state.scroll)) {
    if (state.page && state.page !== "article") scroll.set(state.page, state.scroll);
    route(state.page === "article" ? state.scroll : 0);
  } else {
    route();
  }
}

const destination = unifiedReader(location.origin, location.hash, liveEnabled());
if (destination) {
  location.replace(destination);
} else if (document.documentElement.hasAttribute("data-mobile-live-reload")) {
  import("./live-reload.mjs").then(({ connectLiveReload }) => start(connectLiveReload(captureState)), () => start());
} else {
  start();
}
