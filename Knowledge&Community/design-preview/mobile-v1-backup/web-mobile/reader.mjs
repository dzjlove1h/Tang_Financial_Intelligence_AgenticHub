import { isDateOnly } from "./contents-api.mjs";
import { element, errorMessage, sourceMeta } from "./view.mjs";

const dateOptions = { timeZone: "Asia/Shanghai", year: "numeric", month: "long", day: "numeric" };
const dateOnly = new Intl.DateTimeFormat("zh-CN", dateOptions);
const dateTime = new Intl.DateTimeFormat("zh-CN", { ...dateOptions, hour: "2-digit", minute: "2-digit" });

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
  actions.setAttribute("role", "group");
  actions.setAttribute("aria-label", "文章操作");
  header.append(title, closeButton);
  dialog.append(header, body, actions);
  let current = null;

  function clear(restoreFocus) {
    if (!current) return;
    const { trigger, onClose } = current;
    current = null;
    onClose?.();
    delete dialog.dataset.contentId;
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
    open({ label, trigger, onClose, contentId }) {
      clear(false);
      current = { trigger, onClose };
      if (contentId) dialog.dataset.contentId = contentId;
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
    const label = isDateOnly(displayTime) ? dateOnly : dateTime;
    const time = element("time", "meta", label.format(date));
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

function unavailableAction(label, description, accessibleName = label) {
  const button = element("button", "article-action", label);
  button.type = "button";
  button.disabled = true;
  button.title = description;
  if (accessibleName !== label) button.setAttribute("aria-label", accessibleName);
  return button;
}

function originalAction(url) {
  if (!url) return unavailableAction("原", "暂无原文链接", "原文");
  const link = element("a", "article-action", "原");
  link.setAttribute("aria-label", "原文");
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function publishAction() {
  const button = unavailableAction("", "企业广场发表暂未开放", "发表");
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  icon.setAttribute("class", "icon");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("aria-hidden", "true");
  icon.setAttribute("fill", "none");
  icon.setAttribute("stroke", "currentColor");
  icon.setAttribute("stroke-width", "1.7");
  icon.setAttribute("stroke-linecap", "round");
  icon.setAttribute("stroke-linejoin", "round");
  const path = document.createElementNS(namespace, "path");
  path.setAttribute("d", "M20.5 11.5c0 4-3.8 7-8.5 7-1.1 0-2.1-.1-3-.5L4.5 20l1.1-4c-1.3-1.2-2.1-2.7-2.1-4.5 0-4 3.8-7 8.5-7s8.5 3 8.5 7Z M7.5 11.5h1m3 0h1m3 0h1");
  icon.append(path);
  button.append(icon);
  return button;
}

export function createReader(sheet, { onUnavailable, onListen }) {
  return function openArticle(client, item, trigger, scrollTop = 0) {
    let request;
    const { body, actions, title } = sheet.open({ label: item.title || "文章详情", trigger,
      contentId: item.id, onClose: () => request?.abort() });
    const listen = unavailableAction("听", "听模式暂未开放");
    const publish = publishAction();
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
          body.scrollTop = scrollTop;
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
