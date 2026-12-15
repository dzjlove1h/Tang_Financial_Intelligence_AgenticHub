// 财经电报的数据层：频道与分类筛选、五字段清洗、可信原文链接，以及按筛选合并快讯的本地仓库。
// 同步字段（id、version、status、事件号、分类）只在这里使用，阅读层只拿到五个业务字段。
// 不依赖 DOM，便于在 Node 中单测。

export const FLASH_PLATFORMS = new Map([["cls", "财联社"], ["jin10", "金十数据"]]);

// 四个一级频道与首屏、补发、订阅共用的筛选参数。
export const FLASH_CHANNELS = [
  { key: "all", label: "全部", query: {} },
  { key: "cls", label: "财联社", query: { platform: "cls" } },
  { key: "jin10", label: "金十数据", query: { platform: "jin10" } },
  { key: "important", label: "重点", query: { important_only: "true" } },
];
export const channelOf = (key) => FLASH_CHANNELS.find((channel) => channel.key === key) || FLASH_CHANNELS[0];

// 中台统一分类（015.11），名称与顺序以中台为准，原样作为 category 参数。
// 客户端不做关键词、正则或模型归类，也不维护来源标签映射；「不限分类」不传 category。
export const FLASH_CATEGORIES = ["A股", "港股", "美股", "商品期货", "宏观金融", "行业公司"];
const categoryOf = (value) => (FLASH_CATEGORIES.includes(value) ? value : null);

/**
 * 一级频道 × 分类的筛选。key 用于区分仓库与事件游标：「全部」「cls」或「jin10/美股」。
 * 未知频道回落到全部，未知分类回落到不限分类。
 */
export function filterOf(key) {
  const [name, category = null] = String(key ?? "").split("/");
  const channel = channelOf(name);
  const cat = categoryOf(category);
  return {
    key: cat ? `${channel.key}/${cat}` : channel.key,
    channel: channel.key,
    category: cat,
    query: cat ? { ...channel.query, category: cat } : channel.query,
  };
}
export const filterKey = (channel, category = null) => filterOf(categoryOf(category) ? `${channel}/${category}` : channel).key;
export const FLASH_FILTERS = FLASH_CHANNELS.flatMap(({ key }) => [null, ...FLASH_CATEGORIES].map((category) => filterKey(key, category)));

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

// 该版本实际归属的统一分类，只用于同步层判断是否留在分类频道里。
// 以 categories 数组为准；旧版只有单个 category 时按单元素数组兼容；两者都没有返回 null，表示未知，交给服务端筛选。
function categoriesOf(raw) {
  if (Array.isArray(raw.categories)) return raw.categories.filter((name) => typeof name === "string");
  if (typeof raw.category === "string" && raw.category) return [raw.category];
  return raw.category === null ? [] : null;
}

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
    categories: categoriesOf(raw),
  };
}

// 发布时间、内部 ID 双降序，与中台列表一致；同秒多条都保留。
export const newerFirst = (a, b) => (b.time - a.time) || (a.id < b.id ? 1 : a.id > b.id ? -1 : 0);

// 本地复核某个版本是否属于筛选。来源、重点、分类须在同一版本同时满足；未分类的快讯只出现在不限分类里。
export function matches(key, news) {
  const query = filterOf(key).query;
  if (query.platform && news.platform !== query.platform) return false;
  if (query.important_only && !news.important) return false;
  if (query.category && news.categories && !news.categories.includes(query.category)) return false;
  return true;
}

// 首屏、历史页、补发和订阅共用；URLSearchParams 负责中文分类的编码。
export function flashQuery(key, extra = {}) {
  const params = new URLSearchParams(filterOf(key).query);
  for (const [key, value] of Object.entries(extra)) if (value != null && value !== "") params.set(key, String(value));
  return params.toString();
}

/**
 * 单个筛选（一级频道 × 分类）的本地仓库。
 * - visible：当前可见的快讯，按 id 合并。
 * - known：每个 id 已处理的最高版本与是否撤回，防止晚到的历史页或旧事件恢复旧内容。
 * - shown：在本列表出现过的 id。分类补充、移出后再归入都不算新快讯，不重复提醒。
 * - cursor：最后成功处理的事件号，只由首屏、补发和订阅推进；历史翻页不改它。
 */
export function createFlashStore(key) {
  const channel = filterOf(key).key;
  const visible = new Map();
  const known = new Map();
  const shown = new Set();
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
    shown.add(news.id);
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
  // 分类频道里，金十补充分类会以 updated 首次到达：按 id 新增。fresh 只在本列表从未出现过该 id 时为 true。
  // removed（移出分类或重点降级）只影响本筛选的仓库，其他频道各自保留。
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
      // 重点降级或移出分类：只从当前筛选移出。版本照常记录，晚到的旧版本不会回来。
      remember(id, version, false);
      return { kind: visible.delete(id) ? "removed" : "none", id };
    }
    if (change.type !== "created" && change.type !== "updated") return { kind: "none" };
    const news = readNews(change.item);
    if (!news || news.id !== id) return { kind: "none" };
    const before = shown.has(id);
    const kind = upsert(news);
    return { kind, id, fresh: kind === "added" && !before };
  }

  function list() {
    const all = [...visible.values()].sort(newerFirst);
    if (exhausted || !floor) return all;
    return all.filter((news) => newerFirst(news, floor) <= 0);
  }

  return {
    channel,
    key: channel,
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
