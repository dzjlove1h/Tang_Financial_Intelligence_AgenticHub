import { createContentsClient } from "./contents-api.mjs";
import { createFeed } from "./feed.mjs";
import { createListenApi } from "./listen-api.mjs";
import { createReader, createSheet } from "./reader.mjs";
import { element } from "./view.mjs";

const sections = new Map(["feed", "plaza", "listen"].map((id) => [id, document.getElementById(id)]));
const dock = document.querySelector("#dock");
const scrollPositions = new Map();
let page = "feed";
let plazaStarted = false;
let listen;
let listenModule;
let listenView = 0;
const sheet = createSheet(document.querySelector("#sheet"), () => document.querySelector("#feed-title"));
const openArticle = createReader(sheet, {
  onUnavailable: (id) => feed.remove(id),
  onListen: startListening,
});
const client = createContentsClient({ onUnauthorized: ({ path }) => {
  sheet.close(false);
  if (path.includes("/processing") ||
      (!path.includes("listen=true") && !path.includes("/versions/") && !path.startsWith("/v1/speech/"))) {
    scrollPositions.delete("feed");
    feed.resetAccess();
  }
  listen?.reset();
} });
const api = createListenApi(client);
const feed = createFeed(document.querySelector("#article-list"), {
  openArticle: (item, trigger) => openArticle(client, item, trigger),
});
const platform = document.querySelector("#platform");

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

function startListening(item) {
  sheet.close(false);
  showPage("listen", { item, mode: "article" });
}

function showPage(next, initial) {
  if (next === page || !sections.has(next)) return;
  scrollPositions.set(page, window.scrollY);
  if (page === "listen") listen?.hide();
  if (page === "feed") sheet.close(false);
  sections.get(page).hidden = true;
  page = next;
  const section = sections.get(page);
  section.hidden = false;
  dock.querySelector("[aria-current]").removeAttribute("aria-current");
  dock.querySelector(`[data-page="${page}"]`).setAttribute("aria-current", "page");
  if (page === "plaza") void loadPlaza();
  if (page === "listen") openListening(initial);
  window.scrollTo(0, scrollPositions.get(page) || 0);
  section.querySelector("h1").focus({ preventScroll: true });
}

dock.addEventListener("click", (event) => {
  const destination = event.target.closest("[data-page]");
  if (destination) showPage(destination.dataset.page);
});

document.querySelector("#theme-switch").addEventListener("click", () => {
  changeAppearance("theme", appearance.theme === "dark" ? "light" : "dark");
});

function captureReadingState() {
  const dialog = document.querySelector("#sheet[open][data-content-id]");
  return {
    page,
    platform: document.querySelector("#platform").value,
    articleId: dialog?.dataset.contentId,
    articleScroll: dialog?.querySelector(".sheet-body").scrollTop,
  };
}

function start(state) {
  if (state?.page) showPage(state.page);
  feed.connect(client, state?.platform);
  if (page === "feed" && /^[a-f0-9-]{36}$/i.test(state?.articleId ?? "")) {
    openArticle(client, { id: state.articleId }, null, state.articleScroll);
  }
}

if (document.documentElement.hasAttribute("data-mobile-live-reload")) {
  import("./live-reload.mjs").then(
    ({ connectLiveReload }) => start(connectLiveReload(captureReadingState)),
    () => start(),
  );
} else {
  start();
}
