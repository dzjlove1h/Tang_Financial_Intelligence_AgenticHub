import { enabled, mountFusion } from "./fusion-panel.mjs";
import { liveEnabled, summaryRun } from "./summary-live.mjs";
import { failedView, materialLine, renderSections, waitingView } from "./summary-view.mjs";
import { button, displayTitle, el, icon, platformBadge, platforms, sheet } from "./ui.mjs";

export function createSummary(dialog, { onListenSummary, onReadOriginal }) {
  const status = el("small", "sum-status");
  const head = el("div", "sheet-head", el("h2", null, el("span", "ai-badge", icon("spark")), "AI 摘要", status));
  head.append(button("icon-btn", icon("close"), () => drawer.close(), { "aria-label": "关闭摘要" }));
  const body = el("div", "sheet-body");
  const foot = el("div", "sheet-foot");
  dialog.append(el("div", "grabber"), head, body, foot);
  let unsubscribe = null;
  let current = null;
  const drawer = sheet(dialog, { onClose: () => {
    if (dialog.open) return;
    unsubscribe?.();
    unsubscribe = null;
    body.replaceChildren();
    foot.replaceChildren();
  } });

  function reference(item) {
    return el("div", "ref", el("span", null,
      el("small", null, platformBadge(item.platform), `${item.author || platforms.get(item.platform) || ""} · 原文`),
      el("p", null, displayTitle(item))));
  }

  function paint(run) {
    const { item } = run;
    const streaming = run.status === "running";
    status.textContent = run.status === "stopped" ? "已停止" :
      run.live ? (streaming ? "生成中" : "实时") : (streaming && run.text ? "读取中" : "");
    const stopLabel = run.live ? "停止生成" : "停止读取";
    const read = button("btn ghost", [icon("doc"), "读原文"], () => { drawer.close(); onReadOriginal(item); });
    if (run.status === "consent") {
      status.textContent = "待确认";
      const { images, reuse, original } = run.consent;
      const inputs = ["帖子信息和正文"];
      if (images) inputs.push(`最多 ${images} 张原图`);
      if (reuse) inputs.push("已有视频解析结果");
      if (original) inputs.push("视频分析结果");
      const box = el("div", "gen", el("span", "ai-badge", icon("spark")),
        el("strong", null, item.platform === "x" ? "仅为这篇 X 帖子生成摘要" : "仅为当前文章生成摘要"),
        original ? el("p", null, "将向 GLM-5.3-Flash 发送一个完整原视频，包含原有音轨、字幕和文件元数据。") : null,
        el("p", null, `DeepSeek Flash 将综合${inputs.join("、")}生成摘要。${original ? "" : "不上传视频。"}`),
        el("p", null, `${original ? "两个模型各" : "模型"}最多调用一次，可能计费。摘要仅本页可见，不更改来源权限。`));
      box.setAttribute("role", "status");
      body.replaceChildren(reference(item), box);
      foot.replaceChildren(button("btn ai", "仅本次生成", () => start(item, { live: true, explicit: true, confirm: run })), read);
      return;
    }
    if (!run.text && run.status === "stopped") {
      body.replaceChildren(reference(item), el("div", "gen", el("strong", null, "已停止生成"),
        button("btn ai small", "重新生成", () => start(item, { live: true, explicit: true, renew: true }))));
      foot.replaceChildren(read);
      return;
    }
    if (!run.text && streaming) {
      body.replaceChildren(reference(item), waitingView(run.stage));
      foot.replaceChildren(button("btn ghost", stopLabel, () => run.cancel()), read);
      return;
    }
    if (run.status === "failed" && !run.text) {
      const denied = ["summary_export_denied", "retention_not_allowed", "content_unavailable", "platform_auth_required"].includes(run.errorCode);
      body.replaceChildren(reference(item), failedView(run.error, denied ? null :
        () => start(item, { live: run.live, explicit: true, renew: true }), run));
      foot.replaceChildren(read);
      return;
    }
    const follow = body.scrollHeight - body.scrollTop - body.clientHeight < 80;
    const content = el("div", "sum-stream", ...renderSections(run.text, streaming));
    content.setAttribute("aria-busy", String(streaming));
    if (!streaming) {
      const note = materialLine(run.material);
      if (note) content.append(note);
      const label = run.live ? (run.status === "stopped" ? "已停止，仅显示已返回的部分内容" :
        "DeepSeek Flash 实时生成 · 仅本页可见，请以原文为准") : "中台已发布的 AI 摘要，仅供参考，请以原文为准";
      content.append(el("p", "sum-foot", label));
      if (run.status === "failed") content.append(el("p", "sum-note", icon("alert"), el("span", null, `${run.error}，内容可能不完整`)));
      content.append(button("link-btn", run.live ? "重新生成" : "重新读取",
        () => start(item, { live: run.live, explicit: true, renew: true })));
      if (run.live && enabled()) content.append(button("link-btn", "手动分析", () => preview(item)));
    }
    body.replaceChildren(reference(item), content);
    if (follow && streaming) body.scrollTop = body.scrollHeight;
    if (streaming) foot.replaceChildren(button("btn ghost", stopLabel, () => run.cancel()), read);
    else if (run.status === "done" && (!run.live || run.meta.speech)) {
      foot.replaceChildren(button("btn ai", [icon("headphones"), "听摘要"], () => { drawer.close(); onListenSummary(item, run); }), read);
    }
    else foot.replaceChildren(read);
  }

  function start(item, options = {}) {
    unsubscribe?.();
    current = item;
    body.scrollTop = 0;
    unsubscribe = summaryRun(item, options).subscribe(paint);
  }

  function preview(item) {
    unsubscribe?.();
    current=item;
    status.textContent="";
    const root=el("div");
    body.replaceChildren(reference(item),root);
    body.scrollTop=0;
    foot.replaceChildren(button("btn ghost","读原文",()=>{drawer.close();onReadOriginal(item)}));
    unsubscribe=mountFusion(root,item,{legacy:()=>start(item,{live:false}),article:document.querySelector("#page-article")});
  }

  return {
    open(item) {
      drawer.open();
      if (liveEnabled() && item.version) start(item, { explicit: true });
      else if (enabled() && item.version) preview(item);
      else start(item);
    },
    // 从播放器返回时重新打开同一份摘要（不重新生成）。
    reopen(item, previous) {
      if (!liveEnabled()) return this.open(item);
      drawer.open();
      start(item, { live: previous?.live ?? true, previous });
    },
    current: () => current,
  };
}
