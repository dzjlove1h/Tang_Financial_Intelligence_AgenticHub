// 手机端关注原型。所有名称与数字均为示例，不连接任何接口。
// 画面用 ?s= 切换；虚线框标出本次新增的界面，?mark=0 关闭标注。
const q = new URLSearchParams(location.search);
const screen = q.get("s") || "index";
if (q.get("mark") === "0") document.documentElement.classList.add("no-mark");

function h(tag, props, ...kids) {
  const node = document.createElement(tag);
  if (typeof props === "string") node.className = props;
  else if (props) for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (v === true) node.setAttribute(k, "");
    else if (v !== false && v != null) node.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) node.append(kid);
  return node;
}
const P = {
  back: "M15 5l-7 7 7 7", close: "M6 6l12 12M18 6L6 18", right: "M9 6l6 6-6 6",
  moon: "M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z",
  plus: "M12 5v14M5 12h14", check: "M5 12.5l4.5 4.5L19 7.5",
  alert: "M12 8v5m0 3.2v.3M10.3 3.9 2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
  info: "M12 11v6m0-9.5v.3M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z",
  lock: "M7 11V8a5 5 0 0 1 10 0v3M5.5 11h13v9.5h-13z",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
  clock: "M12 7v5l3 2M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z",
};
function ic(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", P[name]);
  svg.append(path);
  return svg;
}
// 平台图标与 web/mobile/ui.mjs 的 platformBadge 相同。
const G = {
  wechat: "M9.2 3.5C4.9 3.5 1.5 6.3 1.5 9.8c0 2 1.1 3.7 2.8 4.9l-.7 2.2 2.6-1.4c.9.3 1.9.4 3 .4h.6a5.4 5.4 0 0 1-.2-1.5c0-3.4 3.2-6.1 7.2-6.1h.6C16.6 5.4 13.2 3.5 9.2 3.5zm7.6 6.2c-3.4 0-6.1 2.3-6.1 5.1s2.7 5.1 6.1 5.1c.8 0 1.6-.1 2.3-.4l2.1 1.1-.6-1.8c1.4-.9 2.3-2.4 2.3-4 0-2.8-2.7-5.1-6.1-5.1z",
  x: "M17.8 3h3.1l-6.8 7.8L22 21h-6.2l-4.9-6.4L5.3 21H2.2l7.3-8.3L1.9 3h6.4l4.4 5.8zm-1.1 16.2h1.7L7.4 4.7H5.6z",
  douyin: "M16.6 2.5h-3.4v13.1a2.9 2.9 0 1 1-2-2.8V9.3a6.3 6.3 0 1 0 5.4 6.3V9a8 8 0 0 0 4.7 1.5V7.1a4.7 4.7 0 0 1-4.7-4.6z",
};
function pf(p, large) {
  const badge = h("span", { class: large ? "pf lg" : "pf", "data-p": p, "aria-hidden": "true" });
  if (G[p]) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", G[p]);
    svg.append(path);
    badge.append(svg);
  } else badge.textContent = "红";
  return badge;
}
const NAME = { wechat: "公众号", xiaohongshu: "小红书", x: "X", douyin: "抖音" };
const face = (text, p, tone = "") => h("span", "f-face " + tone, Array.from(text.replace(/^@/, ""))[0].toUpperCase(), p && pf(p));
const btn = (cls, label, attrs = {}) => h("button", { type: "button", class: cls, ...attrs }, label);
const pill = (tone, label, spin) => h("span", "f-pill " + tone, spin && h("i", "f-spin"), label);
const tag = (label, cls = "") => h("span", "f-tag " + cls, label);

// ── 外框：顶栏、底部导航 ─────────────────────────────
function mast() {
  return h("header", "mast",
    h("span", "wordmark", h("span", { class: "brand-mark", "aria-hidden": "true" }), "领宽科技"),
    h("span", "demo-tag", "示例数据"),
    btn("icon-btn", ic("moon"), { "aria-label": "切换主题" }));
}
const DOCK = [
  ["feed", "信息广场", "M4 5.5h16M4 12h16M4 18.5h10"],
  ["flash", "财经电报", "M13.5 3 5.5 13.5h6L10.5 21l8-10.5h-6z"],
  ["plaza", "观点广场", "M4 20V9l8-5 8 5v11M9 20v-6h6v6"],
  ["me", "我的", "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 20a7.5 7.5 0 0 1 15 0"],
];
function dock(current) {
  return h("nav", { class: "dock", "aria-label": "主导航" }, DOCK.map(([key, label, d]) => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", d);
    svg.append(path);
    return h("button", { type: "button", "data-go": key, "aria-current": key === current ? "page" : false }, svg, h("span", null, label));
  }));
}
function sheet({ title, lead, tools, size = "", foot }, ...body) {
  return [
    h("div", "proto-scrim"),
    h("section", { class: "k-panel f-panel " + size, role: "dialog", "aria-label": typeof title === "string" ? title : "关注" },
      h("header", "k-head",
        h("div", "f-head-l", lead, typeof title === "string" ? h("h2", null, title) : title),
        h("div", "f-head-r", tools, btn("icon-btn", ic("close"), { "aria-label": "关闭" }))),
      h("div", "k-body", ...body),
      foot && h("div", "f-foot", foot)),
  ];
}
const backBtn = () => btn("icon-btn", ic("back"), { "aria-label": "返回" });

// ── 观点广场（成员登录后的企业广场）─────────────────────
function plazaPage() {
  const tabs = h("nav", { class: "channels bar", id: "plaza-tabs", "aria-label": "观点广场范围" },
    [["最新", true], ["热门"], ["我的发布"], ["我的评论"]].map(([label, on]) => btn("channel", label, { "aria-pressed": on ? "true" : "false" })),
    btn("c-btn primary c-compose", "＋ 发布"));
  const search = h("form", "a-search", h("input", { type: "search", placeholder: "搜索观点、作者或 #话题", "aria-label": "搜索广场" }), btn(null, "搜索"));
  const follow = () => btn("c-btn f-follow", [ic("plus"), "关注作者"], { "data-new": "新增" });
  const post = ({ who, kind, at, text, cite, likes, talks, tone }) => h("article", "c-post",
    h("div", "c-by", h("i", "c-initial" + (tone ? " " + tone : ""), Array.from(who)[0]), h("b", null, who), h("small", null, kind), h("time", null, at)),
    h("p", "c-text", ...text.split(/(#[\p{L}\p{N}_]+)/u).map((part, i) => i % 2 ? btn("a-topic", part) : part)),
    cite && h("div", "c-cite",
      h("div", "c-source", cite.source),
      h("strong", null, cite.title),
      cite.quote && h("blockquote", null, cite.quote),
      h("div", "c-actions", btn("c-btn", "查看发布时原文"), btn("c-btn", "读最新版"), follow())),
    h("div", "a-feedback", btn("a-switch", "赞 " + likes), btn("a-switch", "收藏"), btn("c-btn a-flag", "举报")),
    h("div", "c-actions", btn("c-btn", "讨论 " + talks), btn("c-btn", "引用观点")));
  return h("section", { class: "page", "aria-label": "观点广场" }, mast(), tabs,
    h("div", "plaza", search, h("section", "c-timeline",
      post({ who: "林安", kind: "转发文章", at: "12/15 09:42", likes: 12, talks: 3,
        text: "这篇把订单和交付放在同一条时间线上，补库存的节奏看得更清楚。#制造业",
        cite: { source: "潮汐研究所 · 第 2 版", title: "制造业库存周期观察（示例）", quote: "订单回升领先交付约一个季度，库存去化在三季度末接近尾声。" } }),
      post({ who: "汤宁", kind: "分享划线", at: "12/15 08:15", likes: 5, talks: 1,
        text: "运价和班轮计划要一起看，下次更新样本时我先核对停航记录。",
        cite: { source: "@macro_tide · 第 1 版", title: "航运价格周度跟踪（示例）", quote: "远东—欧洲航线报价连续三周走弱。" } }),
      post({ who: "周禾", kind: "原创观点", at: "12/14 21:30", likes: 8, talks: 4,
        text: "整理访谈时把客户账期和实际回款拆成了两列，现金到账的时间可能差一个季度。" }),
    )));
}

// ── 我的 ─────────────────────────────────────────
function mePage() {
  const row = (label, trailing, cls = "") => btn("me-row " + cls, [h("span", null, label), trailing, ic("right")].filter(Boolean));
  const seg = (items, on) => h("div", "seg", items.map(label => btn(null, label, { "aria-pressed": String(label === on) })));
  const plain = (label, trailing) => h("div", "me-row", h("span", null, label), trailing);
  return h("section", { class: "page", "aria-label": "我的" }, mast(), h("div", "me",
    h("div", "me-card", h("span", "avatar", "林"),
      h("div", null, h("b", null, "林安"), h("small", null, "普通成员")),
      btn(null, "成员中心")),
    h("section", { class: "me-group f-group", "data-new": "新增" }, h("h3", null, "我的关注"),
      h("p", "f-sum", h("span", null, "公众号 ", h("b", null, "7")), h("span", null, "X ", h("b", null, "3")),
        h("span", null, "小红书 ", h("b", null, "1")), h("span", null, "抖音 ", h("b", null, "1"))),
      row("关注列表", h("em", "f-count", "12 个来源")),
      row("需要处理", h("em", "f-count warn", "2")),
      btn("me-row f-add", [h("span", null, "新增关注"), ic("plus")])),
    h("section", "me-group k-library", h("h3", null, "消息与权限"),
      row("消息中心", h("em", "f-count", "3 条未读")), row("我的群组"), row("个人 Bot 检索权限")),
    h("section", "me-group k-library", h("h3", null, "个人知识库"),
      row("我的划线"), row("我的笔记"), row("我的收藏"), row("收藏夹"), row("阅读历史")),
    h("section", "me-group", h("h3", null, "阅读偏好"),
      plain("主题", seg(["浅色", "暗灰"], "浅色")), plain("正文字号", seg(["小", "标准", "大"], "标准"))),
    h("p", "me-note", "领宽科技 · 信息广场")));
}

// ── 抽屉内容 ──────────────────────────────────────
const FOLLOWS = [
  { n: "潮汐研究所", p: "wechat", mine: true, sub: "每 6 小时 · 2 小时前有新文章", st: pill("ok", "正常") },
  { n: "北岸宏观", p: "wechat", tone: "b", sub: "企业统一采集 · 今天 08:10 更新" },
  { n: "@macro_tide", p: "x", mine: true, tone: "c", sub: "正在读取最新一条", st: pill("run", "获取中", true) },
  { n: "小周看盘", p: "xiaohongshu", mine: true, tone: "d", sub: "登录验证已失效，需在本机重新验证", warn: true, st: pill("warn", "需处理") },
  { n: "海风财经", p: "douyin", mine: true, tone: "e", sub: "仅手动 · 主页作品无法核对", warn: true, st: pill("warn", "需处理") },
  { n: "产业观察编辑部", p: "wechat", tone: "b", sub: "企业统一采集 · 昨天 18:30 更新" },
  { n: "港湾观察", p: "wechat", mine: true, tone: "c", sub: "已暂停 · 恢复后按原频率获取", st: pill("mute", "已暂停") },
];
function followRow(f) {
  return btn("f-row", [face(f.n, f.p, f.tone),
    h("span", "f-main", h("span", "f-name", h("b", null, f.n), f.mine ? tag("我添加的", "mine") : tag("企业来源")),
      h("small", f.warn ? "warn" : null, f.sub)),
    f.st, ic("right")]);
}
function listSheet() {
  return sheet({ title: "我的关注", size: "tall", tools: btn("c-btn", "＋ 新增") },
    h("div", "seg", btn(null, "关注中 12", { "aria-pressed": "true" }), btn(null, "已取消 2", { "aria-pressed": "false" })),
    h("div", "f-chips", btn("f-chip", "全部 12", { "aria-pressed": "true" }),
      btn("f-chip", [pf("wechat"), "公众号 7"]), btn("f-chip", [pf("x"), "X 3"]),
      btn("f-chip", [pf("xiaohongshu"), "小红书 1"]), btn("f-chip", [pf("douyin"), "抖音 1"]), btn("f-chip warn", "需处理 2")),
    h("div", "f-list", FOLLOWS.map(followRow)),
    h("p", "f-fine", ic("info"), "关注只在本系统内生效，不会改动你在各平台上的真实关注关系。"));
}

function addSheet() {
  const seg = h("div", "seg f-pfseg", ["wechat", "xiaohongshu", "x", "douyin"].map(p =>
    btn(null, [pf(p), NAME[p]], { "aria-pressed": String(p === "wechat") })));
  const input = h("input", { type: "search", value: "潮汐", placeholder: "名称、原始 ID 或文章链接", "aria-label": "查找公众号" });
  return sheet({ title: "新增关注", size: "tall" },
    seg,
    h("form", "a-search", input, btn(null, "查找")),
    h("p", "f-hint", "支持公众号全名、原始 ID、公众号文章链接。粘贴链接会直接识别作者。"),
    h("p", "f-label", h("span", null, "本系统已有")),
    h("div", "f-cands",
      h("div", "f-cand", face("潮汐研究所", "wechat"),
        h("span", "f-main", h("span", "f-name", h("b", null, "潮汐研究所"), tag("企业来源")), h("small", null, "企业统一采集 · 你还没关注")),
        btn("c-btn outline", "关注")),
      h("div", "f-cand", face("潮汐笔记", "wechat", "c"),
        h("span", "f-main", h("span", "f-name", h("b", null, "潮汐笔记"), tag("我添加的", "mine")), h("small", null, "已在你的关注列表")),
        btn("c-btn done", "已关注"))),
    h("p", "f-label", h("span", null, "平台识别"), h("span", "f-status", h("i", "f-spin"), "正在查找 · 第 3 次")),
    h("div", "f-cands",
      h("div", "f-cand", face("潮汐财经观察", "wechat", "d"),
        h("span", "f-main", h("span", "f-name", h("b", null, "潮汐财经观察")), h("small", null, "公众号 · 本机资料缓存 · 12/14 更新")),
        btn("c-btn outline", "选择"))),
    h("div", { class: "f-more", "data-new": "仅本机授权时出现" },
      h("p", null, "没找到？可以用本机微信的“搜一搜”。会短暂使用这台电脑上的微信，需要你确认后才开始。"),
      btn("btn small ghost", [ic("search"), "在微信搜一搜"])));
}

function confirmSheet() {
  const opt = (name, title, desc, checked) => h("label", "f-option",
    h("input", { type: "radio", name: "fetch", checked }), h("b", null, title), h("small", null, desc));
  return sheet({ title: "确认关注", lead: backBtn(), size: "tall",
    foot: btn("btn primary", "关注并获取最新一篇") },
    h("div", "f-cand big", face("潮汐财经观察", "wechat", "d"),
      h("span", "f-main", h("span", "f-name", h("b", null, "潮汐财经观察")),
        h("small", "wrap", "公众号 · 原始 ID gh_••••3a2f（示例）"),
        h("span", "f-evid", h("span", "ok", "✓ 已核对文章发布者"), h("span", null, "个人关注")))),
    h("div", "f-sec", h("h3", null, "首次获取")),
    h("div", "f-options",
      opt("fetch", "关注并获取最新一篇", "通常 1–3 分钟，完成后可以直接阅读。", true),
      opt("fetch", "仅保存关注", "暂不获取，等下次定时采集或你手动获取。")),
    h("div", "f-card",
      h("div", "f-field", h("span", null, "正文留存", h("small", null, "来源还没有留存规则时，按此天数保存")),
        h("span", "f-num", h("input", { type: "number", value: "1", min: "1", max: "36500", "aria-label": "留存天数" }), "天")),
      h("div", "f-field", h("span", null, "采集频率", h("small", null, "之后可以在关注详情里修改")), freq("仅手动"))),
    h("p", "f-fine", ic("info"), "只在本系统订阅，不会关注你微信里的公众号；不会生成 AI 摘要或朗读。"));
}

function progressSheet() {
  const step = (cls, title, desc, extra) => h("li", cls,
    h("span", "f-dot", cls === "done" ? ic("check") : cls === "on" ? h("i", "f-spin") : null),
    h("span", null, h("b", null, title), h("small", null, desc), extra));
  const done = screen === "done";
  return sheet({ title: "已关注 潮汐财经观察",
    foot: done ? [btn("btn", "回到我的关注"), btn("btn primary", "打开文章")] : btn("btn", "关闭，稍后在关注详情查看") },
    h("ol", "f-steps",
      step("done", "已保存关注", "已加入你的关注列表"),
      step("done", "采集任务已创建", "任务在后台排队，关掉这里也会继续"),
      step(done ? "done" : "on", "读取最新一篇", done ? "已核对发布者与发布时间" : "正在读取主页最新发布 · 已等待 40 秒"),
      step(done ? "done" : "", "已入库", done ? "正文与图片已保存，留存 1 天" : "完成后可以直接阅读")),
    done && h("div", "f-article",
      h("div", "byline", pf("wechat"), h("b", null, "潮汐财经观察"), h("time", null, "12/15 07:30")),
      h("strong", null, "四季度出口订单的三个变化（示例）"),
      h("p", null, "新兴市场订单占比继续上升，传统市场补库存意愿偏弱，价格竞争压力仍在……")),
    !done && h("p", "f-fine", ic("clock"), "状态会自动刷新。超过 6 分钟还没完成，可以稍后在关注详情里查看结果。"));
}

const FREQ = ["仅手动", "每 15 分钟", "每小时", "每 6 小时", "每天"];
const freq = (on) => h("select", { class: "f-select", "aria-label": "采集频率" }, FREQ.map(label => h("option", { selected: label === on }, label)));
const facts = (pairs) => h("dl", "f-facts", pairs.map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, v))));
const article = (title, at, p = "wechat", who) => btn("item", [
  h("div", "byline", pf(p), h("b", null, who), h("time", null, at)), h("h3", null, title)]);

function detailSheet() {
  return sheet({ title: h("span", "f-head-l", face("潮汐研究所", "wechat"), h("h2", null, "潮汐研究所")), size: "tall" },
    h("div", "f-state", pill("ok", "正常采集"), tag("我添加的", "mine"), h("span", null, "公众号 · 个人关注")),
    facts([["采集频率", "每 6 小时"], ["下次采集", "今天 14:00"], ["上次成功", "今天 08:02"], ["最近新文章", "2 小时前"]]),
    h("div", "f-sec", h("h3", null, "最近文章"), btn("c-btn", "全部文章")),
    h("div", "f-articles",
      article("制造业库存周期观察（示例）", "12/15 06:40", "wechat", "潮汐研究所"),
      article("三季度工业企业利润拆解（示例）", "12/13 20:05", "wechat", "潮汐研究所")),
    h("div", "f-card", h("div", "f-field", h("span", null, "采集频率"), freq("每 6 小时"))),
    h("div", "f-acts",
      btn("btn primary wide", "立即获取最新一篇"),
      btn("btn", "采集记录"), btn("btn", "暂停采集"),
      btn("btn danger wide", "取消关注")));
}

function orgSheet() {
  return sheet({ title: h("span", "f-head-l", face("北岸宏观", "wechat", "b"), h("h2", null, "北岸宏观")), size: "tall" },
    h("div", "f-state", pill("ok", "正常采集"), tag("企业来源"), h("span", null, "公众号")),
    facts([["采集频率", "每小时"], ["下次采集", "今天 11:00"], ["上次成功", "今天 10:00"], ["最近新文章", "今天 07:55"]]),
    h("div", { class: "f-callout info", "data-new": "成员视角" }, ic("lock"),
      h("span", null, "这个来源由企业统一维护，采集频率和暂停由管理员设置。你可以随时取消关注；其他同事仍关注时，企业采集照常进行。")),
    h("div", "f-sec", h("h3", null, "最近文章"), btn("c-btn", "全部文章")),
    h("div", "f-articles",
      article("十二月流动性展望（示例）", "12/15 07:55", "wechat", "北岸宏观"),
      article("地产销售的季节性与政策节奏（示例）", "12/14 19:20", "wechat", "北岸宏观"),
      article("信用利差为何持续收窄（示例）", "12/13 08:30", "wechat", "北岸宏观")),
    h("div", "f-acts", btn("btn danger wide", "取消关注")));
}

function douyinSheet() {
  return sheet({ title: h("span", "f-head-l", face("海风财经", "douyin", "e"), h("h2", null, "海风财经")), size: "tall" },
    h("div", "f-state", pill("warn", "需处理"), tag("我添加的", "mine"), h("span", null, "抖音 · 仅手动获取")),
    h("div", "f-callout", ic("alert"),
      h("span", null, h("b", null, "主页作品区未显示可核对的作品，"), "无法判断最新一条。可粘贴公开作品链接手动获取。")),
    h("div", "f-sec", h("h3", null, "获取指定作品")),
    h("div", "f-work", h("input", { class: "k-input", type: "url", placeholder: "粘贴抖音作品链接", "aria-label": "作品链接" }), btn("btn primary", "获取")),
    btn("btn ghost", "从主页获取最新一条"),
    h("p", "f-fine", ic("info"), "抖音只支持手动获取：不开启定时采集，失败后也不会自动重试。主页最新作品与图集识别仍在完善，按接口实际能力显示。"),
    facts([["上次获取", "12/14 21:05"], ["获取结果", "未入库"], ["失败环节", "查找最新内容"], ["最近新作品", "12/10 19:40"]]),
    h("div", "f-acts", btn("btn", "采集记录"), btn("btn danger", "取消关注")));
}

function authorSheet() {
  return sheet({ title: "关注作者", size: "short",
    foot: [btn("btn", "取消"), btn("btn primary", "关注")] },
    h("p", "f-hint", "根据文章链接识别作者。关注只在本系统生效。"),
    h("div", "f-cand big", face("潮汐研究所", "wechat"),
      h("span", "f-main", h("span", "f-name", h("b", null, "潮汐研究所"), tag("企业来源")),
        h("small", "wrap", "公众号 · 企业统一采集 · 你还没关注"),
        h("span", "f-evid", h("span", "ok", "✓ 与《制造业库存周期观察》发布者一致")))),
    h("p", "f-fine", ic("info"), "关注后会出现在「我的关注」里，新文章照常出现在信息广场。"));
}

function unfollowSheet() {
  return sheet({ title: "取消关注 潮汐研究所？", size: "short",
    foot: [btn("btn", "再想想"), btn("btn danger", "取消关注")] },
    h("p", "f-hint", "只取消你在本系统的订阅，你在微信里的关注不受影响。"),
    h("p", "f-hint", "已收录的文章仍可阅读；之后可以在「我的关注 · 已取消」里恢复。"));
}

// ── 画面组装 ──────────────────────────────────────
const SCREENS = {
  plaza: ["观点广场（成员登录后）", () => [plazaPage(), dock("plaza")]],
  author: ["观点广场 · 关注作者", () => [plazaPage(), dock("plaza"), ...authorSheet()]],
  me: ["我的", () => [mePage(), dock("me")]],
  list: ["我的关注 · 列表", () => [mePage(), dock("me"), ...listSheet()]],
  add: ["新增关注 · 查找", () => [mePage(), dock("me"), ...addSheet()]],
  confirm: ["新增关注 · 确认", () => [mePage(), dock("me"), ...confirmSheet()]],
  progress: ["新增关注 · 首次获取中", () => [mePage(), dock("me"), ...progressSheet()]],
  done: ["新增关注 · 获取完成", () => [mePage(), dock("me"), ...progressSheet()]],
  detail: ["关注详情 · 我添加的", () => [mePage(), dock("me"), ...detailSheet()]],
  org: ["关注详情 · 企业来源（成员）", () => [mePage(), dock("me"), ...orgSheet()]],
  douyin: ["关注详情 · 抖音", () => [mePage(), dock("me"), ...douyinSheet()]],
  unfollow: ["取消关注确认", () => [mePage(), dock("me"), ...unfollowSheet()]],
};
const app = document.getElementById("app");
if (SCREENS[screen]) {
  document.title = SCREENS[screen][0] + " · 示例";
  app.replaceChildren(...SCREENS[screen][1]());
} else {
  app.replaceChildren(h("section", "page", mast(), h("nav", "proto-index",
    Object.entries(SCREENS).map(([key, [label]]) => h("a", { href: "?s=" + key }, label, h("small", null, "?s=" + key))))));
}
