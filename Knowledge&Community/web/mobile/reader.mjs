import { element, errorMessage, sourceMeta } from "./view.mjs";

const dateTime = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit",
});

export function createSheet(dialog, fallbackFocus) {
  const header = element("div", "sheet-head");
  const title = element("h2");
  title.id = "sheet-title";
  title.tabIndex = -1;
  const closeButton = element("button", "icon-btn", "×");
  closeButton.type = "button";
  closeButton.setAttribute("aria-label", "关闭");
  const body = element("div");
  header.append(title, closeButton);
  dialog.append(header, body);
  let current = null;

  function clear(restoreFocus) {
    if (!current) return;
    const { trigger, onClose } = current;
    current = null;
    onClose?.();
    body.removeAttribute("aria-busy");
    body.replaceChildren();
    if (restoreFocus) {
      const target = trigger?.isConnected ? trigger : fallbackFocus();
      target?.focus({ preventScroll: true });
    }
  }

  function close(restoreFocus = true) {
    if (dialog.open) dialog.close();
    clear(restoreFocus);
  }

  dialog.addEventListener("close", () => { if (!dialog.open) clear(true); });
  closeButton.addEventListener("click", () => close());

  return {
    open({ label, trigger, onClose }) {
      clear(false);
      current = { trigger, onClose };
      title.textContent = label;
      if (!dialog.open) dialog.showModal();
      dialog.scrollTop = 0;
      title.focus({ preventScroll: true });
      return body;
    },
    close,
  };
}

function articleBody(article, displayTime) {
  const detail = element("div", "detail");
  detail.append(element("h3", null, article.title), sourceMeta(article));
  const date = new Date(displayTime);
  if (!Number.isNaN(date.getTime())) {
    const time = element("time", "meta", dateTime.format(date));
    time.dateTime = displayTime;
    detail.append(time);
  }
  for (const paragraph of article.paragraphs) detail.append(element("p", null, paragraph));
  if (!article.paragraphs.length) detail.append(element("p", "empty-body", "暂无可读正文。"));
  if (article.sourceUrl) {
    const link = element("a", "primary original-link", "查看原文");
    link.href = article.sourceUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    detail.append(link);
  }
  return detail;
}

export function createReader(sheet, { onUnavailable }) {
  return function openArticle(client, item, trigger) {
    let request;
    const body = sheet.open({ label: "原文章", trigger, onClose: () => request?.abort() });

    async function load() {
      request = new AbortController();
      const { signal } = request;
      body.replaceChildren(element("p", "empty", "正在加载正文…"));
      body.setAttribute("aria-busy", "true");
      try {
        const article = await client.article(item.id, { signal });
        if (!signal.aborted) body.replaceChildren(articleBody(article, article.displayTime || item.displayTime));
      } catch (error) {
        if (signal.aborted) return;
        if (error.status === 403 || error.status === 404) {
          onUnavailable(item.id);
          body.replaceChildren(element("p", "empty", "这篇文章暂不可访问。"));
        } else {
          const retry = element("button", "primary", "重试读取正文");
          retry.type = "button";
          retry.addEventListener("click", () => void load(), { once: true });
          body.replaceChildren(element("p", "empty", errorMessage(error)), retry);
        }
      } finally {
        if (!signal.aborted) body.removeAttribute("aria-busy");
      }
    }

    void load();
  };
}
