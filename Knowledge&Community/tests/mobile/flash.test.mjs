// 财经电报同步逻辑单测：不依赖浏览器与网络。
// 这里的快讯对象只用于覆盖线上无法安全制造的边界（撤回、降级、410、reset、晚到响应），
// 页面与真实中台的联调见 flash-browser.test.mjs。
import assert from "node:assert/strict";
import test from "node:test";
import { FLASH_CATEGORIES, FLASH_CHANNELS, FLASH_FILTERS, createFlashStore, filterKey, filterOf, flashQuery, matches, readNews, readingFields, trustedLink } from "../../web/mobile/flash-model.mjs";
import { createFlashSync } from "../../web/mobile/flash-sync.mjs";

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
function news(n, fields = {}) {
  return { id: uuid(n), platform: "cls", version: 1, status: "active", published_at: "2026-12-14T03:17:27Z",
    body: `快讯 ${n}`, link: `https://www.cls.cn/detail/${2560000 + n}`, important: false, title: null, ...fields };
}
const change = (eventId, type, item, extra = {}) => ({ event_id: eventId, type, id: item?.id ?? extra.id, version: item?.version ?? extra.version,
  platform: item?.platform ?? "cls", occurred_at: "2026-12-14T03:17:45Z", item, ...extra });

test("01 原文链接只接受来源自己的 HTTPS 详情页", () => {
  assert.equal(trustedLink("cls", "https://www.cls.cn/detail/2561369"), "https://www.cls.cn/detail/2561369");
  assert.equal(trustedLink("jin10", "https://flash.jin10.com/detail/20261214153658123800"), "https://flash.jin10.com/detail/20261214153658123800");
  for (const [platform, link] of [
    ["cls", "http://www.cls.cn/detail/1"], ["cls", "https://user:pw@www.cls.cn/detail/1"], ["cls", "https://www.cls.cn:8443/detail/1"],
    ["cls", "https://cls.cn/detail/1"], ["cls", "https://www.cls.cn.evil.com/detail/1"], ["cls", "https://www.cls.cn/telegraph"],
    ["cls", "https://flash.jin10.com/detail/1"], ["jin10", "https://www.cls.cn/detail/1"], ["jin10", null], ["jin10", ""],
    ["cls", "javascript:alert(1)"], ["x", "https://www.cls.cn/detail/1"],
  ]) assert.equal(trustedLink(platform, link), null, `${platform} ${link}`);
});

test("02 阅读层只拿到五个字段，重点严格为 true", () => {
  const raw = news(1, { important: "true", message_key: "id:1", content_hash: "abc", category: "A股", title: "标题" });
  const item = readNews(raw);
  assert.equal(item.important, false);
  assert.deepEqual(Object.keys(readingFields(item)).sort(), ["body", "important", "link", "platform", "publishedAt"]);
  assert.equal(readNews(news(2, { link: null })).link, null);
  assert.equal(readNews(news(3, { platform: "wechat" })), null);
  assert.equal(readNews(news(4, { body: "  " })), null);
  assert.equal(readNews(news(5, { published_at: "not a time" })), null);
  // 正文原样保留，由页面按纯文本渲染。
  assert.equal(readNews(news(6, { body: "<img src=x onerror=alert(1)>" })).body, "<img src=x onerror=alert(1)>");
});

test("03 频道参数与中台契约一致", () => {
  assert.deepEqual(FLASH_CHANNELS.map((c) => c.label), ["全部", "财联社", "金十数据", "重点"]);
  assert.equal(flashQuery("all", { limit: 30 }), "limit=30");
  assert.equal(flashQuery("cls", { limit: 30 }), "platform=cls&limit=30");
  assert.equal(flashQuery("jin10", { limit: 30 }), "platform=jin10&limit=30");
  assert.equal(flashQuery("important", { limit: 30 }), "important_only=true&limit=30");
  assert.equal(flashQuery("important", { after: 0 }), "important_only=true&after=0");
});

test("04 同秒多条全部保留，按发布时间与 ID 双降序", () => {
  const store = createFlashStore("all");
  store.acceptPage({ items: [news(2), news(3), news(1, { published_at: "2026-12-14T03:17:26Z" })], next_cursor: null, event_cursor: 10 }, { first: true });
  assert.deepEqual(store.list().map((n) => n.body), ["快讯 3", "快讯 2", "快讯 1"]);
  assert.equal(store.cursor, 10);
});

test("05 事件按 event_id 排重，修订按 id 与更高版本合并且不重复提醒", () => {
  const store = createFlashStore("all");
  store.acceptPage({ items: [news(1)], next_cursor: null, event_cursor: 10 }, { first: true });
  assert.equal(store.applyChange(change(9, "created", news(2))).kind, "duplicate");
  assert.equal(store.applyChange(change(11, "created", news(2))).kind, "added");
  assert.equal(store.applyChange(change(11, "created", news(2))).kind, "duplicate");
  assert.equal(store.applyChange(change(12, "updated", news(2, { version: 2, body: "补链修订", link: null }))).kind, "updated");
  assert.equal(store.get(uuid(2)).body, "补链修订");
  // 旧版本晚到（编号跳号也允许）不覆盖新版本。
  assert.equal(store.applyChange(change(15, "updated", news(2, { version: 1 }))).kind, "none");
  assert.equal(store.get(uuid(2)).version, 2);
  assert.equal(store.cursor, 15);
  // 历史页带回的旧版本同样不覆盖。
  store.acceptPage({ items: [news(2, { version: 1, body: "旧" })], next_cursor: null });
  assert.equal(store.get(uuid(2)).body, "补链修订");
});

test("06 撤回删除原条，晚到的旧页不能恢复", () => {
  const store = createFlashStore("all");
  store.acceptPage({ items: [news(1), news(2)], next_cursor: null, event_cursor: 5 }, { first: true });
  assert.equal(store.applyChange(change(6, "withdrawn", null, { id: uuid(1), version: 2 })).kind, "removed");
  assert.equal(store.has(uuid(1)), false);
  store.acceptPage({ items: [news(1)], next_cursor: null });
  assert.equal(store.has(uuid(1)), false);
  // 携带 withdrawn 状态的 item 也按撤回处理。
  assert.equal(store.applyChange(change(7, "updated", news(2, { version: 2, status: "withdrawn" }))).kind, "removed");
});

test("07 重点频道：升级首次进入，降级 removed 只移出且不回流", () => {
  const store = createFlashStore("important");
  store.acceptPage({ items: [news(1, { important: true })], next_cursor: null, event_cursor: 20 }, { first: true });
  assert.equal(store.applyChange(change(21, "updated", news(2, { version: 2, important: true }))).kind, "added");
  assert.equal(store.applyChange(change(22, "removed", null, { id: uuid(1), version: 2 })).kind, "removed");
  assert.equal(store.has(uuid(1)), false);
  store.acceptPage({ items: [news(1, { important: true })], next_cursor: null });
  assert.equal(store.has(uuid(1)), false, "旧的重点版本不能回来");
  // 平台频道只收本平台；非重点的 item 不进重点频道。
  const cls = createFlashStore("cls");
  cls.acceptPage({ items: [], next_cursor: null, event_cursor: 0 }, { first: true });
  assert.equal(cls.applyChange(change(1, "created", news(3, { platform: "jin10", link: null }))).kind, "none");
  assert.equal(store.applyChange(change(23, "created", news(4))).kind, "none");
});

test("08 历史翻页不改实时游标；更早的晚到条目等翻到再显示", () => {
  const store = createFlashStore("all");
  store.acceptPage({ items: [news(3, { published_at: "2026-12-14T03:00:03Z" })], next_cursor: uuid(99), event_cursor: 30 }, { first: true });
  store.applyChange(change(31, "created", news(1, { published_at: "2026-12-14T03:00:01Z" })));
  assert.deepEqual(store.list().map((n) => n.body), ["快讯 3"], "早于已加载范围的条目暂不渲染");
  store.acceptPage({ items: [news(2, { published_at: "2026-12-14T03:00:02Z" })], next_cursor: null, event_cursor: 1 });
  assert.equal(store.cursor, 31);
  assert.deepEqual(store.list().map((n) => n.body), ["快讯 3", "快讯 2", "快讯 1"]);
  assert.equal(store.exhausted, true);
});

// ── 同步控制器 ──
class FakeStream {
  static all = [];
  constructor(url) { this.url = url; this.readyState = 0; this.listeners = new Map(); FakeStream.all.push(this); }
  addEventListener(type, fn) { this.listeners.set(type, [...(this.listeners.get(type) || []), fn]); }
  open() { this.readyState = 1; this.onopen?.(); }
  emit(type, data) { for (const fn of this.listeners.get(type) || []) fn({ type, data: JSON.stringify(data) }); }
  fail() { this.onerror?.(); }
  close() { this.readyState = 2; this.closed = true; }
}

function harness(routes) {
  FakeStream.all = [];
  const calls = [];
  const timers = [];
  const changes = [];
  const statuses = [];
  const request = (path, { signal }) => {
    calls.push(path);
    const handler = routes.find(([pattern]) => pattern.test(path))?.[1];
    if (!handler) return Promise.reject(Object.assign(new Error("no route"), { status: 404 }));
    return Promise.resolve().then(() => handler(path, signal));
  };
  const sync = createFlashSync({
    request, openStream: (url) => new FakeStream(url),
    onChange: (store, detail) => changes.push({ store, ...detail }),
    onStatus: (status) => statuses.push(status),
    setTimer: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimer: (id) => { if (timers[id - 1]) timers[id - 1].fn = null; },
  });
  const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
  const runTimers = async () => { for (const t of timers.splice(0)) t.fn?.(); await flush(); await flush(); };
  return { sync, calls, timers, changes, statuses, flush, runTimers };
}

test("09 首屏后从 event_cursor 订阅，命名事件写入仓库", async () => {
  const h = harness([[/^\/v1\/flash-news\?/, () => ({ items: [news(1)], next_cursor: null, event_cursor: 40 })]]);
  h.sync.open("cls");
  await h.flush(); await h.flush();
  assert.equal(h.calls[0], "/v1/flash-news?platform=cls&limit=30");
  const stream = FakeStream.all[0];
  assert.equal(stream.url, "/v1/flash-news/stream?platform=cls&after=40");
  stream.open();
  assert.equal(h.statuses.at(-1).state, "live");
  stream.emit("created", change(41, "created", news(2)));
  stream.emit("created", change(41, "created", news(2)));
  assert.equal(h.sync.store().size, 2);
  assert.equal(h.changes.filter((c) => c.reason === "live").length, 1, "重复事件不触发刷新");
});

test("10 断线后用 changes 循环补齐（空页也保存 cursor），再从新位置续流", async () => {
  const pages = [
    { items: [change(51, "created", news(2))], cursor: 51, has_more: true },
    { items: [], cursor: 58, has_more: false },
  ];
  const h = harness([
    [/^\/v1\/flash-news\?/, () => ({ items: [news(1)], next_cursor: null, event_cursor: 50 })],
    [/^\/v1\/flash-news\/changes\?/, () => pages.shift()],
  ]);
  h.sync.open("all");
  await h.flush(); await h.flush();
  FakeStream.all[0].open();
  FakeStream.all[0].fail();
  assert.equal(FakeStream.all[0].closed, true);
  assert.equal(h.statuses.at(-1).state, "reconnecting");
  await h.runTimers();
  await h.flush();
  assert.deepEqual(h.calls.slice(1), ["/v1/flash-news/changes?after=50&limit=50", "/v1/flash-news/changes?after=51&limit=50"]);
  assert.equal(h.sync.store().cursor, 58);
  assert.equal(FakeStream.all[1].url, "/v1/flash-news/stream?after=58");
  FakeStream.all[1].open();
  assert.deepEqual(h.statuses.at(-1), { state: "live", recovered: true });
});

test("11 补发返回 410 或流内 reset 时丢弃位点重取首屏", async () => {
  let first = 0;
  const h = harness([
    [/^\/v1\/flash-news\?/, () => ({ items: [news(++first)], next_cursor: null, event_cursor: 60 + first })],
    [/^\/v1\/flash-news\/changes\?/, () => { throw Object.assign(new Error("gone"), { status: 410 }); }],
  ]);
  h.sync.open("all");
  await h.flush(); await h.flush();
  FakeStream.all[0].fail();
  await h.runTimers(); await h.flush(); await h.flush();
  assert.equal(h.calls.filter((p) => p.startsWith("/v1/flash-news?")).length, 2);
  assert.equal(h.sync.store().cursor, 62);
  assert.equal(FakeStream.all[1].url, "/v1/flash-news/stream?after=62");
  FakeStream.all[1].emit("reset", {});
  assert.equal(FakeStream.all[1].closed, true);
  await h.flush(); await h.flush();
  assert.equal(h.sync.store().cursor, 63);
  assert.equal(FakeStream.all[2].url, "/v1/flash-news/stream?after=63");
});

test("12 切换频道时关闭旧订阅、取消旧请求，晚到的旧首屏被忽略", async () => {
  let release;
  const slow = new Promise((resolve) => { release = resolve; });
  const signals = [];
  const h = harness([
    [/platform=cls/, (path, signal) => { signals.push(signal); return slow; }],
    [/important_only=true/, () => ({ items: [news(9, { important: true })], next_cursor: null, event_cursor: 70 })],
    [/^\/v1\/flash-news\?limit/, () => ({ items: [news(1)], next_cursor: null, event_cursor: 69 })],
  ]);
  h.sync.open("all");
  await h.flush(); await h.flush();
  const allStream = FakeStream.all[0];
  h.sync.open("cls");
  assert.equal(allStream.closed, true, "旧频道订阅已释放");
  await h.flush();
  h.sync.open("important");
  assert.equal(signals[0].aborted, true, "旧请求已取消");
  await h.flush(); await h.flush();
  release({ items: [news(5)], next_cursor: null, event_cursor: 1 });
  await h.flush(); await h.flush();
  assert.equal(h.sync.channel, "important");
  assert.deepEqual(h.sync.store().list().map((n) => n.body), ["快讯 9"]);
  assert.equal(FakeStream.all.filter((s) => !s.closed).length, 1, "活动页面只保留一个订阅");
  // 回到「全部」：保留的进度先补发再续流，不重拿首屏。
  h.sync.open("all");
  await h.flush();
  assert.match(h.calls.at(-1), /^\/v1\/flash-news\/changes\?after=69&limit=50$/);
});

test("13 离开页面释放订阅与定时器；401/403 不自动重试", async () => {
  const h = harness([
    [/^\/v1\/flash-news\?/, () => ({ items: [], next_cursor: null, event_cursor: 1 })],
    [/^\/v1\/flash-news\/changes\?/, () => { throw Object.assign(new Error("denied"), { status: 401 }); }],
  ]);
  h.sync.open("all");
  await h.flush(); await h.flush();
  FakeStream.all[0].fail();
  h.sync.pause();
  await h.runTimers();
  assert.equal(h.calls.length, 1, "离开后排队的重连不再执行");
  assert.equal(FakeStream.all.every((s) => s.closed), true);
  h.sync.resume();
  await h.flush(); await h.flush();
  assert.equal(h.statuses.at(-1).state, "error");
  assert.equal(h.statuses.at(-1).retry, false);
  assert.equal(h.timers.filter((t) => t.fn).length, 0);
});

test("14 历史翻页带同样筛选和 next_cursor，切换后晚到的页被丢弃", async () => {
  let resolveMore;
  const h = harness([
    [/cursor=/, () => new Promise((resolve) => { resolveMore = resolve; })],
    [/^\/v1\/flash-news\?/, () => ({ items: [news(2, { important: true })], next_cursor: uuid(77), event_cursor: 80 })],
  ]);
  h.sync.open("important");
  await h.flush(); await h.flush();
  const more = h.sync.more();
  await h.flush();
  assert.equal(h.calls.at(-1), `/v1/flash-news?important_only=true&limit=30&cursor=${uuid(77)}`);
  h.sync.open("jin10");
  resolveMore({ items: [news(1, { important: true })], next_cursor: null, event_cursor: 1 });
  await assert.rejects(more, (error) => error.stale === true);
});

// ── 015.11 分类筛选 ──
const CATS = ["A股", "港股", "美股", "商品期货", "宏观金融", "行业公司"];
const enc = (value) => encodeURIComponent(value);

test("15 分类与中台六类一致；4 个频道 × 7 个选项共 28 种组合，不限分类不传 category", () => {
  assert.deepEqual(FLASH_CATEGORIES, CATS);
  assert.equal(FLASH_FILTERS.length, 28);
  assert.equal(new Set(FLASH_FILTERS).size, 28);
  const base = { all: "", cls: "platform=cls&", jin10: "platform=jin10&", important: "important_only=true&" };
  for (const channel of FLASH_CHANNELS.map((c) => c.key)) {
    assert.equal(filterKey(channel, null), channel);
    assert.equal(flashQuery(filterKey(channel, null), { limit: 30 }), `${base[channel]}limit=30`);
    for (const category of CATS) {
      const key = filterKey(channel, category);
      assert.deepEqual(filterOf(key), { key, channel, category, query: { ...filterOf(channel).query, category } });
      assert.equal(flashQuery(key, { limit: 30 }), `${base[channel]}category=${enc(category)}&limit=30`);
      assert.equal(new URLSearchParams(flashQuery(key, { after: 5 })).get("category"), category, "URLSearchParams 往返一致");
    }
  }
  // 用户例子：美股、美股重点、金十商品期货、财联社 A股。
  assert.equal(flashQuery("all/美股", { limit: 30 }), `category=${enc("美股")}&limit=30`);
  assert.equal(flashQuery("important/美股", { limit: 30 }), `important_only=true&category=${enc("美股")}&limit=30`);
  assert.equal(flashQuery("jin10/商品期货", { limit: 30 }), `platform=jin10&category=${enc("商品期货")}&limit=30`);
  assert.equal(flashQuery("cls/A股", { limit: 30 }), `platform=cls&category=${enc("A股")}&limit=30`);
  // 未知分类回落到不限分类，未知频道回落到全部，不把任意字符串发给中台。
  assert.equal(filterKey("cls", "科技"), "cls");
  assert.equal(filterOf("nope/美股").key, "all/美股");
  assert.equal(flashQuery("all/科技", { limit: 1 }), "limit=1");
});

test("16 分类以 categories 数组为准，兼容旧单分类；分类不进入阅读字段", () => {
  assert.deepEqual(readNews(news(1, { category: "美股", categories: ["美股", "行业公司"] })).categories, ["美股", "行业公司"]);
  assert.deepEqual(readNews(news(2, { category: "港股" })).categories, ["港股"], "旧版只有 category");
  assert.deepEqual(readNews(news(3, { category: null, categories: [] })).categories, []);
  assert.deepEqual(readNews(news(4, { category: null })).categories, []);
  assert.equal(readNews(news(5)).categories, null, "两者都没有时未知，交给服务端筛选");
  assert.deepEqual(readNews(news(6, { categories: ["美股", 7, null] })).categories, ["美股"]);
  assert.deepEqual(Object.keys(readingFields(readNews(news(1, { categories: ["美股"] })))).sort(), ["body", "important", "link", "platform", "publishedAt"]);
});

test("17 未分类进全部、来源与重点；多分类进多个分类；重点与分类须同一版本同时满足", () => {
  const plain = readNews(news(1, { categories: [] }));
  const keyPlain = readNews(news(2, { categories: [], important: true, platform: "jin10", link: null }));
  const multi = readNews(news(3, { categories: ["美股", "行业公司"], platform: "jin10", link: null }));
  const keyGoods = readNews(news(4, { categories: ["商品期货"], important: true }));
  for (const key of ["all", "cls"]) assert.equal(matches(key, plain), true, key);
  for (const key of ["all", "jin10", "important"]) assert.equal(matches(key, keyPlain), true, key);
  for (const category of CATS) {
    assert.equal(matches(`all/${category}`, plain), false, `未分类不进 ${category}`);
    assert.equal(matches(`important/${category}`, keyPlain), false, `未分类重点不进重点 · ${category}`);
  }
  assert.deepEqual(FLASH_FILTERS.filter((key) => matches(key, multi)), ["all", "all/美股", "all/行业公司", "jin10", "jin10/美股", "jin10/行业公司"]);
  assert.deepEqual(FLASH_FILTERS.filter((key) => matches(key, keyGoods)), ["all", "all/商品期货", "cls", "cls/商品期货", "important", "important/商品期货"]);
  assert.equal(matches("important/美股", multi), false, "非重点不进重点 · 美股");
  assert.equal(matches("cls/美股", multi), false, "金十不进财联社 · 美股");
});

test("18 金十正文先到、分类后补：全部不重复不重提醒，分类频道按 id 新增，removed 只影响本筛选", () => {
  const v1 = news(1, { platform: "jin10", link: null, category: null, categories: [] });
  const v2 = { ...v1, version: 2, category: "美股", categories: ["美股", "行业公司"] };
  const v3 = { ...v1, version: 3, category: null, categories: [] };
  const v4 = { ...v2, version: 4 };
  const all = createFlashStore("all");
  const us = createFlashStore("jin10/美股");
  const industry = createFlashStore("all/行业公司");
  for (const store of [all, us, industry]) store.acceptPage({ items: [news(9, { categories: ["美股", "行业公司"], platform: "jin10", link: null })], next_cursor: null, event_cursor: 100 }, { first: true });
  // 第一阶段：只有全部收到 created。
  assert.deepEqual(all.applyChange(change(101, "created", v1)), { kind: "added", id: uuid(1), fresh: true });
  // 第二阶段：中台补充分类，同一个 id、更高版本。
  assert.deepEqual(all.applyChange(change(102, "updated", v2)), { kind: "updated", id: uuid(1), fresh: false }, "全部里只替换，不再提醒");
  assert.equal(all.list().filter((n) => n.id === uuid(1)).length, 1);
  // 第三阶段：分类频道首次收到的就是 updated，按 id 新增；多分类同时进入两个分类频道。
  assert.deepEqual(us.applyChange(change(102, "updated", v2)), { kind: "added", id: uuid(1), fresh: true });
  assert.deepEqual(industry.applyChange(change(102, "updated", v2)), { kind: "added", id: uuid(1), fresh: true });
  assert.deepEqual(us.list().map((n) => n.id).sort(), [uuid(1), uuid(9)], "美股里两条各一次");
  assert.equal(all.size, 2, "全部里仍是两条");
  // 分类撤销：中台给分类频道发 removed（item=null），全部频道收到的是 updated。
  assert.equal(us.applyChange(change(103, "removed", null, { id: uuid(1), version: 3 })).kind, "removed");
  assert.equal(us.has(uuid(1)), false);
  assert.equal(all.applyChange(change(103, "updated", v3)).kind, "updated");
  assert.equal(all.has(uuid(1)), true, "removed 不影响其他频道");
  assert.equal(industry.has(uuid(1)), true, "其他分类仓库各自保留，等自己的事件");
  // 旧的 v2 晚到（历史页）不能把它带回美股；v4 再次归入时出现，但已在本列表出现过，不重复提醒。
  us.acceptPage({ items: [v2], next_cursor: null });
  assert.equal(us.has(uuid(1)), false);
  assert.deepEqual(us.applyChange(change(104, "updated", v4)), { kind: "added", id: uuid(1), fresh: false });
  // 分类数组与当前筛选不符的 updated 视为移出，不靠关键词猜。
  assert.equal(us.applyChange(change(105, "updated", { ...v4, version: 5, categories: ["宏观金融"], category: "宏观金融" })).kind, "removed");
  // 撤回：所有频道都移除。
  assert.equal(industry.applyChange(change(106, "withdrawn", null, { id: uuid(1), version: 6 })).kind, "removed");
  assert.equal(all.applyChange(change(106, "withdrawn", null, { id: uuid(1), version: 6 })).kind, "removed");
  // 原始发布时间排序：较早发布、较晚归类的条目按发布时间插在后面。
  const late = createFlashStore("all/美股");
  late.acceptPage({ items: [news(20, { published_at: "2026-12-14T03:20:00Z", categories: ["美股"] })], next_cursor: null, event_cursor: 200 }, { first: true });
  late.applyChange(change(201, "updated", news(21, { version: 2, published_at: "2026-12-14T03:19:00Z", categories: ["美股"] })));
  late.applyChange(change(202, "created", news(22, { published_at: "2026-12-14T03:21:00Z", categories: ["美股"] })));
  assert.deepEqual(late.list().map((n) => n.body), ["快讯 22", "快讯 20", "快讯 21"]);
});

test("19 28 种组合的首屏、补发、订阅、翻页参数完全一致，各自独立游标", async () => {
  let n = 0;
  const h = harness([
    [/^\/v1\/flash-news\/changes\?/, (path) => ({ items: [], cursor: Number(new URLSearchParams(path.split("?")[1]).get("after")) + 1, has_more: false })],
    [/^\/v1\/flash-news\?/, (path) => (path.includes("cursor=") ? { items: [], next_cursor: null, event_cursor: 1 }
      : { items: [news(++n)], next_cursor: uuid(500 + n), event_cursor: 1000 + n })],
  ]);
  const cursors = new Map();
  for (const key of FLASH_FILTERS) {
    const query = flashQuery(key);
    const prefix = query ? `${query}&` : "";
    h.sync.open(key);
    await h.flush(); await h.flush();
    assert.equal(h.sync.channel, key);
    assert.equal(h.calls.at(-1), `/v1/flash-news?${prefix}limit=30`, `${key} 首屏`);
    const stream = FakeStream.all.at(-1);
    assert.equal(stream.url, `/v1/flash-news/stream?${prefix}after=${h.sync.store().cursor}`, `${key} 订阅`);
    assert.equal(h.sync.store().key, key);
    await h.sync.more();
    assert.equal(h.calls.at(-1), `/v1/flash-news?${prefix}limit=30&cursor=${uuid(500 + n)}`, `${key} 翻页`);
    stream.fail();
    await h.runTimers();
    assert.ok(h.calls.includes(`/v1/flash-news/changes?${prefix}after=${1000 + n}&limit=50`), `${key} 补发`);
    assert.equal(FakeStream.all.at(-1).url, `/v1/flash-news/stream?${prefix}after=${1001 + n}`, `${key} 续流`);
    assert.equal(FakeStream.all.filter((s) => !s.closed).length, 1, `${key} 只有一个订阅`);
    cursors.set(key, h.sync.store().cursor);
  }
  assert.equal(new Set(cursors.values()).size, 28, "每个组合各有游标");
});

test("20 快速切换分类：旧订阅关闭、旧请求取消，晚到的旧首屏与旧事件不串入", async () => {
  const pending = new Map();
  const signals = [];
  const h = harness([
    [/category=/, (path, signal) => { signals.push(signal); return new Promise((resolve) => pending.set(new URLSearchParams(path.split("?")[1]).get("category"), resolve)); }],
    [/^\/v1\/flash-news\?/, () => ({ items: [news(1, { categories: [] })], next_cursor: null, event_cursor: 10 })],
  ]);
  h.sync.open("all");
  await h.flush(); await h.flush();
  const allStream = FakeStream.all[0];
  h.sync.open("all/美股");
  h.sync.open("all/港股");
  h.sync.open("important/港股");
  await h.flush();
  assert.equal(allStream.closed, true);
  assert.deepEqual(signals.slice(0, 2).map((s) => s.aborted), [true, true]);
  pending.get("港股")({ items: [news(3, { categories: ["港股"], important: true })], next_cursor: null, event_cursor: 30 });
  await h.flush(); await h.flush();
  // 旧筛选晚到：美股首屏、全部的旧事件都不能进入当前列表。
  pending.get("美股")({ items: [news(2, { categories: ["美股"] })], next_cursor: null, event_cursor: 20 });
  allStream.emit("created", change(11, "created", news(4)));
  await h.flush(); await h.flush();
  assert.equal(h.sync.channel, "important/港股");
  assert.deepEqual(h.sync.store().list().map((n) => n.body), ["快讯 3"]);
  assert.equal(h.changes.filter((c) => c.store && c.store.key !== "important/港股" && c.store.key !== "all").length, 0, "没有别的组合被画出来");
  assert.equal(FakeStream.all.filter((s) => !s.closed).length, 1);
  assert.match(FakeStream.all.at(-1).url, new RegExp(`^/v1/flash-news/stream\\?important_only=true&category=${enc("港股")}&after=30$`));
});

test("21 补发里分类先移出再归入只算一次新增；进度按最近使用保留上限", async () => {
  const v2 = news(5, { version: 2, categories: ["美股"], platform: "jin10", link: null });
  const h = harness([
    [/^\/v1\/flash-news\/changes\?/, () => ({ items: [
      change(41, "updated", v2), change(42, "removed", null, { id: uuid(5), version: 3 }),
      change(43, "updated", { ...v2, version: 4 }), change(44, "updated", news(1, { version: 2, categories: ["美股"] })),
    ], cursor: 44, has_more: false })],
    [/^\/v1\/flash-news\?/, () => ({ items: [news(1, { categories: ["美股"] })], next_cursor: null, event_cursor: 40 })],
  ]);
  h.sync.open("all/美股");
  await h.flush(); await h.flush();
  FakeStream.all[0].fail();
  await h.runTimers();
  const catchup = h.changes.find((c) => c.reason === "catchup");
  assert.deepEqual(catchup.fresh, [uuid(5)], "同一条只提醒一次，已在列表里的修订不提醒");
  assert.equal(h.sync.store().size, 2);
  // 依次打开全部 28 种组合（all/美股 排第 4，之后又用了 24 种），最早用过的进度被释放，最近的仍在。
  for (const key of FLASH_FILTERS) { h.sync.open(key); await h.flush(); await h.flush(); }
  const firstLoads = (key) => h.calls.filter((p) => p === `/v1/flash-news?${flashQuery(key, { limit: 30 })}`).length;
  assert.equal(firstLoads("all/美股"), 1, "循环里再次进入时仍有进度，只补发");
  h.sync.open("all/美股");
  await h.flush(); await h.flush();
  assert.equal(firstLoads("all/美股"), 2, "太久没用的组合重新取首屏");
  h.sync.open(FLASH_FILTERS.at(-1));
  await h.flush();
  assert.equal(firstLoads(FLASH_FILTERS.at(-1)), 1, "最近用过的组合先补发再续流");
  assert.match(h.calls.at(-1), /^\/v1\/flash-news\/changes\?/);
});
