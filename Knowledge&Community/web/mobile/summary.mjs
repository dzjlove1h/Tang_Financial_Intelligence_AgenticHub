import { enabled, mountFusion } from "./fusion-panel.mjs";
import { summaryRun } from "./summary-live.mjs";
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
  const drawer = sheet(dialog, { onClose: () => { unsubscribe?.(); unsubscribe = null; } });

  function reference(item) {
    return el("div", "ref", el("span", null,
      el("small", null, platformBadge(item.platform), `${item.author || platforms.get(item.platform) || ""} · 原文`),
      el("p", null, displayTitle(item))));
  }

  function paint(run) {
    const { item } = run;
    const streaming = run.status === "running";
    status.textContent = streaming ? (run.text ? "读取中" : "") : run.status === "stopped" ? "已停止" : "";
    const read = button("btn ghost", [icon("doc"), "读原文"], () => { drawer.close(); onReadOriginal(item); });
    if (!run.text && streaming) {
      body.replaceChildren(reference(item), waitingView(run.stage));
      foot.replaceChildren(button("btn ghost", "停止读取", () => run.cancel()), read);
      return;
    }
    if (run.status === "failed" && !run.text) {
      body.replaceChildren(reference(item), failedView(run.error, () => start(item)));
      foot.replaceChildren(read);
      return;
    }
    const follow = body.scrollHeight - body.scrollTop - body.clientHeight < 80;
    const content = el("div", "sum-stream", ...renderSections(run.text, streaming));
    content.setAttribute("aria-busy", String(streaming));
    if (!streaming) {
      const note = materialLine(run.material);
      if (note) content.append(note);
      content.append(el("p", "sum-foot", "中台已发布的 AI 摘要，仅供参考，请以原文为准"));
      if (run.status === "failed") content.append(el("p", "sum-note", icon("alert"), el("span", null, `${run.error}，内容可能不完整`)));
      content.append(button("link-btn", "重新读取", () => start(item)));
    }
    body.replaceChildren(reference(item), content);
    if (follow && streaming) body.scrollTop = body.scrollHeight;
    if (streaming) foot.replaceChildren(button("btn ghost", "停止读取", () => run.cancel()), read);
    else if (run.status === "done") foot.replaceChildren(button("btn ai", [icon("headphones"), "听摘要"], () => { drawer.close(); onListenSummary(item); }), read);
    else foot.replaceChildren(read);
  }

  function start(item) {
    unsubscribe?.();
    current = item;
    unsubscribe = summaryRun(item).subscribe(paint);
  }

  function preview(item) {
    unsubscribe?.();
    current=item;
    status.textContent="";
    const root=el("div");
    body.replaceChildren(reference(item),root);
    body.scrollTop=0;
    foot.replaceChildren(button("btn ghost","读原文",()=>{drawer.close();onReadOriginal(item)}));
    unsubscribe=mountFusion(root,item,{legacy:()=>start(item),article:document.querySelector("#page-article")});
  }

  return {
    open(item) {
      drawer.open();
      if (enabled() && item.version) preview(item);
      else start(item);
    },
    // 从播放器返回时重新打开同一份摘要（不重新生成）。
    reopen(item) { this.open(item); },
    current: () => current,
  };
}
