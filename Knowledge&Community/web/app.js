import { articles, canRead, employees, snapshot } from "./data.js";
import { state, mine, save, toggle, now } from "./state.js";
import { button, esc, icon, labels, navLinks, shell, platformLabel } from "./ui.js";
import {
  article,
  content,
  groupPage,
  home,
  library,
  plaza,
  profile,
  postPage,
  quoteCard,
  servicePage,
  view,
} from "./pages.js";

const concept = document.documentElement.hasAttribute("data-concept")
  ? await import("./concept.js")
  : null;
const app = document.querySelector("#app"),
  panel = document.querySelector("#panel");
const route = () => location.hash.slice(2).split("/");
const defaultPage = () =>
  matchMedia("(max-width: 767px)").matches ? "content" : "home";
let dialogState = null,
  picked = null,
  noticeTimer;
history.scrollRestoration = "manual";
if (!location.hash.startsWith("#/"))
  history.replaceState({ depth: 0 }, "", "#/" + defaultPage());
function navigate(path) {
  if (location.hash === "#/" + path) {
    closePanel();
    return;
  }
  history.replaceState({ ...history.state, scroll: scrollY }, "");
  history.pushState(
    { depth: (history.state?.depth || 0) + 1 },
    "",
    "#/" + path,
  );
  enter();
}
function enter() {
  closePanel();
  picked = null;
  render();
  const [, , paragraph] = route();
  const destination = history.state?.scroll;
  requestAnimationFrame(() => {
    if (destination != null) window.scrollTo(0, destination);
    else if (paragraph && document.getElementById("para-" + paragraph)) {
      const p = document.getElementById("para-" + paragraph);
      p.focus({ preventScroll: true });
      p.scrollIntoView({ block: "center" });
      p.classList.add("located");
    } else {
      window.scrollTo(0, 0);
      document.querySelector("main").focus({ preventScroll: true });
    }
  });
}
function back() {
  if (history.state?.depth > 0) history.back();
  else
    navigate(
      {
        article: "content",
        source: "content",
        post: "plaza",
        activity: "groups",
        group: "groups",
      }[route()[0]] || defaultPage(),
    );
}
window.addEventListener("popstate", enter);
function applyTheme() {
  document.documentElement.dataset.theme = state.theme;
  document
    .querySelectorAll("img.factory")
    .forEach(
      (img) =>
        (img.src =
          "assets/" +
          (state.theme === "warm" ? "factory-ink" : "factory-blue") +
          ".png"),
    );
}
function render() {
  const [page, id] = route();
  let body;
  switch (page) {
    case "home":
      body = concept ? concept.workbench() : home();
      break;
    case "content":
      body = concept ? concept.feed() : content();
      break;
    case "article":
    case "source":
      body = article(id, page === "source");
      break;
    case "library":
      body = library();
      break;
    case "plaza":
      body = plaza();
      break;
    case "profile":
      body = profile();
      break;
    case "post":
      body = postPage(id);
      break;
    case "groups":
    case "group":
    case "activity":
      body = groupPage(page, id);
      break;
    default:
      body = servicePage(page);
  }
  app.innerHTML = shell(page, body);
  const all = app.querySelector("[data-all]");
  if (all)
    all.indeterminate =
      !all.checked && !!app.querySelector("[data-select]:checked");
  document.title = (labels[page] || "页面") + " · 汤-财经智能体";
  applyTheme();
}
function refresh() {
  const el = document.activeElement;
  const attrs = ["data-action", "data-value", "data-select", "data-all"].filter(
    (k) => el?.hasAttribute(k),
  );
  const selector = attrs
    .map((k) => "[" + k + '="' + CSS.escape(el.getAttribute(k)) + '"]')
    .join("");
  save();
  render();
  if (selector)
    document.querySelector(selector)?.focus({ preventScroll: true });
}
function notify(message) {
  const area = document.querySelector("#notice");
  area.textContent = message;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => (area.textContent = ""), 2300);
}
function closePanel() {
  if (panel.open) panel.close();
  panel.replaceChildren();
  dialogState = null;
}
function showPanel(title, body, context = {}) {
  dialogState = context;
  panel.innerHTML =
    '<div class="modal-head"><h2 id="dialog-title">' +
    title +
    "</h2><div>" +
    button("theme", icon("sun"), "iconbtn", "", 'aria-label="切换主题"') +
    button("close", icon("close"), "iconbtn", "", 'aria-label="关闭"') +
    "</div></div>" +
    body;
  panel.setAttribute("aria-labelledby", "dialog-title");
  if (!panel.open) panel.showModal();
  const focus =
    panel.querySelector("[autofocus]") ||
    panel.querySelector('[data-action="close"]');
  focus?.focus();
}
panel.addEventListener("cancel", (event) => {
  event.preventDefault();
  closePanel();
});
panel.addEventListener("click", (event) => {
  if (event.target === panel) {
    const r = panel.getBoundingClientRect();
    if (
      event.clientX < r.left ||
      event.clientX > r.right ||
      event.clientY < r.top ||
      event.clientY > r.bottom
    )
      closePanel();
  }
});
function demo() {
  showPanel(
    "演示设置",
    '<div class="stack"><label>模拟员工<select data-setting="identity">' +
      Object.entries(employees)
        .map(
          ([id, name]) =>
            '<option value="' +
            id +
            '" ' +
            (id === state.identity ? "selected" : "") +
            ">" +
            name +
            "</option>",
        )
        .join("") +
      '</select></label><p class="muted">汤宁可阅读制造业库存原文。林安可查看该文已发布的企业广场引文，并可进入航运观察组。</p><label>工作台与内容中心列表<select data-setting="scenario">' +
      Object.entries({
        normal: "正常",
        loading: "加载中",
        empty: "筛选无结果",
        failed: "读取失败",
      })
        .map(
          ([id, name]) =>
            '<option value="' +
            id +
            '" ' +
            (id === view.scenario ? "selected" : "") +
            ">" +
            name +
            "</option>",
        )
        .join("") +
      "</select></label>" +
      button("applyDemo", "应用", "primary") +
      "</div>",
  );
}
function openNote(id) {
  const h = mine().highlights.find((h) => h.id === id);
  if (!h) return;
  showPanel(
    "私人笔记",
    "<blockquote>" +
      esc(h.text) +
      '</blockquote><form class="stack" data-form="note"><label for="note">笔记 · 仅自己可见</label><textarea id="note" name="note" required autofocus>' +
      esc(h.note) +
      '</textarea><div class="actions">' +
      button("close", "取消") +
      '<button class="primary">保存笔记</button></div></form>',
    { id },
  );
}
function compose(h = null, draft = "") {
  showPanel(
    h ? "引用到企业广场" : "发表观点",
    '<form data-form="preview" class="stack">' +
      (h ? "<blockquote>" + esc(h.text) + "</blockquote>" : "") +
      '<label for="opinion">我的观点' +
      (h ? "（选填）" : "") +
      '</label><textarea name="opinion" id="opinion" autofocus ' +
      (h ? "" : "required") +
      ">" +
      esc(draft) +
      '</textarea><small>可见范围 · 企业内部</small><div class="actions">' +
      button("close", "取消") +
      '<button class="primary">预览发布</button></div></form>',
    { quote: h },
  );
}
function preview(opinion, q) {
  showPanel(
    "发布预览",
    '<div class="stack"><small>可见范围 · 企业内部</small><h3>我的观点</h3><p class="opinion">' +
      esc(opinion || "仅分享引文") +
      "</p>" +
      (q
        ? quoteCard(q) +
          '<p class="muted">能查看此帖的同事都能阅读上述引文，包括没有原文访问权限的同事。私人笔记仅自己可见。</p>'
        : "") +
      '<div class="actions">' +
      button("close", "取消") +
      button("revise", "返回编辑") +
      button("publish", "模拟发布", "primary") +
      "</div></div>",
    { kind: "preview", opinion, quote: q },
  );
}
function captureSelection() {
  const s = window.getSelection();
  if (!s?.rangeCount || s.isCollapsed) return null;
  const r = s.getRangeAt(0);
  const parent = (node) =>
    (node.nodeType === 1 ? node : node.parentElement)?.closest(
      "[data-paragraph]",
    );
  const p = parent(r.startContainer);
  if (!p || p !== parent(r.endContainer) || !r.toString().trim()) return null;
  const before = r.cloneRange();
  before.selectNodeContents(p);
  before.setEnd(r.startContainer, r.startOffset);
  return {
    article: route()[1],
    paragraph: p.dataset.paragraph,
    start: before.toString().length,
    text: r.toString(),
  };
}
document.addEventListener(
  "pointerdown",
  (event) => {
    picked = event.target.closest('[data-action="highlight"]')
      ? captureSelection()
      : null;
  },
  true,
);
function highlight(paragraph) {
  const id = route()[1],
    a = articles[id];
  if (!canRead(id, state.identity)) return;
  const selection = picked || captureSelection();
  const p = a.paragraphs.find((p) => p.id === paragraph);
  const range =
    selection?.article === id && selection.paragraph === paragraph
      ? selection
      : { start: 0, text: p.text };
  const m = mine();
  let h = m.highlights.find(
    (h) =>
      h.article === id &&
      h.paragraph === paragraph &&
      h.start === range.start &&
      h.text === range.text,
  );
  if (!h) {
    h = {
      ...snapshot(id, paragraph, range.text),
      start: range.start,
      id: crypto.randomUUID(),
      note: "",
    };
    m.highlights.unshift(h);
  }
  picked = null;
  refresh();
  openNote(h.id);
}
function handleAction(action, v) {
  const m = mine();
  switch (action) {
    case "back":
      back();
      return;
    case "close":
      closePanel();
      return;
    case "theme":
      state.theme = state.theme === "dark" ? "warm" : "dark";
      applyTheme();
      save();
      return;
    case "menu":
      showPanel(
        "菜单",
        '<nav class="menu-links">' +
          navLinks(route()[0]) +
          '<a href="#/search">' +
          icon("search") +
          "知识检索</a></nav>" +
          button("demo", "演示身份与场景", "btn"),
      );
      return;
    case "demo":
      demo();
      return;
    case "applyDemo": {
      state.identity = panel.querySelector('[data-setting="identity"]').value;
      view.scenario = panel.querySelector('[data-setting="scenario"]').value;
      picked = null;
      closePanel();
      break;
    }
    case "filter":
      m.filter = v;
      break;
    case "clear":
      m.filter = "全部";
      if (route()[0] === "home") m.medium = "";
      view.scenario = "normal";
      break;
    case "retry":
      view.scenario = "normal";
      break;
    case "deselect":
      m.selected = [];
      break;
    case "analysis":
      showPanel(
        "多篇分析预览",
        '<ol class="materials">' +
          m.selected
            .map(
              (id) =>
                "<li>" +
                esc(articles[id].title) +
                "<small>" +
                platformLabel(articles[id].source) +
                "</small></li>",
            )
            .join("") +
          '</ol><p class="service-state">分析结果 · 待接入</p>',
      );
      return;
    case "library":
      m.library = v;
      break;
    case "profileTab":
      m.profileTab = v;
      break;
    case "clearProfileMedium":
      m.profileMedium = "";
      break;
    case "favorite":
      toggle(m.favorites, v);
      notify(m.favorites.includes(v) ? "已加入我的知识库" : "已取消收藏");
      break;
    case "speech":
      showPanel("朗读 · 待接入", "<p>朗读当前文章正文，语音服务待接入。</p>");
      return;
    case "highlight":
      highlight(v);
      return;
    case "note":
      openNote(v);
      return;
    case "share": {
      const h = m.highlights.find((h) => h.id === v);
      if (h) {
        const { article, version, paragraph, text, title, source } = h;
        compose({ article, version, paragraph, text, title, source });
      }
      return;
    }
    case "compose":
      compose();
      return;
    case "revise":
      compose(dialogState.quote, dialogState.opinion);
      return;
    case "publish": {
      if (dialogState?.kind !== "preview") return;
      const { quote, opinion } = dialogState,
        id = crypto.randomUUID();
      state.posts.unshift({
        id,
        author: state.identity,
        time: now(),
        opinion,
        quote,
        likes: [],
        comments: [],
      });
      save();
      navigate("post/" + id);
      notify("已模拟发布到企业广场");
      return;
    }
    case "like":
      toggle(state.posts.find((p) => p.id === v).likes, state.identity);
      break;
    case "savePost":
      toggle(m.savedPosts, v);
      break;
    default:
      return;
  }
  refresh();
}
document.addEventListener("click", (e) => {
  if (e.target.closest(".skip")) {
    e.preventDefault();
    document.getElementById("main").focus();
    return;
  }
  const a = e.target.closest('a[href^="#/"]');
  if (a && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey) {
    e.preventDefault();
    navigate(a.getAttribute("href").slice(2));
    return;
  }
  const b = e.target.closest("[data-action]");
  if (b) handleAction(b.dataset.action, b.dataset.value);
});
document.addEventListener("change", (e) => {
  const input = e.target;
  if (input.hasAttribute("data-profile-medium")) {
    mine().profileMedium = input.value;
    refresh();
    app.querySelector("[data-profile-medium]")?.focus({ preventScroll: true });
    return;
  }
  if (input.hasAttribute("data-medium")) {
    mine().medium = input.value;
    refresh();
    app.querySelector("[data-medium]")?.focus({ preventScroll: true });
    return;
  }
  if (input.hasAttribute("data-select")) {
    toggle(mine().selected, input.dataset.select);
    refresh();
  }
  if (input.hasAttribute("data-all")) {
    for (const item of app.querySelectorAll("[data-select]")) {
      if (mine().selected.includes(item.dataset.select) !== input.checked)
        toggle(mine().selected, item.dataset.select);
    }
    refresh();
  }
});
document.addEventListener("input", (e) => {
  if (e.target.setCustomValidity) e.target.setCustomValidity("");
});
document.addEventListener("submit", (e) => {
  const form = e.target;
  if (!form.dataset.form) return;
  e.preventDefault();
  const field = form.querySelector("textarea"),
    value = field.value.trim();
  if (field.required && !value) {
    field.setCustomValidity("请输入非空白文字");
    field.reportValidity();
    return;
  }
  switch (form.dataset.form) {
    case "note": {
      const h = mine().highlights.find((h) => h.id === dialogState.id);
      h.note = value;
      closePanel();
      refresh();
      notify("私人笔记已保存");
      break;
    }
    case "preview":
      preview(value, dialogState.quote);
      break;
    case "comment":
      state.posts
        .find((p) => p.id === route()[1])
        .comments.push({ author: state.identity, text: value });
      refresh();
      notify("评论已发布");
      break;
  }
});
render();
if (route()[2]) enter();
