// 应用外壳：路由、一级页缓存与滚动恢复、底栏、主题、登录失效 / 退出 / 切换账号时清理私人内容、与评审台通信。
import { $, button, el, go, icon, match, preview, replace, route, sheet, toast } from "./core.js";
import { session, unread } from "./data.js";
import * as R from "./reader.js";
import * as P from "./plaza.js";
import * as G from "./groups.js";
import * as M from "./me.js";
import * as A from "./account.js";

const root = document.documentElement;
const params = new URLSearchParams(location.search);
session.role = ["admin", "guest"].includes(params.get("role")) ? params.get("role") : "member";
preview.state = params.get("state") || "normal";
if (["0", "1", "2"].includes(params.get("size"))) root.dataset.readingSize = params.get("size");

route("/", R.feedPage, { tab: "feed", root: true });
route("/flash", R.flashPage, { tab: "flash", root: true });
route("/plaza", P.plazaHome, { tab: "plaza", root: true });
route("/me", M.meHome, { tab: "me", root: true });
route("/a/:id", R.readerPage);
route("/plaza/hot", P.plazaHot);
route("/plaza/search", P.plazaSearch);
route("/plaza/post/:id", P.plazaDetail);
route("/plaza/compose", P.plazaCompose);
route("/plaza/groups", G.groupList);
route("/plaza/group/:id", G.groupPage);
route("/plaza/group/:id/edit", G.groupEdit);
route("/plaza/group/:id/log", G.groupLogPage);
route("/me/profile", A.profilePage);
route("/me/security", A.securityPage);
route("/me/password", A.passwordPage);
route("/me/saves", M.savesPage);
route("/me/highlights", M.highlightsPage);
route("/me/notes", M.notesPage);
route("/me/activity", M.activityPage);
route("/me/history", M.historyPage);
route("/me/inbox", M.inboxPage);
route("/me/settings", M.settingsPage);
route("/me/admin/members", A.membersPage);
route("/me/admin/reports", A.reportsPage);
route("/me/admin/audit", A.auditPage);
route("/me/admin/quotes", A.quotesPage);
route("/login", A.loginPage, { guest: true });
route("/login/activate", A.loginPage, { guest: true });
route("/login/reset", A.loginPage, { guest: true });

const app = $("#app");
const dock = $("#dock");
const roots = new Map();
let current = null;
const tabPath = { feed: "/", flash: "/flash", plaza: "/plaza", me: "/me" };

function clearPrivate() {
  // 退出、切换账号或登录失效：一级页缓存、弹层、选中菜单全部丢弃，不留上一位用户的内容。
  for (const dialog of document.querySelectorAll("dialog")) dialog.close();
  for (const { page, api } of roots.values()) { api.onLeave?.(); page.remove(); }
  roots.clear();
  if (current && !current.root) { current.api.onLeave?.(); current.page.remove(); }
  current = null;
}

function render() {
  let hit = match(location.hash) || match("#/");
  if (session.role === "guest" && !hit.entry.guest) {
    const next = location.hash.replace(/^#/, "") || "/";
    return replace(`/login?next=${encodeURIComponent(next)}`);
  }
  for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
  if (current) {
    current.api.onLeave?.();
    if (current.root) { roots.get(current.key).scroll = window.scrollY; current.page.hidden = true; }
    else current.page.remove();
  }
  const ctx = { params: hit.params, query: hit.query, path: hit.path };
  if (hit.entry.root) {
    let entry = roots.get(hit.entry.tab);
    const fresh = !entry;
    if (fresh) {
      const page = el("section", "page");
      page.dataset.page = hit.entry.tab;
      app.insertBefore(page, dock);
      entry = { page, api: {}, scroll: 0 };
      roots.set(hit.entry.tab, entry);
      entry.api = hit.entry.build(page, ctx) || {};
    } else { entry.page.hidden = false; entry.api.onShow?.(); }
    current = { key: hit.entry.tab, page: entry.page, api: entry.api, root: true };
    const y = fresh ? 0 : entry.scroll;
    requestAnimationFrame(() => window.scrollTo(0, y));
  } else {
    const page = el("section", "page");
    app.insertBefore(page, dock);
    current = { key: hit.path, page, api: {}, root: false };
    current.api = hit.entry.build(page, ctx) || {};
    window.scrollTo(0, 0);
  }
  app.classList.toggle("no-dock", !hit.entry.root);
  for (const b of dock.querySelectorAll("button")) { if (b.dataset.go === hit.entry.tab) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current"); }
  paintBadge();
  observeStuck();
  parent.postMessage({ type: "route", hash: location.hash || "#/" }, "*");
}

function paintBadge() {
  const me = dock.querySelector('[data-go="me"]');
  let dot = me.querySelector(".count");
  if (!dot) { dot = el("span", "count dot"); me.style.position = "relative"; me.append(dot); }
  dot.hidden = session.role === "guest" || !unread();
  me.setAttribute("aria-label", unread() ? `我的，有未读消息` : "我的");
}
document.addEventListener("unread-changed", paintBadge);

dock.addEventListener("click", (event) => {
  const b = event.target.closest("button[data-go]");
  if (!b) return;
  if (current?.root && current.key === b.dataset.go) return current.api.reselect?.();
  go(tabPath[b.dataset.go]);
});

// 吸顶栏下的安全区补色（与正式版 .page.stuck 一致）。
let stuckObserver;
function observeStuck() {
  stuckObserver?.disconnect();
  const mastNode = current?.page.querySelector(".mast");
  if (!mastNode) return;
  stuckObserver = new IntersectionObserver(([entry]) => current?.page.classList.toggle("stuck", !entry.isIntersecting));
  stuckObserver.observe(mastNode);
}

function applyTheme(theme) {
  root.dataset.theme = theme;
  $('meta[name="theme-color"]').content = getComputedStyle(root).getPropertyValue("--paper").trim();
  for (const toggle of document.querySelectorAll(".theme-toggle")) {
    toggle.replaceChildren(icon(theme === "dark" ? "sun" : "moon"));
    toggle.setAttribute("aria-label", theme === "dark" ? "切换为浅色" : "切换为暗灰");
  }
  parent.postMessage({ type: "theme", theme }, "*");
}
document.addEventListener("click", (event) => { if (event.target.closest(".theme-toggle")) applyTheme(root.dataset.theme === "dark" ? "light" : "dark"); });
document.addEventListener("theme-change", (event) => applyTheme(event.detail));

// 登录失效：立即遮住私人内容，重新登录后回到当前页。
let expiredOpen = false;
document.addEventListener("session-expired", () => {
  if (expiredOpen) return;
  expiredOpen = true;
  const next = location.hash.replace(/^#/, "") || "/";
  for (const page of app.querySelectorAll(".page")) page.style.visibility = "hidden";
  const handle = sheet({
    title: "登录已失效",
    body: el("p", "confirm-text", "为保护你的账号，这台设备上的划线、笔记、收藏和消息已隐藏。重新登录后会回到当前页面。"),
    foot: [button("btn primary", "重新登录", () => { handle.close(); })],
    onClose: () => {
      expiredOpen = false;
      clearPrivate();
      preview.state = "normal";
      session.role = "guest";
      parent.postMessage({ type: "state", state: "normal" }, "*");
      replace(`/login?expired=1&next=${encodeURIComponent(next)}`);
    },
  });
});
document.addEventListener("sign-out", (event) => {
  clearPrivate();
  session.role = "guest";
  parent.postMessage({ type: "role", role: "guest" }, "*");
  toast(event.detail === "全部设备" ? "已退出全部设备" : event.detail === "改密码" ? "密码已更新，请用新密码登录" : "已退出登录");
  replace(event.detail === "改密码" ? "/login?changed=1" : "/login");
});
document.addEventListener("signed-in", () => { clearPrivate(); });

// 评审台控制：主题即时切换；身份与页面状态切换后重建页面。
window.addEventListener("message", (event) => {
  const data = event.data || {};
  if (data.type !== "set") return;
  if (data.theme) applyTheme(data.theme);
  if (data.fail != null) preview.failNext = !!data.fail;
  let rebuild = false;
  if (data.role && data.role !== session.role) { session.role = data.role; rebuild = true; }
  if (data.state && data.state !== preview.state) { preview.state = data.state; rebuild = true; }
  if (data.path) { if (rebuild) clearPrivate(); replace(data.path); return; }
  if (rebuild) { clearPrivate(); render(); }
});

window.addEventListener("hashchange", render);
applyTheme(params.get("theme") === "dark" ? "dark" : "light");
render();
