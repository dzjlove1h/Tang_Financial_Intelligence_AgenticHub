// 登录入口使用真实成员资料，独立开发预览保留访客入口。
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
    // 各成员模块只在登录站点加载；访客预览时为空，需要先滤掉。
    root.replaceChildren(...[
      globalThis.tangMember
        ? el("div", "me-card", el("span", "avatar", Array.from(tangMember.nickname)[0]),
          el("div", null, el("b", null, tangMember.nickname), el("small", null, tangMember.role === "admin" ? "企业管理员" : "普通成员")),
          button(null, "成员中心", () => location.assign("/ui/account.html")))
        : el("div", "me-card", el("span", "avatar", "访"), el("div", null, el("b", null, "访客"), el("small", null, "本机开发预览 · 未使用个人账号"))),
      globalThis.follows?.entry(),
      globalThis.community?.myEntry(),
      globalThis.privateReader?.libraryEntry(),
      el("section", "me-group", el("h3", null, "阅读偏好"),
        row("主题", seg([["light", "浅色"], ["dark", "暗灰"]], theme, (value) => document.dispatchEvent(new CustomEvent("theme-change", { detail: value })))),
        row("正文字号", seg([["0", "小"], ["1", "标准"], ["2", "大"]], size, (value) => {
          root$.dataset.readingSize = value;
          localStorage.setItem("lingkuan.mobile.reading-size.v2", value);
        }))),
      el("section", "me-group", el("h3", null, "即将开放"),
        !globalThis.privateReader && row("我的收藏", el("em", null, "敬请期待")),
        row("收听记录", el("em", null, "敬请期待")),
        !globalThis.community && row("评论与发表", el("em", null, "敬请期待"))),
      el("p", "me-note", "领宽科技 · 信息广场"),
    ].filter(Boolean));
  }

  document.addEventListener("theme-applied", () => { if (root.isConnected && !root.closest("[hidden]")) render(); });
  return { render };
}
