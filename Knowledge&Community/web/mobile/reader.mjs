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
  const body = element("div", "sheet-body");
  const actions = element("div", "article-actions");
  header.append(title, closeButton);
  dialog.append(header, body, actions);
  let current = null;

  function clear(restoreFocus) {
    if (!current) return;
    const { trigger, onClose } = current;
    current = null;
    onClose?.();
    body.removeAttribute("aria-busy");
    body.replaceChildren();
    actions.replaceChildren();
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
      body.scrollTop = 0;
      title.focus({ preventScroll: true });
      return { body, actions, title };
    },
    close,
  };
}

function articleBody(article, displayTime) {
  const detail = element("div", "detail");
  detail.append(sourceMeta(article));
  const date = new Date(displayTime);
  if (!Number.isNaN(date.getTime())) {
    const time = element("time", "meta", dateTime.format(date));
    time.dateTime = displayTime;
    detail.append(time);
  }
  for (const paragraph of article.paragraphs) detail.append(element("p", null, paragraph));
  if (!article.paragraphs.length) detail.append(element("p", "empty-body", "暂无可读正文。"));
  if (article.images.length || article.hasUnavailableImages) {
    const gallery = element("section", "article-gallery");
    gallery.append(element("h3", null, "原文配图"));
    article.images.forEach((url, index) => {
      const figure = element("figure");
      const image = element("img");
      image.alt = `原文配图 ${index + 1}`;
      image.loading = "lazy";
      image.decoding = "async";
      image.addEventListener("error", () => {
        figure.replaceChildren(element("p", "hint", "这张配图暂不可用。"));
      }, { once: true });
      image.src = url;
      figure.append(image);
      gallery.append(figure);
    });
    if (article.hasUnavailableImages) gallery.append(element("p", "hint", "部分配图尚未归档。"));
    detail.append(gallery);
  }
  return detail;
}

function unavailableAction(label, description) {
  const button = element("button", "article-action", label);
  button.type = "button";
  button.disabled = true;
  button.title = description;
  return button;
}

function originalAction(url) {
  if (!url) return unavailableAction("原文", "暂无原文链接");
  const link = element("a", "article-action", "原文");
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

export function createReader(sheet, { onUnavailable, onListen }) {
  return function openArticle(client, item, trigger) {
    let request;
    const { body, actions, title } = sheet.open({ label: item.title, trigger, onClose: () => request?.abort() });
    const listen = unavailableAction("听", "听模式暂未开放");
    const publish = unavailableAction("发表", "企业广场发表暂未开放");
    actions.replaceChildren(listen, originalAction(), publish);

    async function load() {
      request = new AbortController();
      const { signal } = request;
      body.replaceChildren(element("p", "empty", "正在加载正文…"));
      body.setAttribute("aria-busy", "true");
      try {
        const article = await client.article(item.id, { signal });
        if (!signal.aborted) {
          title.textContent = article.title;
          body.replaceChildren(articleBody(article, article.displayTime || item.displayTime));
          const current = { ...item, ...article };
          if (onListen && current.version) {
            listen.disabled = false;
            listen.removeAttribute("title");
            listen.setAttribute("aria-label", "听原文章");
            listen.addEventListener("click", () => onListen(current), { once: true });
          }
          actions.replaceChildren(listen, originalAction(article.sourceUrl), publish);
        }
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
