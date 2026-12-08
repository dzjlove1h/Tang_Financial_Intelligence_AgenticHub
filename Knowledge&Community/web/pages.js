import {
  articles,
  canRead,
  employees,
  filters,
  mediaSources,
  groups,
  inFilter,
  services,
  snapshot,
} from "./data.js";
import { state, mine } from "./state.js";
import { back, button, empty, esc, icon, link, meta, photo, platformLabel } from "./ui.js";

export const view = { scenario: "normal" };
export const filterBar = () =>
  '<div class="filters" aria-label="来源筛选">' +
  filters
    .map((f) =>
      button(
        "filter",
        esc(f),
        "filter",
        f,
        'aria-pressed="' + (mine().filter === f) + '"',
      ),
    )
    .join("") +
  "</div>";
export function listFeedback() {
  if (view.scenario === "loading")
    return '<div class="skeleton" role="status" aria-label="正在加载文章"><b></b><b></b><b></b><b></b></div>';
  if (view.scenario === "failed")
    return empty("文章读取失败", button("retry", "重试"));
  return empty("当前筛选下没有文章", button("clear", "清除筛选"));
}
export const taskRows = () =>
  '<ul class="tasks">' +
  [
    ["公众号", "✓", "已入库", "s0"],
    ["X", "◷", "同步中", "s1"],
    ["小红书", "↻", "待重试", "s2"],
    ["抖音", "✓", "已入库", "s0"],
  ]
    .map(
      ([name, glyph, status, statusClass]) =>
        "<li>" +
        platformLabel(name) +
        '<span class="status ' +
        statusClass +
        '">' +
        glyph +
        " " +
        status +
        "</span></li>",
    )
    .join("") +
  "</ul>";
function rightColumn() {
  return (
    '<aside class="right"><section class="box"><div class="section-head"><h2>' +
    link("tasks", "采集任务") +
    "</h2><small>示例</small></div>" +
    taskRows() +
    '</section><section class="box"><h2>群组动态</h2>' +
    link(
      "group/macro",
      '<span class="tile">' +
        icon("users") +
        "</span><span><strong>宏观研究组</strong><small>分享了一条划线</small></span>" +
        icon("arrow"),
      "group-jump",
    ) +
    "</section></aside>"
  );
}
function hero() {
  const a = articles.inventory;
  return (
    '<section class="hero"><div class="hero-art"></div><div class="hero-copy"><div class="pick">今日选读</div><h2>' +
    a.title +
    "</h2><p>结合高频数据与行业样本，跟踪当前制造业库存所处位置及其对生产、价格与需求的传导影响。</p>" +
    link("article/inventory", "阅读文章 " + icon("up"), "read") +
    "</div></section>"
  );
}
export function table(rows) {
  const selected = mine().selected;
  return (
    '<table class="intel-table"><thead><tr><th class="check"><input type="checkbox" data-all aria-label="选择当前列表全部材料" ' +
    (rows.every((a) => selected.includes(a.id)) ? "checked" : "") +
    "></th><th>来源</th><th>AI摘要</th><th>作者</th><th>发布时间</th></tr></thead><tbody>" +
    rows
      .map(
        (a) =>
          '<tr class="' +
          (selected.includes(a.id) ? "selected" : "") +
          '"><td class="check"><input type="checkbox" data-select="' +
          a.id +
          '" aria-label="选择' +
          esc(a.title) +
          '" ' +
          (selected.includes(a.id) ? "checked" : "") +
          "></td><td>" +
          platformLabel(a.source) +
          "</td><td>" + link("article/" + a.id, esc(a.title), "intel-title") +
          '<span class="intel-summary">' + esc(a.summary || "暂无摘要") + '</span></td><td data-label="作者">' +
          esc(a.author || "未署名") + '</td><td data-label="发布时间">' +
          esc([a.publishDate, a.time].filter(Boolean).join(" ")) +
          "</td></tr>",
      )
      .join("") +
    "</tbody></table>"
  );
}
export function bulkBar() {
  const n = mine().selected.length;
  return n
    ? '<div class="bulk"><strong>已选 ' +
        n +
        " 篇</strong>" +
        button("deselect", "清空", "quiet") +
        (n < 2 ? "<small>请选择至少两篇文章</small>" : "") +
        button(
          "analysis",
          "多篇分析 " + icon("up"),
          "primary",
          "",
          "" + (n < 2 ? "disabled" : ""),
        ) +
        "</div>"
    : "";
}
export function latestRows() {
  return ["inventory", "freight", "cash", "orders"].map(id => articles[id]).filter(article =>
    inFilter(article, mine().filter) && (!mine().medium || article.source === mine().medium)
  );
}
export function mediaPicker() {
  const options = mediaSources.map(({ name }) =>
    '<option' + (mine().medium === name ? ' selected' : '') + '>' + esc(name) + '</option>'
  ).join('');
  return '<label class="media-picker">媒体 <select data-medium aria-label="选择媒体"><option value="">全部媒体</option>' + options + '</select></label>';
}
export function home() {
  const rows = latestRows();
  return (
    '<div class="dashboard"><div class="center"><h1>情报工作台</h1>' +
    hero() +
    '<section class="latest box"><div class="section-head"><h2>最新情报</h2></div><div class="news-controls">' +
    filterBar() + mediaPicker() +
    "</div>" +
    (view.scenario === "normal" && rows.length ? table(rows) : listFeedback()) +
    bulkBar() +
    "</section></div>" +
    rightColumn() +
    "</div>"
  );
}
export function content() {
  const rows = [
    "inventory",
    "central-bank",
    "cash",
    "supply",
    "freight",
    "orders",
  ]
    .map((id) => articles[id])
    .filter((a) => inFilter(a, mine().filter));
  const [first, ...rest] = rows;
  return (
    '<div class="reading-list"><h1>内容中心</h1>' +
    filterBar() +
    (view.scenario !== "normal" || !first
      ? listFeedback()
      : '<article class="lead"><h2>' +
        link("article/" + first.id, esc(first.headline || first.title)) +
        "</h2>" +
        meta(first) +
        (first.id === "inventory" ? link("article/inventory", photo()) : "") +
        (first.summary
          ? '<div class="summary"><strong>AI 摘要</strong><p>' +
            first.summary +
            "</p></div>"
          : "") +
        '</article><div class="items">' +
        rest
          .map((a) =>
            link(
              "article/" + a.id,
              "<h3>" + esc(a.headline || a.title) + "</h3>" + meta(a),
              "story",
            ),
          )
          .join("") +
        "</div>") +
    "</div>"
  );
}
export function noteCard(h) {
  return (
    '<article class="note-card"><blockquote>' +
    esc(h.text) +
    "</blockquote>" +
    (h.note ? "<p>" + esc(h.note) + "</p>" : "") +
    '<div class="actions">' +
    button("note", h.note ? "编辑笔记" : "添加笔记", "", h.id) +
    button("share", "预览分享", "", h.id) +
    "</div></article>"
  );
}
function markedText(p, highlights) {
  const ranges = highlights
    .filter((h) => h.paragraph === p.id)
    .map((h) => {
      const start = h.start ?? p.text.indexOf(h.text);
      return [start, start + h.text.length];
    })
    .filter(([a]) => a >= 0)
    .sort((a, b) => a[0] - b[0]);
  let html = "",
    pos = 0;
  for (const [start, end] of ranges) {
    if (end <= pos) continue;
    html +=
      esc(p.text.slice(pos, Math.max(pos, start))) +
      "<mark>" +
      esc(p.text.slice(Math.max(start, pos), end)) +
      "</mark>";
    pos = end;
  }
  return html + esc(p.text.slice(pos));
}
export function article(id, original = false) {
  const a = articles[id];
  if (!a || !canRead(id, state.identity))
    return back() + empty(a ? "无原文访问权限" : "原文已失效");
  const highlights = mine().highlights.filter(
    (h) => h.article === id && h.version === a.version,
  );
  return (
    '<div class="reader">' +
    back() +
    (original ? "<small>原文示例</small>" : "") +
    "<h1>" +
    a.title +
    "</h1>" +
    meta(a) +
    (original
      ? ""
      : '<div class="actions">' +
        button(
          "favorite",
          icon("bookmark") +
            (mine().favorites.includes(id) ? "取消收藏" : "收藏文章"),
          "",
          id,
          'aria-pressed="' + mine().favorites.includes(id) + '"',
        ) +
        button("speech", "朗读 · 待接入") +
        (a.url
          ? '<a class="btn" href="' +
            a.url +
            '">查看原文示例 ' +
            icon("up") +
            "</a>"
          : "") +
        "</div>" +
        (a.summary
          ? '<div class="summary"><strong>AI 摘要</strong><p>' +
            a.summary +
            "</p></div>"
          : "")) +
    '<section class="prose">' +
    a.paragraphs
      .map(
        (p) =>
          '<div class="paragraph" id="para-' +
          p.id +
          '" tabindex="-1"><p data-paragraph="' +
          p.id +
          '">' +
          (original ? esc(p.text) : markedText(p, highlights)) +
          "</p>" +
          (original
            ? ""
            : button(
                "highlight",
                icon("pen") + "划线",
                "textbtn",
                p.id,
                'aria-label="划线 ' + p.id + '"',
              )) +
          "</div>",
      )
      .join("") +
    "</section>" +
    (original
      ? ""
      : '<section><div class="section-head"><h2>我的划线与笔记</h2><small>仅自己可见</small></div>' +
        (highlights.length
          ? highlights.map(noteCard).join("")
          : empty(
              "还没有划线",
              "选中段内文字后点击「划线」，也可直接标记整段。",
            )) +
        "</section>") +
    "</div>"
  );
}
export function library() {
  const m = mine(),
    tab = m.library;
  const list =
    tab === "收藏"
      ? m.favorites
          .map((id) =>
            link(
              "article/" + id,
              "<h3>" + esc(articles[id].title) + "</h3>" + meta(articles[id]),
              "story",
            ),
          )
          .concat(
            m.savedPosts.map((id) => {
              const post = state.posts.find((p) => p.id === id);
              return post
                ? link(
                    "post/" + id,
                    "<h3>" +
                      esc(post.opinion || post.quote?.title) +
                      "</h3><small>企业广场 · 收藏的帖子</small>",
                    "story",
                  )
                : "";
            }),
          )
      : m.highlights
          .filter((h) => tab === "划线" || h.note)
          .map((h) =>
            link(
              "article/" + h.article + "/" + h.paragraph,
              "<h3>" +
                esc(h.title) +
                "</h3><blockquote>" +
                esc(h.text) +
                "</blockquote>" +
                (tab === "笔记" ? "<p>" + esc(h.note) + "</p>" : "") +
                "<small>" +
                platformLabel(h.source) +
                " · " +
                esc(h.version) +
                "</small>",
              "story",
            ),
          );
  return (
    '<div class="reader"><div class="section-head"><h1>我的知识库</h1><small>仅自己可见</small></div><div class="filters">' +
    ["收藏", "划线", "笔记"]
      .map((t) =>
        button("library", t, "filter", t, 'aria-pressed="' + (t === tab) + '"'),
      )
      .join("") +
    "</div>" +
    (list.length
      ? list.join("")
      : empty("暂无" + tab, link("content", "前往内容中心", "textbtn"))) +
    "</div>"
  );
}
export function quoteCard(q) {
  const a = articles[q.article];
  const accessible = canRead(q.article, state.identity);
  return (
    '<div class="quote"><strong>' +
    icon("quote") +
    "引用原文</strong><blockquote>" +
    esc(q.text) +
    "</blockquote><small>" +
    platformLabel(q.source) +
    " · " +
    esc(q.title) +
    "</small><div>" +
    (accessible
      ? link(
          "article/" + q.article + "/" + q.paragraph,
          "回到原文段落 " + icon("arrow"),
          "textbtn",
        )
      : '<span class="muted">' +
        (a ? "无原文访问权限" : "原文已失效") +
        "</span>") +
    "</div></div>"
  );
}
function postCard(post, detail) {
  const liked = post.likes.includes(state.identity),
    saved = mine().savedPosts.includes(post.id);
  return (
    '<article class="post-card"><div class="byline"><span class="avatar">' +
    employees[post.author][0] +
    "</span><div><strong>" +
    employees[post.author] +
    "</strong><small>" +
    esc(post.time) +
    " · 企业内部</small></div></div>" +
    (post.opinion ? '<p class="opinion">' + esc(post.opinion) + "</p>" : "") +
    (post.quote ? quoteCard(post.quote) : "") +
    '<div class="actions">' +
    button(
      "like",
      icon("heart") + (liked ? "已点赞" : "点赞") + " " + post.likes.length,
      "",
      post.id,
      'aria-pressed="' + liked + '"',
    ) +
    button(
      "savePost",
      icon("bookmark") + (saved ? "已收藏" : "收藏帖子"),
      "",
      post.id,
      'aria-pressed="' + saved + '"',
    ) +
    (detail
      ? ""
      : link(
          "post/" + post.id,
          "评论 " + post.comments.length + " · 查看详情",
          "textbtn",
        )) +
    "</div></article>"
  );
}
export function profile() {
  const tab = mine().profileTab || "关注";
  const posts = state.posts.filter(post => post.author === state.identity);
  const medium = mine().profileMedium || "";
  const followed = Object.values(articles).filter(article =>
    article.followed && (!medium || article.source === medium)
  );
  const mediaOptions = mediaSources.map(({ name }) =>
    '<option value="' + esc(name) + '"' + (name === medium ? ' selected' : '') + '>' + esc(name) + '</option>'
  ).join("");
  const tabs = [["关注", "我的关注"], ["发布", "我的发布"]].map(([value, label]) =>
    button("profileTab", label, "profile-tab", value, 'aria-pressed="' + (tab === value) + '"')
  ).join("");
  const content = tab === "关注"
    ? followed.map(article => link("article/" + article.id,
      '<span><strong>' + esc(article.author || article.desk) + '</strong><small>' + platformLabel(article.source) + ' · 最新内容：' + esc(article.title) + '</small></span>' + icon("arrow"),
      "profile-item")).join("") || empty(medium ? "该媒体暂无关注内容" : "暂无关注内容",
        medium ? button("clearProfileMedium", "查看全部媒体", "textbtn") : link("content", "浏览内容中心", "textbtn"))
    : posts.map(post => link("post/" + post.id,
      '<span><strong>' + esc(post.opinion || post.quote?.title || "引用分享") + '</strong><small>' + esc(post.time) + ' · 企业内部 · ' + post.likes.length + ' 次点赞</small></span>' + icon("arrow"),
      "profile-item")).join("") || empty("暂无发布", link("plaza", "前往企业广场", "textbtn"));
  return '<div class="profile-page"><div class="profile-heading"><div><h1>我的</h1><p>关注内容、发布记录与个人数据</p></div><span class="profile-identity">' +
    '<span class="avatar">' + esc(employees[state.identity][0]) + '</span><span><strong>' + esc(employees[state.identity]) + '</strong><small>企业内部</small></span></span></div>' +
    '<section class="profile-analytics"><div class="profile-section-head"><h2>个人数据</h2><small>演示数据</small></div>' +
    '<div class="profile-metrics"><div><span>观阅量</span><strong>7,920</strong><small>我的内容被观阅</small></div><div><span>阅读量</span><strong>128</strong><small>我阅读的内容</small></div><div><span>点赞量</span><strong>530</strong><small>我的内容获得的点赞</small></div><div><span>关注量</span><strong>2,335</strong><small>各平台关注者合计</small></div></div></section>' +
    '<section class="profile-activity"><div class="profile-tabs" aria-label="个人内容">' + tabs + '</div>' +
    (tab === "关注" ? '<div class="profile-follow-controls"><p class="profile-list-caption">示例关注来源</p><label class="media-picker">媒体 <select data-profile-medium aria-label="筛选关注媒体"><option value="">全部媒体</option>' + mediaOptions + '</select></label></div>' : '') +
    '<div class="profile-list">' + content + '</div></section></div>';
}
export function plaza() {
  return (
    '<div class="reader"><div class="section-head"><h1>企业广场</h1>' +
    button("compose", icon("pen") + "发表观点", "primary") +
    "</div>" +
    state.posts.map((p) => postCard(p, false)).join("") +
    "</div>"
  );
}
export function postPage(id) {
  const p = state.posts.find((p) => p.id === id);
  if (!p) return back() + empty("帖子不存在");
  return (
    '<div class="reader">' +
    back() +
    "<h1>帖子详情</h1>" +
    postCard(p, true) +
    "<section><h2>评论</h2>" +
    p.comments
      .map(
        (c) =>
          '<div class="comment"><strong>' +
          employees[c.author] +
          "</strong><p>" +
          esc(c.text) +
          "</p></div>",
      )
      .join("") +
    '<form data-form="comment" class="stack"><label for="comment">写评论 · 企业内部</label><textarea id="comment" name="comment" required></textarea><button class="primary">提交评论</button></form></section></div>'
  );
}
export function groupPage(page, id) {
  const g = groups.find((g) => g.id === id);
  if (page === "groups")
    return (
      '<div class="reader"><h1>群组</h1>' +
      groups
        .map((g) =>
          link(
            "group/" + g.id,
            "<h3>" +
              g.name +
              "</h3><p>" +
              g.topic +
              "</p><small>" +
              (g.members.includes(state.identity) ? "我的群组" : "访问受限") +
              "</small>",
            "story",
          ),
        )
        .join("") +
      "</div>"
    );
  if (!g || !g.members.includes(state.identity))
    return back() + empty("访问受限", icon("lock") + " 仅群组成员可见");
  return (
    '<div class="reader">' +
    back() +
    "<h1>" +
    g.name +
    "</h1><small>仅群组成员可见</small>" +
    (page === "activity"
      ? "<h2>引用详情</h2><p>" +
        g.author +
        " 分享了一条划线</p>" +
        quoteCard(snapshot(g.article))
      : "<p>" +
        g.topic +
        "</p><h2>群组动态</h2>" +
        link(
          "activity/" + id,
          "<strong>" +
            g.author +
            " 分享了一条划线</strong><p>" +
            articles[g.article].title +
            "</p><small>查看引用详情 →</small>",
          "story",
        )) +
    "</div>"
  );
}
export function servicePage(id) {
  const s = services[id];
  if (!s) return back() + empty("未找到此页面");
  const sample =
    {
      tasks: taskRows(),
      sources:
        '<ul class="tasks">' +
        mediaSources
          .map(({ name }) => "<li>" + platformLabel(name) + "</li>")
          .join("") +
        "</ul>",
      reports:
        "<h3>报告样例 · 制造业库存跟踪</h3><p>订单与库存的方向需要结合交付周期解读。样例材料：《制造业库存周期观察》。</p>",
    }[id] || "";
  return (
    '<div class="reader"><h1>' +
    s[0] +
    "</h1><p>" +
    s[1] +
    "</p>" +
    sample +
    '<div class="service-state">' +
    esc(s[2]) +
    " · 待接入</div></div>"
  );
}
