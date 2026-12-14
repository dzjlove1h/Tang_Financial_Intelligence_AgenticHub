// 财经电报同步逻辑单测：不依赖浏览器与网络。
// 这里的快讯对象只用于覆盖线上无法安全制造的边界（撤回、降级、410、reset、晚到响应），
// 页面与真实中台的联调见 flash-browser.test.mjs。
import assert from "node:assert/strict";
import test from "node:test";
import { FLASH_CHANNELS, createFlashStore, flashQuery, readNews, readingFields, trustedLink } from "../../web/mobile/flash-model.mjs";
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
