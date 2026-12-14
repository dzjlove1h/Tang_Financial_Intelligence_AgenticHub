// 财经电报的数据层：频道定义、五字段清洗、可信原文链接，以及按频道合并快讯的本地仓库。
// 同步字段（id、version、status、事件号）只在这里使用，阅读层只拿到五个业务字段。
// 不依赖 DOM，便于在 Node 中单测。

export const FLASH_PLATFORMS = new Map([["cls", "财联社"], ["jin10", "金十数据"]]);

// 四个频道与首屏、补发、订阅共用的筛选参数。
export const FLASH_CHANNELS = [
  { key: "all", label: "全部", query: {} },
  { key: "cls", label: "财联社", query: { platform: "cls" } },
  { key: "jin10", label: "金十数据", query: { platform: "jin10" } },
  { key: "important", label: "重点", query: { important_only: "true" } },
];
export const channelOf = (key) => FLASH_CHANNELS.find((channel) => channel.key === key) || FLASH_CHANNELS[0];

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const LINK_RULES = { cls: { host: "www.cls.cn", path: /^\/detail\/[A-Za-z0-9_-]{1,64}$/ },
  jin10: { host: "flash.jin10.com", path: /^\/detail\/[A-Za-z0-9_-]{1,64}$/ } };

// 只接受来源自己的 HTTPS 详情页。含账号信息、端口、查询或片段之外的路径一律隐藏原文入口，不猜地址。
export function trustedLink(platform, link) {
  const rule = LINK_RULES[platform];
  if (!rule || typeof link !== "string" || link.length > 300) return null;
  try {
    const url = new URL(link);
    if (url.protocol !== "https:" || url.username || url.password || url.port) return null;
    if (url.hostname !== rule.host || !rule.path.test(url.pathname)) return null;
    return url.href;
  } catch { return null; }
}

const positive = (value) => Number.isSafeInteger(value) && value > 0;
const eventNumber = (value) => (Number.isSafeInteger(value) && value >= 0 ? value : null);

// 把中台 News 收窄为阅读所需字段。不合格的条目返回 null，整条忽略。
export function readNews(raw) {
  if (!raw || typeof raw !== "object" || typeof raw.id !== "string" || !UUID.test(raw.id)) return null;
  if (!FLASH_PLATFORMS.has(raw.platform) || !positive(raw.version)) return null;
  const time = Date.parse(raw.published_at);
  if (typeof raw.body !== "string" || !raw.body.trim() || !Number.isFinite(time)) return null;
  return {
    id: raw.id.toLowerCase(),
    version: raw.version,
    withdrawn: raw.status === "withdrawn",
    publishedAt: raw.published_at,
    time,
    body: raw.body,
    link: trustedLink(raw.platform, raw.link),
    important: raw.important === true,
    platform: raw.platform,
  };
}

// 发布时间、内部 ID 双降序，与中台列表一致；同秒多条都保留。
export const newerFirst = (a, b) => (b.time - a.time) || (a.id < b.id ? 1 : a.id > b.id ? -1 : 0);

export function matches(channel, news) {
  const query = channelOf(channel).query;
  if (query.platform && news.platform !== query.platform) return false;
  if (query.important_only && !news.important) return false;
  return true;
}

export function flashQuery(channel, extra = {}) {
  const params = new URLSearchParams(channelOf(channel).query);
  for (const [key, value] of Object.entries(extra)) if (value != null && value !== "") params.set(key, String(value));
  return params.toString();
}

/**
 * 单个频道的本地仓库。
 * - visible：当前可见的快讯，按 id 合并。
 * - known：每个 id 已处理的最高版本与是否撤回，防止晚到的历史页或旧事件恢复旧内容。
 * - cursor：最后成功处理的事件号，只由首屏、补发和订阅推进；历史翻页不改它。
 */
export function createFlashStore(channel) {
  const visible = new Map();
  const known = new Map();
  let cursor = null;
  let nextCursor = null;
  let exhausted = false;
  // 只渲染不早于已翻页范围的快讯；更早的晚到条目等用户翻到那里再显示。
  let floor = null;

  function remember(id, version, withdrawn) {
    const seen = known.get(id);
    if (seen && seen.version > version) return false;
    if (seen && seen.version === version && seen.withdrawn && !withdrawn) return false;
    known.set(id, { version, withdrawn: withdrawn || (seen?.version === version && seen.withdrawn) });
    return true;
  }

  // 返回变化：added（新出现）、updated（修订）、removed（移出）、none。
  function upsert(news) {
    const seen = known.get(news.id);
    if (seen && (seen.version > news.version || (seen.version === news.version && (seen.withdrawn || visible.has(news.id))))) {
      return "none";
    }
    remember(news.id, news.version, news.withdrawn);
    if (news.withdrawn || !matches(channel, news)) return visible.delete(news.id) ? "removed" : "none";
    const had = visible.has(news.id);
    visible.set(news.id, news);
    return had ? "updated" : "added";
  }

  function acceptPage(page, { first = false } = {}) {
    const items = Array.isArray(page?.items) ? page.items.map(readNews).filter(Boolean) : [];
    if (first) {
      const ev = eventNumber(page?.event_cursor);
      if (ev == null) throw Object.assign(new Error("快讯首屏缺少事件位置"), { kind: "invalid_response" });
      cursor = ev;
    }
    const result = items.map(upsert);
    nextCursor = typeof page?.next_cursor === "string" && UUID.test(page.next_cursor) ? page.next_cursor : null;
    exhausted = !nextCursor;
    const oldest = items.reduce((low, news) => (low == null || newerFirst(low, news) < 0 ? news : low), null);
    if (oldest && (floor == null || newerFirst(floor, oldest) < 0)) floor = oldest;
    return { items: items.length, added: result.filter((kind) => kind === "added").length };
  }

  // 应用一条 Change。先按事件号排重，再按类型处理；返回 { kind, id, fresh }。
  function applyChange(change) {
    const eventId = eventNumber(change?.event_id);
    if (eventId == null) return { kind: "none" };
    if (cursor != null && eventId <= cursor) return { kind: "duplicate" };
    cursor = eventId;
    const id = typeof change.id === "string" ? change.id.toLowerCase() : null;
    const version = positive(change.version) ? change.version : null;
    if (!id || !version) return { kind: "none" };
    if (change.type === "withdrawn") {
      remember(id, version, true);
      return { kind: visible.delete(id) ? "removed" : "none", id };
    }
    if (change.type === "removed") {
      // 重点降级：只从重点频道移出。版本照常记录，晚到的旧重点版本不会回来。
      remember(id, version, false);
      return { kind: visible.delete(id) ? "removed" : "none", id };
    }
    if (change.type !== "created" && change.type !== "updated") return { kind: "none" };
    const news = readNews(change.item);
    if (!news || news.id !== id) return { kind: "none" };
    const fresh = !known.has(id);
    return { kind: upsert(news), id, fresh };
  }

  function list() {
    const all = [...visible.values()].sort(newerFirst);
    if (exhausted || !floor) return all;
    return all.filter((news) => newerFirst(news, floor) <= 0);
  }

  return {
    channel,
    acceptPage,
    applyChange,
    list,
    has: (id) => visible.has(id),
    get: (id) => visible.get(id),
    get cursor() { return cursor; },
    set cursor(value) { const ev = eventNumber(value); if (ev != null && (cursor == null || ev >= cursor)) cursor = ev; },
    get nextCursor() { return nextCursor; },
    get exhausted() { return exhausted; },
    get size() { return visible.size; },
  };
}

// 阅读层只取五个字段。
export const readingFields = ({ publishedAt, body, link, important, platform }) => ({ publishedAt, body, link, important, platform });
