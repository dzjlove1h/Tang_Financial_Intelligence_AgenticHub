import { isDateOnly, platforms } from "./contents-api.mjs";
import { element, errorMessage, sourceMeta } from "./view.mjs";

const timeZone = "Asia/Shanghai";
const dayKey = new Intl.DateTimeFormat("sv-SE", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" });
const dateLabel = new Intl.DateTimeFormat("zh-CN", { timeZone, month: "long", day: "numeric" });
const shortDate = new Intl.DateTimeFormat("en-US", { timeZone, month: "numeric", day: "numeric" });
const weekday = new Intl.DateTimeFormat("zh-CN", { timeZone, weekday: "long" });
const clock = new Intl.DateTimeFormat("zh-CN", { timeZone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

function articleCard(item, date, openArticle) {
  const row = element("li", "story");
  const dateOnly = isDateOnly(item.displayTime);
  const label = dateOnly ? shortDate : clock;
  const time = element("time", null, date ? label.format(date) : "—");
  if (date) time.dateTime = item.displayTime;
  if (dateOnly && date) time.setAttribute("aria-label", dateLabel.format(date));
  const heading = element("h3", "story-title");
  const action = element("button", null, item.title);
  action.type = "button";
  action.addEventListener("click", () => openArticle(item, action));
  heading.append(action);
  const body = element("div", "story-body");
  body.append(heading, sourceMeta(item));
  if (item.preview) body.append(element("p", "excerpt", item.preview));
  row.append(time, body);
  return row;
}

function createDay(date, key) {
  const section = element("section", "feed-day");
  const heading = element("h2", "datebar feed-date");
  const day = element("time", null, date ? dateLabel.format(date) : "日期未知");
  if (date) day.dateTime = key;
  heading.append(day);
  if (date) heading.append(element("span", "day", weekday.format(date)));
  const list = element("ol", "timeline");
  section.append(heading, list);
  return { section, list };
}

export function createFeed(root, { openArticle }) {
  const filter = root.querySelector("#platform");
  const timeline = root.querySelector("#timeline");
  const status = root.querySelector("#feed-message");
  const pageStatus = root.querySelector("#page-message");
  const next = root.querySelector("#next-page");
  const retry = root.querySelector("#retry-feed");
  const refresh = root.querySelector("#refresh-feed");
  const clear = root.querySelector("#clear-platform");
  for (const [value, name] of platforms) filter.add(new Option(name, value));

  const rows = new Map();
  const days = new Map();
  let client = null;
  let inFlight = null;
  let cursor = null;
  let failedAction = null;

  function clearItems() {
    cursor = null;
    rows.clear();
    days.clear();
    timeline.replaceChildren();
    root.classList.remove("has-feed-items");
  }

  function append(items) {
    for (const item of items) {
      if (rows.has(item.id)) continue;
      const parsed = new Date(item.displayTime);
      const date = Number.isNaN(parsed.getTime()) ? null : parsed;
      const key = date ? dayKey.format(date) : "unknown";
      let group = days.get(key);
      if (!group) {
        group = createDay(date, key);
        days.set(key, group);
        timeline.append(group.section);
      }
      const row = articleCard(item, date, openArticle);
      group.list.append(row);
      rows.set(item.id, { row, key });
    }
    root.classList.toggle("has-feed-items", rows.size > 0);
  }

  function cancel() {
    inFlight?.controller.abort();
    inFlight = null;
  }

  function renderControls() {
    const loadingMore = inFlight?.action === "more";
    refresh.disabled = Boolean(inFlight);
    next.disabled = Boolean(inFlight);
    next.hidden = !cursor;
    next.textContent = loadingMore ? "加载中…" : failedAction === "more" ? "重试加载更多" : "加载更多";
    retry.hidden = !failedAction || failedAction === "more";
    clear.hidden = Boolean(inFlight || failedAction || rows.size || !filter.value);
    timeline.setAttribute("aria-busy", String(Boolean(inFlight)));
  }

  async function load(action) {
    if (!client || inFlight || (action === "more" && !cursor)) return;
    const request = { controller: new AbortController(), action, platform: filter.value };
    const requestedCursor = action === "more" ? cursor : null;
    inFlight = request;
    failedAction = null;
    status.textContent = action === "initial" ? "正在加载文章…" : action === "refresh" ? "正在刷新…" : "";
    pageStatus.textContent = "";
    renderControls();

    try {
      const page = await client.list({ platform: request.platform, cursor: requestedCursor,
        signal: request.controller.signal, retry: action === "initial" });
      if (inFlight !== request || filter.value !== request.platform) return;
      if (action !== "more") clearItems();
      append(page.items);
      cursor = page.nextCursor === requestedCursor ? null : page.nextCursor;
      status.textContent = rows.size ? "" : "暂无符合条件的文章。";
    } catch (error) {
      if (inFlight !== request) return;
      failedAction = action;
      (action === "more" ? pageStatus : status).textContent = errorMessage(error);
    } finally {
      if (inFlight === request) {
        inFlight = null;
        renderControls();
      }
    }
  }

  function changePlatform() {
    cancel();
    clearItems();
    void load("initial");
  }

  filter.addEventListener("change", changePlatform);
  clear.addEventListener("click", () => {
    filter.value = "";
    filter.focus();
    changePlatform();
  });
  refresh.addEventListener("click", () => void load("refresh"));
  next.addEventListener("click", () => void load("more"));
  retry.addEventListener("click", () => void load(failedAction));

  return {
    connect(session, platform = "") {
      client = session;
      filter.value = platform;
      void load("initial");
    },
    resetAccess() {
      cancel();
      clearItems();
      failedAction = "initial";
      status.textContent = "暂时无法读取信息广场，请稍后重试。";
      pageStatus.textContent = "";
      renderControls();
    },
    remove(id) {
      const entry = rows.get(id);
      if (!entry) return;
      rows.delete(id);
      entry.row.remove();
      const day = days.get(entry.key);
      if (!day.list.hasChildNodes()) {
        day.section.remove();
        days.delete(entry.key);
      }
      root.classList.toggle("has-feed-items", rows.size > 0);
      if (!rows.size && !inFlight && !failedAction) status.textContent = "暂无符合条件的文章。";
      renderControls();
    },
  };
}
