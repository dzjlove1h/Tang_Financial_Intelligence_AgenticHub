import { employees, services } from "./data.js";
import { state } from "./state.js";
export function esc(value = "") {
  return String(value).replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
}
const paths = {
  home: "M3 10 12 3l9 7v10h-6v-7H9v7H3z",
  file: "M5 3h10l4 4v14H5z M14 3v5h5 M8 12h8 M8 16h6",
  book: "M2 5q5-2 10 1 5-3 10-1v14q-5-2-10 1-5-3-10-1z M12 6v14",
  plaza: "M3 21h18 M5 20V7l8-4v18 M13 9h6v11 M8 9h1m-1 4h1m-1 4h1",
  users:
    "M3 20v-2a5 5 0 0 1 10 0v2 M15 14q6 0 6 6 M12 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M15 4a4 4 0 0 1 0 7",
  layers: "M2 8l10-5 10 5-10 5z M2 12l10 5 10-5 M2 16l10 5 10-5",
  db: "M3 6a9 3 0 1 0 18 0 9 3 0 1 0-18 0 M3 6v12a9 3 0 0 0 18 0V6 M3 12a9 3 0 0 0 18 0",
  down: "M12 3v12m-5-5 5 5 5-5 M3 17v4h18v-4",
  talk: "M3 4h18v13h-9l-5 4v-4H3z",
  report: "M3 21h18 M6 17v-6 M12 17V7 M18 17V3",
  calendar: "M3 5h18v15H3z M3 10h18 M7 3v4 M17 3v4",
  gear: "M12 3l2 2 3-1 1 3 3 2-1 3 1 3-3 2-1 3-3-1-2 2-2-2-3 1-1-3-3-2 1-3-1-3 3-2 1-3 3 1z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  search: "M16 16l5 5 M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0",
  sun: "M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M12 2v2m0 16v2M2 12h2m16 0h2M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2",
  menu: "M3 5h18 M3 12h18 M3 19h18",
  send: "M2 10 22 2l-7 20-4-9z M11 13 22 2",
  arrow: "M5 12h14m-6-6 6 6-6 6",
  up: "M5 19 19 5 M8 5h11v11",
  back: "M19 12H5m6-6-6 6 6 6",
  lock: "M5 10h14v11H5z M8 10V7a4 4 0 1 1 8 0v3",
  close: "M5 5l14 14 M19 5 5 19",
  heart: "M12 20 3 11C0 4 8 1 12 7c4-6 12-3 9 4z",
  bookmark: "M5 3h14v18l-7-5-7 5z",
  pen: "M3 21l5-1L21 7l-4-4L4 16z M14 6l4 4",
  quote: "M3 6h7v7l-4 5H3l4-6H3z M14 6h7v7l-4 5h-3l4-6h-4z",
};
export const icon = (name) =>
  '<svg aria-hidden="true" class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="' +
  paths[name] +
  '"/></svg>';
export const button = (action, label, cls = "", value = "", extra = "") =>
  '<button type="button" class="' +
  cls +
  '" data-action="' +
  action +
  '" data-value="' +
  esc(value) +
  '" ' +
  extra +
  ">" +
  label +
  "</button>";
export const link = (route, label, cls = "") =>
  '<a class="' + cls + '" href="#/' + esc(route) + '">' + label + "</a>";
const nav = [
  ["", [["home", "工作台", "home"]]],
  [
    "数据中台",
    [
      ["sources", "信息源", "db"],
      ["tasks", "采集任务", "down"],
    ],
  ],
  [
    "知识与社区",
    [
      ["content", "内容中心", "file"],
      ["library", "我的知识库", "book"],
      ["plaza", "企业广场", "plaza"],
      ["groups", "群组", "users"],
    ],
  ],
  [
    "智能体平台",
    [
      ["assistant", "Agent 对话", "talk"],
      ["reports", "研究报告", "report"],
      ["briefing", "自动简报", "calendar"],
    ],
  ],
];
export const labels = {
  home: "工作台",
  content: "内容中心",
  article: "文章详情",
  source: "原文示例",
  library: "我的知识库",
  plaza: "企业广场",
  post: "帖子详情",
  groups: "群组",
  group: "群组详情",
  activity: "群组引用",
  assistant: "研究助手",
  ...Object.fromEntries(Object.entries(services).map(([k, v]) => [k, v[0]])),
};
export const brand =
  '<span class="brand"><svg aria-hidden="true" viewBox="0 0 40 38"><path fill="currentColor" d="M1 4h38L23 15l-9 19V14z"/><path fill="currentColor" opacity=".5" d="m14 14 18-8-9 9-9 19z"/></svg>汤-财经智能体</span>';
export function navLinks(page) {
  const active =
    {
      article: "content",
      source: "content",
      post: "plaza",
      group: "groups",
      activity: "groups",
    }[page] || page;
  const item = ([r, n, i]) =>
    '<a href="#/' +
    r +
    '" ' +
    (r === active ? 'aria-current="page"' : "") +
    ">" +
    icon(i) +
    n +
    "</a>";
  return (
    nav
      .map(
        ([section, items]) =>
          '<div class="nav-group">' +
          (section ? "<small>" + section + "</small>" : "") +
          items.map(item).join("") +
          "</div>",
      )
      .join("") +
    '<div class="govern">' +
    item(["governance", "平台治理", "gear"]) +
    "</div>"
  );
}
export function shell(page, body) {
  return (
    '<aside class="rail">' +
    brand +
    '<nav aria-label="主导航">' +
    navLinks(page) +
    '</nav></aside><div class="stage"><header><div class="crumb">工作空间 <i>/</i> ' +
    esc(labels[page] || "页面") +
    '</div><div class="mobile-brand">' +
    brand +
    '</div><div class="head-actions">' +
    link("search", icon("search") + "搜索内容与观点", "search-link") +
    button("demo", "演示数据", "demo") +
    button(
      "theme",
      icon("sun"),
      "iconbtn",
      "",
      'aria-label="切换主题" title="切换主题"',
    ) +
    button(
      "demo",
      employees[state.identity][0],
      "avatar",
      "",
      'aria-label="演示身份与场景"',
    ) +
    button(
      "menu",
      icon("menu"),
      "iconbtn mobile-menu",
      "",
      'aria-label="打开菜单"',
    ) +
    '</div></header><main id="main" tabindex="-1">' +
    body +
    "</main></div>" +
    '<nav class="bottom" aria-label="底部导航">' +
    [
      ["content", "内容", "file"],
      ["plaza", "广场", "plaza"],
      ["library", "知识库", "layers"],
    ]
      .map(
        ([r, n, i]) =>
          '<a href="#/' +
          r +
          '" ' +
          ([
            r,
            ...{ content: ["article", "source"], plaza: ["post"], library: [] }[
              r
            ],
          ].includes(page)
            ? 'aria-current="page"'
            : "") +
          ">" +
          icon(i) +
          n +
          "</a>",
      )
      .join("") +
    "</nav>"
  );
}
const platformIcons = new Map([
  ["公众号", "wechat"],
  ["X", "x"],
  ["小红书", "xiaohongshu"],
  ["抖音", "douyin"],
]);
export function platformLabel(name) {
  const asset = platformIcons.get(name);
  if (!asset) return esc(name);
  return `<span class="platform-label"><img src="assets/platform-${asset}.svg" alt="" width="20" height="20">${esc(name)}</span>`;
}
export const meta = (a) =>
  '<div class="meta">' +
  [esc(a.desk), platformLabel(a.source), esc(a.time)].filter(Boolean).join(" · ") +
  "</div>";
export const empty = (title, detail = "") =>
  '<div class="empty"><strong>' +
  title +
  "</strong>" +
  (detail ? "<div>" + detail + "</div>" : "") +
  "</div>";
export const back = () => button("back", icon("back") + "返回", "back");
export function photo() {
  return (
    '<img class="factory" src="assets/' +
    (state.theme === "warm" ? "factory-ink" : "factory-blue") +
    '.png" alt="版画中的制造业厂房与烟囱">'
  );
}
