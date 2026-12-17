// 新增关注与关注管理的静态原型。所有名称、ID、时间都是示例，不连数据中台。
// 打开 http://127.0.0.1:4177/follow/?s=confirm 等，底部条切换状态。
const SCREENS = [["confirm", "① 搜索与确认"], ["progress", "② 首采结果"], ["ask", "③ 搜一搜确认"], ["desktop", "④ 搜一搜选号"], ["manage", "⑤ 来源管理·公众号"], ["douyin", "⑥ 来源管理·抖音"]];
const s = new URLSearchParams(location.search).get("s") || "confirm";

const P = {
  overview: '<path d="M3 12h4l3-8 4 16 3-8h4"/>', sources: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  jobs: '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>', stats: '<path d="M5 20V11M12 20V4M19 20v-7"/>',
  read: '<path d="M3 5h6a3 3 0 0 1 3 3v12a2.5 2.5 0 0 0-2.5-2H3zM21 5h-6a3 3 0 0 0-3 3v12a2.5 2.5 0 0 1 2.5-2H21z"/>',
  plaza: '<path d="M4 5h16v11H10l-6 4z"/>', highlight: '<path d="M14.5 4.5l5 5L11 18H6v-5zM4 21h16"/>',
  bot: '<path d="M12 3.5l1.9 4.6 4.6 1.9-4.6 1.9L12 16.5l-1.9-4.6L5.5 10l4.6-1.9z"/><path d="M18.5 15l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>',
  moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>', retry: '<path d="M20 12a8 8 0 1 1-2.4-5.7"/><path d="M20 4v5h-5"/>',
  play: '<path d="M8 5.5l10 6.5-10 6.5z"/>', plus: '<path d="M12 5v14M5 12h14"/>', search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
  alert: '<path d="M12 4l9 16H3z"/><path d="M12 10v4.5M12 17.5v.01"/>', pause: '<path d="M9 6v12M15 6v12"/>',
  out: '<path d="M14 4h6v6M20 4l-8.5 8.5M18 14v6H4V6h6"/>', check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>', x: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  right: '<path d="M9.5 6l6 6-6 6"/>', left: '<path d="M14.5 6l-6 6 6 6"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  shield: '<path d="M12 3.5l7 3v5c0 4.2-3 7.6-7 9-4-1.4-7-4.8-7-9v-5z"/>', info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5M12 8v.01"/>',
};
const icon = (n) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${P[n] || ""}</svg>`;
const PF = { wechat: ["公众号", "assets/platform-wechat.svg"], xiaohongshu: ["小红书", "assets/platform-xiaohongshu.svg"], douyin: ["抖音", "assets/platform-douyin.svg"], x: ["X", "assets/platform-x.svg"],
  cls: ["财联社电报", null, "财", "#c8102e"], jin10: ["金十数据", null, "金十", "#1f5fbf"] };
const pf = (id, size = "") => { const [, src, mark, tone] = PF[id]; return `<span class="pf-icon ${size}" aria-hidden="true">${src ? `<img src="${src}" alt="">` : `<b style="--tone:${tone}">${mark}</b>`}</span>`; };

// ── 左侧栏：与 web/pc/app.mjs 相同的结构；新增关注属于来源管理 ──
document.getElementById("rail").innerHTML = `
  <div class="brand"><i class="brand-mark" aria-hidden="true"></i><div class="brand-text"><b>领宽科技</b><span>信息广场 · 运营台</span></div></div>
  <div class="rail-scroll">
    <nav class="nav-group"><div class="nav-title">运营</div>
      <a class="nav" href="#">${icon("overview")}<span class="nav-label">采集总览</span><span class="count">3</span></a>
      <a class="nav on" href="#" aria-current="page">${icon("sources")}<span class="nav-label">来源管理</span></a>
      <a class="nav" href="#">${icon("jobs")}<span class="nav-label">任务记录</span></a>
      <a class="nav" href="#">${icon("stats")}<span class="nav-label">内容统计</span></a></nav>
    <nav class="nav-group"><div class="nav-title">内容</div>
      <a class="nav" href="#">${icon("read")}<span class="nav-label">阅读</span></a>
      <a class="nav" href="#">${icon("plaza")}<span class="nav-label">广场</span><span class="count quiet">待开放</span></a>
      <a class="nav" href="#">${icon("highlight")}<span class="nav-label">我的划线</span><span class="count quiet">待开放</span></a></nav>
    <nav class="nav-group"><div class="nav-title">平台</div>
      ${["wechat", "xiaohongshu", "douyin", "x", "cls", "jin10"].map((id) => `<a class="nav" href="#"><span class="pf-icon" aria-hidden="true">${pf(id).replace(/^<span class="pf-icon " aria-hidden="true">|<\/span>$/g, "")}<i class="pf-dot${id === "xiaohongshu" ? " bad" : ""}"></i></span><span class="nav-label">${PF[id][0]}</span>${id === "xiaohongshu" ? '<span class="count">1</span>' : ""}</a>`).join("")}</nav>
    <nav class="nav-group"><a class="nav bot" href="#">${icon("bot")}<span class="nav-label">Tang-Bot</span></a></nav>
  </div>
  <div class="rail-foot"><span class="who">中台本机开发身份</span><button class="icon-btn" aria-label="切换到深色">${icon("moon")}</button></div>`;

document.getElementById("proto").innerHTML = `<span>原型 · 示例数据</span>${SCREENS.map(([k, l]) => `<a href="?s=${k}"${k === s ? ' aria-current="page"' : ""}>${l}</a>`).join("")}`;

// ── 新增关注页的公共部分 ──
const segment = (on) => `<div class="pf-seg" role="group" aria-label="平台">${["wechat", "xiaohongshu", "x", "douyin"].map((id) => `<button type="button" aria-pressed="${id === on}">${pf(id, "sm")}${PF[id][0]}</button>`).join("")}</div>`;
const followHead = `<nav class="crumbs"><a href="#">来源管理</a>${icon("right")}<span>新增关注</span></nav>
  <div class="head"><div><h1>新增关注</h1><p class="sub">关注只保存在数据中台，不会改动你在微信、小红书、X、抖音上的真实关注。确认后最多先取最新一条。</p></div></div>`;
const caps = (desktop) => `<div class="caps">
    <span class="tag ok">平台开关开着</span><span class="tag ok">可定时采集</span><span class="tag ok">新版采集器</span>
    <span class="tag ok">本机微信索引已授权</span>${desktop ? '<span class="tag ok">微信搜一搜已授权</span>' : '<span class="tag off">微信搜一搜未授权</span>'}
    <span class="accepts">可以输入：${desktop ? "关键词、" : ""}公众号全名、gh_ 开头的原始 ID、公众号主页或文章链接。${desktop ? "「在微信搜一搜」会短暂占用本机微信，只在你点击时进行。" : ""}</span></div>`;
const face = (ch, id, cls = "") => `<span class="face ${cls}">${ch}${pf(id)}</span>`;

function candidate({ ch = "中", name, platform = "wechat", tags = "", ids, bio, meta = [], side = "", selected = false }) {
  // 卡片是列表项，选择、管理、恢复关注是卡片里独立的按钮（按钮不能嵌套）。
  return `<div class="cand" role="listitem" aria-selected="${selected}">${face(ch, platform)}
    <div><div class="name">${name}${tags}</div><div class="ids">${ids}</div>${bio ? `<div class="bio">${bio}</div>` : ""}
      ${meta.length ? `<div class="meta">${meta.map((m) => `<span>${m}</span>`).join("")}</div>` : ""}</div>
    <div class="side">${side}</div></div>`;
}

const wechatResults = (followed) => `
  <div class="ext-status">${icon("check")}<div><b>本机微信资料匹配到 1 个公众号</b><small>按全名精确匹配 · 资料时间 今天 09:42 · 选中后 10 分钟内有效</small></div></div>
  <div class="result-group"><div class="section-head"><h2>已在本系统</h2><span class="note">0 个</span></div>
    <p class="group-note">本系统还没有匹配「中国基金报」的来源。</p></div>
  <div class="result-group"><div class="section-head"><h2>平台识别</h2><span class="note">选中后会再核对一次身份和采集条件</span></div>
    <div class="cands" role="list">${candidate({ name: "中国基金报", tags: followed ? '<span class="tag ok">已关注</span>' : '<span class="tag ok">可采集</span>',
      ids: "gh_示例0000001 · 微信本机资料（全名匹配）", bio: "示例简介：基金行业新闻与市场观察。",
      meta: ["最近发布 今天 07:30", "资料时间 今天 09:42"], selected: true,
      side: followed ? '<a class="btn small" href="?s=manage">管理关注</a>' : '<span class="tag">已选择</span>' })}</div></div>`;

const searchForm = (value, { desktop = false, kind } = {}) => `
  <form class="follow-search" onsubmit="return false"><label class="field">${icon("search")}<input value="${value}" aria-label="输入博主名称、账号或链接"></label>
    <button class="btn primary">${icon("search")}搜索</button>${desktop ? `<button class="btn" type="button">${pf("wechat", "sm")}在微信搜一搜</button>` : ""}</form>
  ${kind ? `<p class="input-kind">${icon("info")}${kind}</p>` : ""}`;

// ── ① 搜索与确认 ──
function confirmScreen() {
  return `<section class="pane">${followHead}${segment("wechat")}${caps(false)}
    ${searchForm("中国基金报", { kind: "按名称查找：先查本系统已有来源，再查本机微信资料。粘贴主页或文章链接时改为按链接识别作者。" })}
    ${wechatResults(false)}</section>
  <aside class="inspector" aria-label="确认关注">
    <div class="cand-head">${face("中", "wechat")}<div><h3>中国基金报</h3><p class="sub">公众号 · gh_示例0000001</p></div></div>
    <ul class="checks">
      <li>${icon("check")}<span>已核对公众号身份<small>本机微信资料按全名匹配，资料时间 今天 09:42</small></span></li>
      <li>${icon("check")}<span>预检通过，可以采集<small>平台开关开着，新版采集器在后台读取</small></span></li>
      <li>${icon("check")}<span>你还没有关注这个公众号</span></li></ul>
    <dl class="facts"><dt>范围</dt><dd>个人关注，只有你可见</dd><dt>最近发布</dt><dd>今天 07:30</dd><dt>认证</dt><dd><span class="sample">未取得</span></dd></dl>
    <div class="form-block"><div class="label" style="margin:0"><span>本次获取</span></div>
      <div class="choice">
        <label><input type="radio" name="fetch" checked><span><b>关注并获取最新一篇</b><small>只取主页最新头条，不回补历史</small></span></label>
        <label><input type="radio" name="fetch"><span><b>仅保存关注</b><small>不建采集任务，以后在来源管理里手动获取</small></span></label></div>
      <div class="form-row"><span>留存天数</span><span class="num-field"><input type="number" value="1" min="1" max="36500" aria-label="留存天数">天</span></div>
      <p class="hint" style="margin-top:-4px">新来源还没有留存规则时，按这个天数保存正文、媒体和原始数据；已有规则不改。</p>
      <div class="form-row"><span>采集频率</span><select class="select" aria-label="采集频率"><option>不定时，只在手动时采集</option><option>每 1 小时</option><option>每 6 小时</option><option>每天</option></select></div></div>
    <p class="fineprint">${icon("shield")}只改数据中台里的本地订阅，不会在微信里关注；不触发 AI 摘要和朗读。</p>
    <div class="insp-actions"><button class="btn">返回结果</button><button class="btn primary">${icon("plus")}关注并获取最新一篇</button></div>
  </aside>`;
}

// ── ② 首采结果 ──
function progressScreen() {
  return `<section class="pane">${followHead}${segment("wechat")}${caps(false)}${searchForm("中国基金报")}${wechatResults(true)}</section>
  <aside class="inspector" aria-label="关注结果">
    <div class="cand-head">${face("中", "wechat")}<div><h3>中国基金报<span class="tag ok">已关注</span></h3><p class="sub">公众号 · 个人关注 · gh_示例0000001</p></div></div>
    <ol class="steps">
      <li class="done"><span class="dot">${icon("check")}</span><span><b>已保存关注，首采任务已创建</b><small>中台返回 202；关注和任务在同一事务里提交</small></span><time>09:43:05</time></li>
      <li class="done"><span class="dot">${icon("check")}</span><span><b>采集程序已领取</b><small>新版采集器后台读取，第 1 次尝试</small></span><time>09:43:11</time></li>
      <li class="done"><span class="dot">${icon("check")}</span><span><b>已获取最新一篇</b><small>作者核对一致，用时 38 秒</small></span><time>09:43:49</time></li></ol>
    <p class="hint" style="margin-top:-8px">任务进行中时每 3 秒刷新一次状态；离开页面后，可在来源管理里看到同一任务。</p>
    <div class="article-card"><span class="k">${icon("check")}已入库，可以阅读</span><b>示例：公募基金四季度调仓观察</b><small>发布于 今天 07:30 · 正文和 3 张图片可读</small>
      <a class="btn small primary" href="#">${icon("read")}打开文章</a></div>
    <dl class="facts"><dt>定时采集</dt><dd>未开启，可在来源管理里设置</dd><dt>留存</dt><dd>1 天（新来源首次补齐）</dd></dl>
    <div class="insp-actions"><button class="btn">${icon("plus")}继续新增</button><a class="btn primary" href="?s=manage">在来源管理查看</a></div>
  </aside>`;
}

// ── ③④ 微信搜一搜：先确认，再选号核对 ──
const deskCards = [
  { name: "中国基金报", ids: "微信搜一搜 · 主体 中国基金报社有限公司（示例）", bio: "示例简介：基金行业新闻与市场观察。", selected: true },
  { name: "中国基金网", ids: "微信搜一搜 · 主体 示例信息科技有限公司", bio: "示例简介：基金净值与产品资讯。" },
  { name: "中国基金业观察", ids: "微信搜一搜 · 个人主体（示例）", bio: "示例简介：行业评论。" },
];
function desktopPane(results) {
  return `<section class="pane">${followHead}${segment("wechat")}${caps(true)}${searchForm("中国基金", { desktop: true })}
    ${results ? `<div class="ext-status">${icon("check")}<div><b>微信搜一搜返回 3 个公众号</b><small>读取于 今天 09:30 · 选择后打开该公众号主页刷新资料，再核对身份；不会在微信里关注</small></div></div>
    <div class="result-group"><div class="section-head"><h2>已在本系统</h2><span class="note">1 个</span></div>
      <div class="cands" role="list">${candidate({ ch: "示", name: "示例基金研究", tags: '<span class="tag off">已取消关注</span>', ids: "公众号 · 企业公共来源 · gh_示例0000002", meta: ["已采集 18 篇，取消关注后保留"], side: '<button class="btn small">恢复关注</button>' })}</div></div>
    <div class="result-group"><div class="section-head"><h2>微信搜一搜</h2><span class="note">同名并列，不默认选中；选择后核对</span></div>
      <div class="cands" role="list">${deskCards.map((c) => candidate({ ...c, ch: c.name[0], side: c.selected ? '<span class="tag warn">核对中</span>' : '<button class="btn small">选择</button>' })).join("")}</div></div>` : ""}
  </section>`;
}
function askScreen() {
  setTimeout(() => {
    const d = document.getElementById("dialog");
    d.innerHTML = `<form method="dialog" class="dlg"><h2>在微信搜一搜「中国基金」</h2>
      <div class="dlg-body"><p>会短暂占用这台电脑上的微信：切到搜一搜，读取公众号结果卡片。期间请保持微信窗口打开，不要操作微信。</p>
        <p>只读取搜索结果，不会在微信里关注任何公众号。</p>
        <p class="hint">同一时间只处理一个搜一搜请求；25 秒内没被本机领取会过期，需要重新发起。</p></div>
      <div class="actions"><button class="btn" value="cancel">取消</button><button class="btn primary" value="ok">${pf("wechat", "sm")}开始搜一搜</button></div></form>`;
    d.showModal();
  });
  return `${desktopPane(false)}<aside class="inspector"><div class="empty"><b>还没有结果</b>普通搜索只查本系统和本机微信资料；关键词要在微信搜一搜里找。</div></aside>`;
}
function desktopScreen() {
  return `${desktopPane(true)}
  <aside class="inspector" aria-label="核对公众号">
    <div class="cand-head">${face("中", "wechat")}<div><h3>中国基金报</h3><p class="sub">公众号 · 主体 中国基金报社有限公司（示例）</p></div></div>
    <ul class="checks">
      <li>${icon("check")}<span>已选择搜一搜结果<small>读取于 今天 09:30</small></span></li>
      <li class="wait"><span class="spin" aria-hidden="true"></span><span>正在打开公众号主页刷新资料<small>每 2.5 秒查询一次，第 3 次，最多 32 次；请不要操作微信窗口</small></span></li>
      <li class="wait">${icon("info")}<span>核对身份、关注状态和采集条件<small>主页名称与主体都要和所选结果一致</small></span></li></ul>
    <div class="callout off"><b>为什么要打开主页</b>搜一搜结果只有名称和主体，打开主页后才能拿到原始 ID 和最新头条，确认是同一个公众号后才能关注。</div>
    <div class="insp-actions"><button class="btn">停止核对</button><button class="btn primary" disabled>确认关注</button></div>
  </aside>`;
}

// ── ⑤⑥ 来源管理：表格不变，详情增加关注状态、暂停恢复、最近文章、抖音指定作品 ──
const band = (seed) => `<div class="band" role="img" aria-label="过去 24 小时">${Array.from({ length: 24 }, (_, i) => {
  const v = (i * 7 + seed * 13) % 11; const c = seed === 9 ? "p" : v === 3 && seed === 4 ? "f" : i % (seed + 3) === 0 ? "" : "n";
  return `<i class="${c}"></i>`; }).join("")}<span class="now" style="left:calc(100% - 1px)"></span></div>`;
const ROWS = [
  { id: "fund", name: "示例基金观察", pf: "wechat", scope: "企业公共", state: ["", "定时采集"], cad: "每 6 小时<small class=\"dim\">下次 今天 15:05</small>", n: 36, last: "今天 09:05", seed: 1 },
  { id: "new", name: "中国基金报", pf: "wechat", scope: "个人", state: ["", "手动采集"], cad: '<span class="sample">手动</span>', n: 1, last: "今天 09:43", seed: 2, mine: true },
  { id: "wait", name: "示例财经快评", pf: "wechat", scope: "企业公共", state: ["warn", "等待微信刷新"], cad: "每 6 小时", n: 23, last: "昨天 18:10", seed: 3 },
  { id: "xhs", name: "示例投研笔记", pf: "xiaohongshu", scope: "企业公共", state: ["bad", "需要登录：本机的平台登录会话失效"], cad: "每 1 小时", n: 12, last: "昨天 22:40", seed: 4 },
  { id: "dy", name: "示例财经博主", pf: "douyin", scope: "个人", state: ["bad", "未确认主页最新作品"], cad: '<span class="sample">仅手动</span>', n: 4, last: "昨天 20:15", seed: 5 },
  { id: "x", name: "示例宏观观察", pf: "x", scope: "企业公共", state: ["warn", "排队中"], cad: "每 4 小时<small class=\"dim\">下次 今天 13:20</small>", n: 58, last: "今天 08:58", seed: 6 },
  { id: "paused", name: "示例行业周报", pf: "wechat", scope: "企业公共", state: ["off", "已暂停"], cad: '<span class="sample">每天，来源已暂停</span>', n: 40, last: "12 月 10 日 08:00", seed: 9 },
];
function sourcesPane(selected) {
  return `<section class="pane">
    <div class="head"><div><h1>来源管理</h1><p class="sub">关注中 91 个来源，其中 2 个是你的个人关注；另有 6 个已取消关注。频率按来源设置，可设 5 分钟到 7 天。</p></div>
      <div class="tools"><a class="btn primary" href="?s=confirm">${icon("plus")}新增关注</a></div></div>
    <div class="section-head" style="margin-bottom:12px">
      <div class="chips" role="group" aria-label="状态筛选">${[["需要处理", 3], ["全部", 91, true], ["定时采集", 80], ["未设定时", 9], ["已暂停", 1], ["已取消关注", 6]].map(([l, n, on]) => `<button class="chip" aria-pressed="${Boolean(on)}">${l}<span class="n">${n}</span></button>`).join("")}</div>
      <div class="tools"><select class="select" aria-label="平台"><option>全部平台</option></select><label class="field">${icon("search")}<input placeholder="搜索名称或账号" aria-label="搜索来源"></label></div></div>
    <p class="sample" style="margin:-4px 0 12px">（原型省略：统一定时面板、批量操作条保持现状）</p>
    <div class="table-wrap"><table class="grid t-sources"><thead><tr><th style="width:36px"><input type="checkbox" aria-label="全选"></th><th>来源</th><th>状态</th><th>采集</th><th>过去 24 小时</th><th class="num">内容</th><th>上次成功</th></tr></thead>
      <tbody>${ROWS.map((r) => `<tr aria-selected="${r.id === selected}"><td><input type="checkbox" aria-label="选择"></td>
        <td class="main">${r.name}${r.mine ? '<span class="tag personal">新关注</span>' : ""}<small class="pf-line">${pf(r.pf, "xs")}${PF[r.pf][0]} · ${r.scope}</small></td>
        <td><span class="state ${r.state[0]}">${r.state[1]}</span></td><td>${r.cad}</td><td>${band(r.seed)}</td><td class="num">${r.n}</td><td>${r.last}</td></tr>`).join("")}</tbody></table></div>
  </section>`;
}
const recent = (items, total) => `<div><div class="label"><span>最近文章</span><a href="#" class="sample">全部 ${total} 篇</a></div>
  <ul class="mini-list">${items.map(([t, at]) => `<li><a href="#"><span>${t}</span><time>${at}</time></a></li>`).join("")}</ul></div>`;
function manageScreen() {
  return `${sourcesPane("fund")}
  <aside class="inspector" aria-label="来源详情">
    <div class="insp-head"><h3>示例基金观察</h3><p class="sub pf-line">${pf("wechat", "xs")}公众号 · 企业公共来源 · gh_示例0000003</p>
      <div class="follow-state"><span class="tag ok">关注中</span><span class="tag off">定时 每 6 小时</span><span class="tag off">新版采集器</span></div></div>
    <div><div class="label"><span>采集状态</span><button class="link-btn">${icon("retry")} 刷新</button></div>
      <dl class="facts"><dt>当前任务</dt><dd><span class="state warn">排队中</span> · 定时触发</dd><dt>上次检查</dt><dd>今天 09:05，没有更新</dd>
        <dt>上次新内容</dt><dd>昨天 21:12</dd><dt>下次采集</dt><dd>今天 15:05</dd></dl></div>
    <div class="insp-band"><div class="label"><span>过去 24 小时</span><span>每 6 小时</span></div>${band(1)}<div class="band-axis"><span>10</span><span>16</span><span>22</span><span>04</span><span>10</span></div></div>
    <div><div class="label"><span>最近的任务</span><a href="#" class="sample">全部任务</a></div>
      <ol class="attempts"><li><span class="no ok">1</span><span>成功 · 定时<small>耗时 41 秒 · 没有更新</small></span><time>今天 09:05</time></li>
        <li><span class="no ok">1</span><span>成功 · 定时<small>耗时 52 秒 · 新内容 1 篇</small></span><time>昨天 21:12</time></li>
        <li><span class="no">2</span><span>失败 · 手动<small>本机微信未登录 · 读取主页阶段</small></span><time>昨天 14:30</time></li></ol></div>
    <div><div class="label"><span>定时采集</span></div>
      <div class="freq-row"><select class="select" aria-label="采集频率"><option>每 6 小时</option></select><button class="switch" role="switch" aria-checked="true" aria-label="定时采集"></button><span>定时</span></div></div>
    ${recent([["示例：债基规模创新高背后的三个变化", "昨天 21:00"], ["示例：本周新发基金一览", "12 月 13 日"], ["示例：基金经理调研热度榜", "12 月 12 日"]], 36)}
    <div class="insp-actions wrap"><button class="btn">${icon("play")}立即采集一次</button><button class="btn">${icon("pause")}暂停采集</button><a class="btn primary" href="#">看最新内容</a></div>
    <div class="insp-quiet"><button class="link-btn danger">取消关注这个来源</button></div>
  </aside>`;
}
function douyinScreen() {
  return `${sourcesPane("dy")}
  <aside class="inspector" aria-label="来源详情">
    <div class="insp-head"><h3>示例财经博主</h3><p class="sub pf-line">${pf("douyin", "xs")}抖音 · 个人来源 · sec_uid MS4w…示例</p>
      <div class="follow-state"><span class="tag ok">关注中</span><span class="tag off">仅手动获取</span></div></div>
    <div class="callout warn"><b>没能确认主页最新作品</b>主页作品区没有可核对的作品。抖音失败后不会自动重试；可以粘贴这个作者的公开作品链接，只获取指定作品。<small class="code">no_new_visible_cards · 查找最新内容阶段</small></div>
    <div><div class="label"><span>采集状态</span><button class="link-btn">${icon("retry")} 刷新</button></div>
      <dl class="facts"><dt>当前任务</dt><dd><span class="state bad">失败</span> · 手动 · 从主页找最新</dd><dt>上次检查</dt><dd>昨天 20:15</dd><dt>上次新内容</dt><dd>12 月 12 日 19:02（指定作品）</dd><dt>采集方式</dt><dd>只在你点击时获取一次</dd></dl></div>
    <div><div class="label"><span>获取指定作品</span></div>
      <div class="work-row"><input placeholder="粘贴抖音作品或分享链接" aria-label="抖音作品或分享链接"><button class="btn primary">获取此作品</button></div>
      <p class="hint">只获取这一个作品，核对作者后入库；不算作「最新」检查，也不会改动定时设置。</p></div>
    ${recent([["示例：三分钟看懂降准", "12 月 12 日"], ["示例：基金定投的三个误区", "12 月 9 日"], ["示例：年终奖怎么理财", "12 月 2 日"]], 4)}
    <div class="insp-actions wrap"><button class="btn">${icon("play")}从主页获取最新一条</button><button class="btn">${icon("pause")}暂停采集</button></div>
    <div class="insp-quiet"><button class="link-btn danger">取消关注这个来源</button></div>
  </aside>`;
}

const view = document.getElementById("view");
view.innerHTML = ({ confirm: confirmScreen, progress: progressScreen, ask: askScreen, desktop: desktopScreen, manage: manageScreen, douyin: douyinScreen }[s] ?? confirmScreen)();
document.title = `${SCREENS.find(([k]) => k === s)?.[1] ?? ""} · 新增关注原型`;
