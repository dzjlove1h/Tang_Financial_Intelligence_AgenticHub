import { element } from "./view.mjs";

let demoSamples;

export function loadSamples() {
  demoSamples ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "/demo-samples.js";
    script.addEventListener("load", () => resolve(samples), { once: true });
    script.addEventListener("error", () => {
      script.remove();
      demoSamples = null;
      reject(new Error("Demo samples unavailable"));
    }, { once: true });
    document.head.append(script);
  });
  return demoSamples;
}

function postCard(post, story, sheet) {
  const card = element("article", "post");
  const author = element("div", "author");
  const avatar = element("span", post.mine ? "avatar blue" : "avatar", Array.from(post.name)[0]);
  avatar.setAttribute("aria-hidden", "true");
  const byline = element("div");
  byline.append(element("strong", null, post.name), element("small", null, ` · ${post.team}`), element("time", null, post.time));
  author.append(avatar, byline);
  card.append(author, element("p", null, post.body));
  if (story) {
    const quote = element("button", "quote", story.title);
    quote.type = "button";
    quote.addEventListener("click", () => {
      const { body } = sheet.open({ label: "演示文章", trigger: quote });
      const detail = element("div", "detail");
      detail.append(element("h3", null, story.title), element("span", "meta", `${story.source} · ${story.author}`));
      for (const paragraph of story.body) detail.append(element("p", null, paragraph));
      body.replaceChildren(detail);
    });
    card.append(quote);
  }
  return card;
}

export async function mountDemoPlaza(root, sheet) {
  const data = await loadSamples();
  const items = element("div");
  const tabs = element("div", "tabs");
  tabs.setAttribute("aria-label", "演示帖子范围");
  const company = element("button", null, "企业");
  const mine = element("button", null, "我的");
  company.type = mine.type = "button";
  tabs.append(company, mine);

  function show(mineOnly) {
    company.setAttribute("aria-pressed", String(!mineOnly));
    mine.setAttribute("aria-pressed", String(mineOnly));
    const posts = mineOnly ? data.posts.filter((post) => post.mine) : data.posts;
    items.replaceChildren(...posts.map((post) => postCard(post, data.stories.find((story) => story.id === post.ref), sheet)));
  }

  company.addEventListener("click", () => show(false));
  mine.addEventListener("click", () => show(true));
  root.replaceChildren(element("p", "hint", "演示数据"), tabs, items);
  show(false);
}
