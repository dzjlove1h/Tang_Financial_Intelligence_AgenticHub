import { createContentsClient } from "./contents-api.mjs";
import { createFeed } from "./feed.mjs";
import { createListenApi } from "./listen-api.mjs";
import { createReader, createSheet } from "./reader.mjs";
import { createSummaryFeed } from "./summary-feed.mjs";
import { element } from "./view.mjs";

const sections = new Map(["feed", "plaza", "listen"].map((id) => [id, document.getElementById(id)]));
const dock = document.querySelector("#dock");
const feedViews = document.querySelectorAll("[data-feed-view]");
const scrollPositions = new Map();
let page = "feed";
let feedView = "article";
let plazaStarted = false;
let listen;
let listenModule;
let listenView = 0;
const sheet = createSheet(document.querySelector("#sheet"), () => document.querySelector("#feed-title"));
const openArticle = createReader(sheet, {
  onUnavailable: (id) => feed.remove(id),
  onListen: (item) => startListening(item, "article"),
});
const client = createContentsClient({ onUnauthorized: ({ path }) => {
  sheet.close(false);
  if (path.includes("/processing") ||
      (!path.includes("listen=true") && !path.includes("/versions/") && !path.startsWith("/v1/speech/"))) {
    scrollPositions.delete("article");
    scrollPositions.delete("summary");
    feed.resetAccess();
  }
  listen?.reset();
} });
const api = createListenApi(client);
const summaries = createSummaryFeed(document.querySelector("#summary"), {
  api, sheet, onListen: (item) => startListening(item, "summary"),
  onUpdate: (item, patch) => feed.updateSummary(item.id, item.version, patch),
});
const feed = createFeed(document.querySelector("#article-list"), {
  openArticle: (item, trigger) => openArticle(client, item, trigger),
  onItems: (items) => summaries.render(items),
});
const platform = document.querySelector("#platform");

function scrollKey() {
  return page === "feed" ? feedView : page;
}

async function loadPlaza() {
  if (plazaStarted) return;
  plazaStarted = true;
  const root = document.querySelector("#plaza-content");
  root.replaceChildren(element("p", "empty", "正在加载演示数据…"));
  try {
    const { mountDemoPlaza } = await import("./demo-plaza.mjs");
    await mountDemoPlaza(root, sheet);
  } catch {
    plazaStarted = false;
    const retry = element("button", "text-btn", "重试加载演示数据");
    retry.type = "button";
    retry.addEventListener("click", () => void loadPlaza(), { once: true });
    root.replaceChildren(retry);
  }
}

function openListening(initial) {
  const view = ++listenView;
  listenModule ??= import("./listen.mjs").catch((error) => {
    listenModule = null;
    throw error;
  });
  void listenModule.then(({ mountListen }) => {
    if (page !== "listen" || listenView !== view) return;
    listen ??= mountListen(sections.get("listen"), api);
    listen.show(platform.value, initial);
  }).catch(() => {
    if (page === "listen" && listenView === view) {
      sections.get("listen").querySelector("#listen-status").textContent = "无法打开听模式，请重新进入。";
    }
  });
}

function startListening(item, mode) {
  sheet.close(false);
  showPage("listen", { item, mode });
}

function showPage(next, initial) {
  if (next === page || !sections.has(next)) return;
  scrollPositions.set(scrollKey(), window.scrollY);
  if (page === "listen") listen?.hide();
  if (page === "feed") {
    sheet.close(false);
    summaries.hide();
  }
  sections.get(page).hidden = true;
  page = next;
  const section = sections.get(page);
  section.hidden = false;
  dock.querySelector("[aria-current]").removeAttribute("aria-current");
  dock.querySelector(`[data-page="${page}"]`).setAttribute("aria-current", "page");
  if (page === "plaza") void loadPlaza();
  if (page === "listen") openListening(initial);
  if (page === "feed" && feedView === "summary") summaries.show(platform.value);
  window.scrollTo(0, scrollPositions.get(scrollKey()) || 0);
  section.querySelector("h1").focus({ preventScroll: true });
}

function showFeedView(next) {
  if (next === feedView) return;
  scrollPositions.set(feedView, window.scrollY);
  feedView = next;
  document.querySelector("#feed-articles").hidden = next !== "article";
  document.querySelector("#summary").hidden = next !== "summary";
  if (next === "summary" && page === "feed") summaries.show(platform.value);
  else summaries.hide();
  for (const button of feedViews) button.setAttribute("aria-pressed", String(button.dataset.feedView === next));
  window.scrollTo(0, scrollPositions.get(next) || 0);
}

dock.addEventListener("click", (event) => {
  const destination = event.target.closest("[data-page]");
  if (destination) showPage(destination.dataset.page);
});
for (const button of feedViews) button.addEventListener("click", () => showFeedView(button.dataset.feedView));

document.querySelector("#theme-switch").addEventListener("click", () => {
  changeAppearance("theme", appearance.theme === "dark" ? "light" : "dark");
});

feed.connect(client);
