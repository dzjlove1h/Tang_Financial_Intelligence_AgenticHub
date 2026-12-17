// 评审台：切换主题 / 身份 / 页面状态 / 视口，并按页面目录跳转。状态只在地址里，不写本地存储。
const pages = [
  ["信息广场（正式页面还原）", [["信息流", "/"], ["财经电报（不改动）", "/flash"]]],
  ["阅读页", [["文章 · 划线与选中菜单", "/a/a2"], ["定位到我的划线", "/a/a2?hl=h1"], ["同事引用时的旧版本", "/a/a2?v=1"], ["重新关联失效划线", "/a/a2?relink=h4"], ["未开通引用的来源", "/a/a7"], ["没有阅读权限的文章", "/a/a8"], ["接着上次读", "/a/a2?resume=1"]]],
  ["企业广场", [["首页 · 热门 + 最新", "/plaza"], ["近 7 天热门", "/plaza/hot"], ["搜索", "/plaza/search?q=降准"], ["观点详情与讨论", "/plaza/post/p1"], ["引用他人观点", "/plaza/post/p6"], ["带图观点", "/plaza/post/p8"], ["引用已失效", "/plaza/post/p12"], ["无阅读权限 · 只看获准引文", "/plaza/post/p18"], ["已撤回 / 已下架（按不可见处理）", "/plaza/post/p10"], ["写观点", "/plaza/compose"], ["转发文章", "/plaza/compose?quote=article:a1"], ["分享私人划线", "/plaza/compose?quote=highlight:h1"], ["分享失效划线（需先重新关联）", "/plaza/compose?quote=highlight:h4"], ["引用群组观点（范围锁定）", "/plaza/compose?quote=post:p1"]]],
  ["群组", [["我的群组 / 群组管理", "/plaza/groups"], ["群组页", "/plaza/group/g1"], ["未加入的群组", "/plaza/group/g3"], ["编辑成员（管理员）", "/plaza/group/g1/edit"], ["新建群组（管理员）", "/plaza/group/new/edit"], ["变更记录（管理员）", "/plaza/group/g1/log"]]],
  ["我的", [["首页", "/me"], ["收藏 · 文章与收藏夹", "/me/saves"], ["收藏 · 观点与评论", "/me/saves?tab=posts"], ["我的划线", "/me/highlights"], ["我的笔记", "/me/notes"], ["我的互动", "/me/activity"], ["阅读历史", "/me/history"], ["消息", "/me/inbox"], ["阅读与收听", "/me/settings"]]],
  ["账号与身份", [["个人资料", "/me/profile"], ["账号与安全", "/me/security"], ["修改密码", "/me/password"], ["登录", "/login"], ["登录已过期", "/login?expired=1"], ["登录 · 账号或密码错误", "/login?demo=wrong"], ["登录 · 尝试次数过多", "/login?demo=locked"], ["登录 · 网络中断", "/login?demo=offline"], ["首次激活", "/login/activate"], ["重置密码", "/login/reset"]]],
  ["企业管理（管理员）", [["成员管理", "/me/admin/members"], ["举报处理", "/me/admin/reports"], ["来源引用许可", "/me/admin/quotes"], ["操作记录", "/me/admin/audit"]]],
];
const adminOnly = new Set(["/plaza/group/g1/edit", "/plaza/group/new/edit", "/plaza/group/g1/log", "/me/admin/members", "/me/admin/reports", "/me/admin/quotes", "/me/admin/audit"]);

const url = new URL(location.href);
const state = { theme: url.searchParams.get("theme") || "light", role: url.searchParams.get("role") || "member", state: url.searchParams.get("state") || "normal", size: url.searchParams.get("size") || "390x844" };
let hash = location.hash || "#/plaza";
if (innerWidth < 820) location.replace(`app.html?theme=${state.theme}&role=${state.role}&state=${state.state}${hash}`);

const frame = document.getElementById("frame");
const app = document.getElementById("app");
const nav = document.getElementById("index");
const fail = document.getElementById("fail");

for (const [title, items] of pages) {
  nav.append(Object.assign(document.createElement("h2"), { textContent: title }));
  for (const [label, path] of items) {
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.path = path;
    b.textContent = label;
    if (adminOnly.has(path)) b.append(Object.assign(document.createElement("small"), { textContent: "需管理员" }));
    b.addEventListener("click", () => {
      const role = adminOnly.has(path) && state.role !== "admin" ? "admin" : state.role;
      if (role !== state.role) { state.role = role; paint(); }
      post({ path, role, state: state.state });
    });
    nav.append(b);
  }
}
function src() { return `app.html?theme=${state.theme}&role=${state.role}&state=${state.state}${hash}`; }
function post(message) { app.contentWindow?.postMessage({ type: "set", ...message }, "*"); }
function sync() {
  const q = new URLSearchParams({ theme: state.theme, role: state.role, state: state.state, size: state.size });
  history.replaceState(null, "", `?${q}${hash}`);
  document.getElementById("open").href = src();
}
function paint() {
  for (const group of document.querySelectorAll(".opts")) for (const b of group.children) b.setAttribute("aria-pressed", String(state[group.dataset.key] === b.dataset.v));
  const [w, h] = state.size.split("x").map(Number);
  frame.style.width = w + "px";
  frame.style.height = h + "px";
  const box = frame.parentElement.getBoundingClientRect();
  const scale = Math.min(1, (box.height - 60) / h, (box.width - 40) / w);
  frame.style.transform = `scale(${scale})`;
  document.getElementById("dim").textContent = `${w} × ${h}${scale < 1 ? `（按 ${Math.round(scale * 100)}% 显示）` : ""}`;
  for (const b of nav.querySelectorAll("button")) b.setAttribute("aria-current", String(hash === "#" + b.dataset.path));
  sync();
}
for (const group of document.querySelectorAll(".opts")) {
  group.addEventListener("click", (event) => {
    const b = event.target.closest("button");
    if (!b) return;
    const key = group.dataset.key;
    state[key] = b.dataset.v;
    paint();
    if (key === "theme") post({ theme: state.theme });
    if (key === "role") post({ role: state.role, path: state.role === "guest" ? "/login" : undefined });
    if (key === "state") post({ state: state.state });
  });
}
fail.addEventListener("change", () => post({ fail: fail.checked }));
window.addEventListener("message", (event) => {
  const data = event.data || {};
  if (data.type === "route") { hash = data.hash; paint(); }
  if (data.type === "theme") { state.theme = data.theme; paint(); }
  if (data.type === "role") { state.role = data.role; paint(); }
  if (data.type === "state") { state.state = data.state; paint(); }
  if (data.type === "fail-consumed") fail.checked = false;
});
window.addEventListener("resize", paint);
app.src = src();
paint();
