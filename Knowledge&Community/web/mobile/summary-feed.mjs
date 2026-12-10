import { element, errorMessage, sourceMeta } from "./view.mjs";

export function createSummaryFeed(root, { api, sheet, onListen }) {
  const list = root.querySelector("#summary-list");
  const status = root.querySelector("#summary-status");
  const more = root.querySelector("#summary-more");
  const seen = new Set();
  let pending;
  let platform;
  let loaded = false;
  let cursor;

  function open(item, trigger) {
    const request = new AbortController();
    const { body, actions } = sheet.open({ label: "AI 摘要", trigger, onClose: () => request.abort() });
    body.append(element("p", "empty", "正在读取摘要…"));
    void api.summary(item, request.signal).then((result) => {
      request.signal.throwIfAborted();
      const detail = element("div", "detail");
      detail.append(element("h3", null, item.title), sourceMeta(item),
        element("p", null, result.processing_status === "succeeded" && result.summary
          ? result.summary : "暂无可用摘要。"));
      body.replaceChildren(detail);
      if (result.processing_status === "succeeded" && result.summary) {
        const listen = element("button", "article-action", "听");
        listen.type = "button";
        listen.setAttribute("aria-label", "听 AI 摘要");
        listen.addEventListener("click", () => onListen({ ...item, summaryStatus: "succeeded" }));
        actions.append(listen);
      }
    }).catch((error) => {
      if (!request.signal.aborted) {
        body.replaceChildren(element("p", "empty",
          error.status === 404 ? "暂无可用摘要。" : errorMessage(error)));
      }
    });
  }

  function card(item) {
    const row = element("li", "summary-story");
    const heading = element("h3", "story-title");
    const button = element("button", null, item.title);
    button.type = "button";
    button.addEventListener("click", () => open(item, button));
    heading.append(button);
    row.append(heading, sourceMeta(item), element("p", "excerpt", item.summaryPreview || "暂无可用摘要。"));
    return row;
  }

  async function load() {
    if (pending) return;
    const request = new AbortController();
    pending = request;
    more.disabled = true;
    status.textContent = "正在读取 AI 摘要…";
    try {
      const result = await api.list({ platform, cursor, signal: request.signal });
      request.signal.throwIfAborted();
      for (const item of result.items) {
        if (!item.version || seen.has(item.id)) continue;
        seen.add(item.id);
        list.append(card(item));
      }
      cursor = result.nextCursor === cursor ? null : result.nextCursor;
      loaded = true;
      status.textContent = seen.size ? "" : "暂无文章摘要。";
      more.textContent = "加载更多";
      more.hidden = !cursor;
    } catch (error) {
      if (request.signal.aborted) return;
      status.textContent = errorMessage(error);
      more.textContent = "重试";
      more.hidden = false;
    } finally {
      if (pending === request) {
        pending = null;
        more.disabled = false;
      }
    }
  }

  function hide() {
    pending?.abort();
    pending = null;
    more.disabled = false;
  }

  function clear() {
    hide();
    loaded = false;
    cursor = null;
    seen.clear();
    list.replaceChildren();
    more.hidden = true;
  }

  more.addEventListener("click", () => void load());
  return {
    show(filter) {
      if (platform !== filter) { clear(); platform = filter; }
      if (!loaded) void load();
    },
    hide,
    clear,
  };
}
