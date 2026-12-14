// 我的：账号与权限本版暂缓。先放访客占位，以及当前已可用的阅读偏好（主题、正文字号）。
import { button, el } from "./ui.mjs";

export function createMe(root) {
  const root$ = document.documentElement;

  function seg(options, current, onPick) {
    const box = el("div", "seg");
    for (const [value, label] of options) {
      box.append(button(null, label, () => { onPick(value); render(); }, { "aria-pressed": String(value === current) }));
    }
    return box;
  }

  function row(label, trailing) {
    const node = el("div", "me-row", el("span", null, label));
    node.append(trailing);
    return node;
  }

  function render() {
    const theme = root$.dataset.theme === "dark" ? "dark" : "light";
    const size = root$.dataset.readingSize ?? "1";
    root.replaceChildren(
      el("div", "me-card", el("span", "avatar", "访"), el("div", null, el("b", null, "访客"), el("small", null, "登录与账号功能暂未开放，可直接浏览全部内容"))),
      el("section", "me-group", el("h3", null, "阅读偏好"),
        row("主题", seg([["light", "浅色"], ["dark", "暗灰"]], theme, (value) => document.dispatchEvent(new CustomEvent("theme-change", { detail: value })))),
        row("正文字号", seg([["0", "小"], ["1", "标准"], ["2", "大"]], size, (value) => {
          root$.dataset.readingSize = value;
          localStorage.setItem("lingkuan.mobile.reading-size.v2", value);
        }))),
      el("section", "me-group", el("h3", null, "即将开放"),
        row("我的收藏", el("em", null, "敬请期待")),
        row("收听记录", el("em", null, "敬请期待")),
        row("评论与发表", el("em", null, "敬请期待"))),
      el("p", "me-note", "领宽科技 · 信息广场"),
    );
  }

  document.addEventListener("theme-applied", () => { if (root.isConnected && !root.closest("[hidden]")) render(); });
  return { render };
}
