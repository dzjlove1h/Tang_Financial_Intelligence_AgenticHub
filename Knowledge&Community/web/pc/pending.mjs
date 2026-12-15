// 尚未开放的入口：观点池、广场（依赖知识社区后端），以及 Tang-Bot 对话外壳（智能体平台单独开发）。
import { esc, icon, pfIcon } from "./ui.mjs";
import { BOT_CONTEXT } from "./reading.mjs";

const plan = "按 Data_Platform/docs/021-统一登录与知识社区方案.md 实施：先统一登录，再建知识社区服务。";

export function highlightsPage(view) {
  view.className = "view";
  view.innerHTML = `<section class="pane"><div class="hl-page">
    <div class="head"><div><h1>观点池</h1><p class="sub">所有成员的划线和笔记，汇总在一处。</p></div></div>
    <div class="empty"><b>待开放</b>观点池读取知识社区后端里全部成员的划线和笔记，运营台只在内网使用，不另设查看权限。${esc(plan)}<br>
      开放后：文章改版时按原文和前后文找新位置，找不到的单独列出，不会悄悄丢掉。</div>
    <p style="margin-top:16px"><a class="btn" href="#/reading">${icon("read")}先去阅读</a></p></div></section>`;
}

export function plazaPage(view) {
  view.className = "view";
  view.innerHTML = `<section class="pane"><div class="hl-page">
    <div class="head"><div><h1>广场</h1><p class="sub">企业内部同事分享的文章、划线和看法。</p></div></div>
    <div class="empty"><b>待开放</b>转发和评论需要知识社区后端和中台的引用授权。${esc(plan)}<br>
      开放后：转发整篇或一段划线时先预览将公开的文字，引用按授权生成快照，撤回后所有入口一起失效。</div></div></section>`;
}

// Tang-Bot 外壳：只负责入口、上下文和对话界面。还没接入任何模型，发送不会调用 AI。
const thread = [];
export function botPage(view, rerender) {
  view.className = "view";
  let context = [];
  try { context = JSON.parse(sessionStorage.getItem(BOT_CONTEXT) || "[]").filter((c) => c?.id).slice(0, 10); } catch { /* 忽略损坏的上下文 */ }
  view.innerHTML = `<div class="botpage">
    <section class="chat">
      <div class="chat-scroll"><div class="chat-inner">
        <div class="bot-title"><span class="bot-mark">${icon("bot")}</span><div><h1>Tang-Bot</h1><p>问采集、问文章、问划线。由智能体平台单独开发。</p></div></div>
        ${thread.length ? thread.map((m) => m.role === "user"
          ? `<div class="msg user">${esc(m.text)}${m.context.length ? `<div class="ctx">${m.context.map((c) => `<span class="ctx-chip">${pfIcon(c.platform, { size: "xs" })}${esc(c.title)}</span>`).join("")}</div>` : ""}</div>`
          : `<div class="msg botmsg"><span class="bot-mark">${icon("bot")}</span><div class="callout off"><b>Tang-Bot 还没接入</b>智能体平台上线后，这里会显示它查了哪些数据、引用了哪几段。这次的问题没有发给任何模型。</div></div>`).join("")
          : `<div class="empty"><b>还没接入智能体</b>这里是 Tang-Bot 的入口和对话外壳。可以先把文章带进来、写好问题，接入后直接可用。</div>`}
      </div></div>
      <div class="chat-input"><form class="chat-box" data-ask>
        ${context.length ? `<div class="row ctx">${context.map((c) => `<span class="ctx-chip">${pfIcon(c.platform, { size: "xs" })}${esc(c.title)}<button type="button" class="icon-btn" data-drop="${esc(c.id)}" aria-label="移除《${esc(c.title)}》">${icon("x")}</button></span>`).join("")}</div>` : ""}
        <textarea id="ask" rows="2" placeholder="问 Tang-Bot，比如：这周哪些来源采集失败最多？" aria-label="问 Tang-Bot"></textarea>
        <div class="row"><a class="btn small ghost" href="#/reading">${icon("read")}附上文章</a><span class="sample">不会调用模型，也不计费</span><button class="btn primary small" type="submit" disabled>${icon("send")}发送</button></div>
      </form></div>
    </section>
    <aside class="bot-side">
      <div class="callout ai"><b>Tang-Bot 单独开发</b>Tang-Bot 是一个或一组 Agent，由智能体平台开发。这里提供入口和对话外壳：把文章交给它，看它查了哪些数据、引用了哪里。</div>
      <div><h3>它将能用的数据</h3><dl class="facts tools-list"><dt>搜索文章</dt><dd><code>search_contents</code></dd><dt>读取全文与段落</dt><dd><code>get_content</code></dd>
        <dt>生成摘要</dt><dd><code>generate_content_summary</code></dd><dt>采集任务与失败</dt><dd>待开放</dd><dt>观点池、广场</dt><dd>待社区后端</dd></dl>
        <p class="hint">全部按你的成员身份和来源授权读取，Tang-Bot 看不到你无权看的内容。</p></div>
    </aside></div>`;
  const box = view.querySelector("#ask");
  const send = view.querySelector('[type="submit"]');
  box.oninput = () => { send.disabled = !box.value.trim(); };
  view.querySelector("[data-ask]").onsubmit = (e) => {
    e.preventDefault();
    if (!box.value.trim()) return;
    thread.push({ role: "user", text: box.value.trim(), context }, { role: "bot" });
    sessionStorage.removeItem(BOT_CONTEXT);
    rerender();
  };
  box.onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) view.querySelector("[data-ask]").requestSubmit(); };
  view.querySelectorAll("[data-drop]").forEach((b) => (b.onclick = () => {
    sessionStorage.setItem(BOT_CONTEXT, JSON.stringify(context.filter((c) => c.id !== b.dataset.drop)));
    rerender();
  }));
}
