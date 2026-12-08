import { articles, inFilter } from "./data.js";
import { state, mine, save } from "./state.js";
import { icon, link, meta, photo } from "./ui.js";
import { assistantForm, bulkBar, filterBar, listFeedback, table, taskRows, view } from "./pages.js";

const entry = new URL(location.href);
const theme = entry.searchParams.get("theme");
if (["dark", "warm"].includes(theme)) {
  state.theme = theme;
  save();
  entry.searchParams.delete("theme");
  history.replaceState(history.state, "", entry);
}

function mast(title) {
  const date = new Intl.DateTimeFormat("zh-CN", {
    month: "long", day: "numeric", weekday: "long", timeZone: "Asia/Shanghai",
  }).format(new Date());
  return `<div class="mast"><h1>${title}</h1><span>${icon("calendar")} ${date}</span></div>`;
}

document.addEventListener("click", event => {
  const row = event.target.closest(".news tbody tr");
  if (row && !event.target.closest("a,button,input")) row.querySelector("[data-select]")?.click();
});

function feature() {
  const article = articles.inventory;
  return `<article class="feature">
    <div class="feature-text">
      <h2>${link("article/inventory", "从库存周期<br>读懂制造业")}</h2>
      <p>${article.summary}</p>
      ${link("article/inventory", "阅读文章 " + icon("arrow"), "feature-cta")}
    </div>
    <div class="feature-picture" aria-hidden="true"></div>
    <div class="feature-caption"><span>${icon("book")} 今日选读</span><span>${article.desk} · ${article.time}</span></div>
  </article>`;
}

function toolsColumn() {
  return `<aside class="work-tools" aria-label="研究与协作">
    <section class="assistant-box">
      <h2>${icon("talk")}${link("assistant", "研究助手")}</h2>
      ${assistantForm()}
      <div class="tool-links">${link("search", icon("search") + "知识检索")}${link("reports", icon("file") + "生成报告")}</div>
    </section>
    <section class="task-box">
      <div class="work-heading"><h2>${link("tasks", "采集任务")}</h2><small>示例</small></div>
      ${taskRows()}
    </section>
    <section class="group-box">
      <div class="work-heading"><h2>群组动态</h2></div>
      ${link("group/macro", '<span class="group-mark">' + icon("users") + '</span><span><strong>宏观研究组</strong><small>分享了一条划线</small></span>' + icon("arrow"), "group-jump")}
    </section>
  </aside>`;
}

function visibleArticles(ids) {
  return ids.map(id => articles[id]).filter(article => inFilter(article, mine().filter));
}

export function workbench() {
  const rows = visibleArticles(["inventory", "freight", "cash", "orders"]);
  return `<div class="workbench">${mast("情报工作台")}
    <div class="work-columns"><div class="work-main">${feature()}
      <section class="news">
        <div class="work-heading"><h2>最新情报</h2>${link("content", "内容中心 " + icon("arrow"), "more-link")}</div>
        ${filterBar()}
        ${view.scenario === "normal" && rows.length ? table(rows) : listFeedback()}
        ${bulkBar()}
      </section>
    </div>${toolsColumn()}</div></div>`;
}

export function feed() {
  const [first, ...rest] = visibleArticles(["inventory", "central-bank", "cash", "supply", "freight", "orders"]);
  const heading = mast("内容中心") + filterBar();
  if (!first || view.scenario !== "normal")
    return '<div class="reading-list concept-feed">' + heading + listFeedback() + '</div>';
  return `<div class="reading-list concept-feed">${heading}
    <article class="cover-story">
      <h2>${link("article/" + first.id, first.headline || first.title)}</h2>
      ${meta(first)}
      ${first.id === "inventory" ? link("article/inventory", photo(), "story-art") : ""}
      ${first.summary ? '<details class="summary" open><summary>' + icon("file") + ' AI 摘要</summary><p>' + first.summary + '</p></details>' : ""}
    </article>
    <div class="items">${rest.map(a => link("article/" + a.id,
      '<div><h3>' + (a.headline || a.title) + '</h3>' + meta(a) + '</div>' + icon("arrow"), "story")).join("")}</div>
  </div>`;
}
