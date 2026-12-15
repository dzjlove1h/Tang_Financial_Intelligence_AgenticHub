// 成员站只读写企业真实数据。无身份的独立开发预览保留演示页面。
import { loadSamples } from "./demo-plaza.mjs";
import { button, el, stateBlock } from "./ui.mjs";

export function createPlaza({ tabs, root, onOpenStory }) {
  if (globalThis.tangMember) {
    if (globalThis.community) return globalThis.community.plaza(tabs,root);
    return { start() {
      root.replaceChildren(el("p", "me-note", "暂时无法加载企业广场，请刷新重试。"));
    } };
  }
  let data;
  let mine = false;
  const company = button("channel", "企业动态", () => { mine = false; paint(); }, { "aria-pressed": "true" });
  const own = button("channel", "我的", () => { mine = true; paint(); }, { "aria-pressed": "false" });
  tabs.append(company, own);

  function post(entry) {
    const story = data.stories.find((candidate) => candidate.id === entry.ref);
    const card = el("article", "post", el("span", entry.mine ? "avatar b" : "avatar", Array.from(entry.name)[0]));
    card.firstChild.setAttribute("aria-hidden", "true");
    const main = el("div", null,
      el("div", "byline", el("b", null, entry.name), el("span", "dot", "·"), el("span", null, entry.team), el("time", null, entry.time)),
      el("p", "text", entry.body));
    if (story) {
      const quote = button("quote", null, () => onOpenStory(story));
      quote.append(el("div", "byline", el("span", null, `${story.source} · ${story.author}`)), el("b", "t", story.title));
      main.append(quote);
    }
    card.append(main);
    return card;
  }

  function paint() {
    company.setAttribute("aria-pressed", String(!mine));
    own.setAttribute("aria-pressed", String(mine));
    if (!data) return;
    const posts = mine ? data.posts.filter((entry) => entry.mine) : data.posts;
    root.replaceChildren(...posts.map(post));
  }

  async function start() {
    if (data) return;
    root.replaceChildren(stateBlock({ text: "正在加载演示数据…", busy: true }));
    try {
      data = await loadSamples();
      paint();
    } catch {
      root.replaceChildren(stateBlock({ title: "演示数据加载失败", action: "重试", onAction: start }));
    }
  }

  return { start };
}
