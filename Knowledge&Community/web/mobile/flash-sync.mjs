// 财经电报的同步控制：首屏 → 订阅 → 断线补发 → 续流。
// 筛选是一级频道 × 二级选项（见 flash-model.mjs 的 filterOf），首屏、翻页、补发、订阅四个请求共用同一组参数，
// 每个筛选（含加密货币的 platform=eqn 与异动类型）按账号独立保存仓库与事件游标。
// 活动页面只保留一个订阅；切换筛选或离开页面时关闭连接、取消请求和定时器，晚到结果一律忽略。
// 方程式新闻发布稀疏，长时间没有事件属于正常静默：连接由服务端心跳维持，这里不设无消息超时，也不清空列表。
// 依赖通过参数注入（request、openStream、定时器），不直接访问 DOM，便于在 Node 中单测。
import { createFlashStore, filterOf, flashQuery } from "./flash-model.mjs";

const EVENTS = ["created", "updated", "withdrawn", "removed"];
const PAGE = 30;
const CHANGES_PAGE = 50;
// 补发超过这么多页仍未追平，说明离开太久，直接重取首屏更快。
const MAX_CATCHUP_PAGES = 20;
const BACKOFF = [1000, 2000, 4000, 8000, 15000, 30000];
// 4 个原频道 × 7 个分类 + 加密货币 4 个视图，最多 32 个筛选；只保留最近用过的这么多份进度，更早的再进入时重取首屏。
const MAX_STORES = 12;

/**
 * @param {object} deps
 * @param {(path: string, options: { signal: AbortSignal }) => Promise<any>} deps.request  GET JSON，失败抛出带 status 的错误
 * @param {(url: string) => EventSource} deps.openStream
 * @param {(store, detail) => void} deps.onChange  仓库内容变化
 * @param {(status) => void} deps.onStatus  loading | syncing | live | reconnecting | error | idle
 * @param {() => string} [deps.identity]  每个身份独立保存进度
 */
export function createFlashSync({ request, openStream, onChange = () => {}, onStatus = () => {},
  identity = () => "local", setTimer = (fn, ms) => setTimeout(fn, ms), clearTimer = (id) => clearTimeout(id) }) {
  const stores = new Map();
  let channel = null;
  let generation = 0;
  let stream = null;
  let timer = null;
  let controllers = new Set();
  let failures = 0;
  let status = { state: "idle" };
  let wasBroken = false;

  const keyOf = (name) => `${identity()}|${name}`;
  const current = () => (channel ? stores.get(keyOf(channel)) : null);

  // 按最近使用排序（Map 保留插入顺序），超出上限时丢弃最久未用、且不是当前筛选的进度。
  function keep(name, store) {
    const key = keyOf(name);
    stores.delete(key);
    stores.set(key, store);
    for (const old of stores.keys()) {
      if (stores.size <= MAX_STORES) break;
      if (old !== keyOf(channel)) stores.delete(old);
    }
  }

  function setStatus(next) {
    status = next;
    onStatus(next);
  }

  // 每次请求绑定当前代数；代数变化（切频道、离开页面）后结果作废。
  async function fetchJson(path, gen) {
    const controller = new AbortController();
    controllers.add(controller);
    try {
      const body = await request(path, { signal: controller.signal });
      if (gen !== generation) throw stale();
      return body;
    } catch (error) {
      if (gen !== generation || controller.signal.aborted) throw stale();
      throw error;
    } finally {
      controllers.delete(controller);
    }
  }

  function closeStream() {
    if (!stream) return;
    stream.onopen = stream.onerror = null;
    stream.close();
    stream = null;
  }

  function halt() {
    generation++;
    closeStream();
    if (timer != null) clearTimer(timer);
    timer = null;
    for (const controller of controllers) controller.abort();
    controllers = new Set();
  }

  const retryable = (error) => !error?.status || error.status === 0 || error.status === 429 || error.status >= 500;

  function fail(error, gen, retry) {
    if (gen !== generation || error?.stale) return;
    const auto = retryable(error);
    setStatus({ state: "error", error, retry: auto, hasData: Boolean(current()) });
    if (auto) schedule(retry, gen);
  }

  function schedule(fn, gen) {
    if (timer != null) clearTimer(timer);
    const delay = BACKOFF[Math.min(failures, BACKOFF.length - 1)];
    failures++;
    timer = setTimer(() => { timer = null; if (gen === generation) fn(); }, delay);
  }

  async function loadFirst(gen = generation) {
    const name = channel;
    stores.delete(keyOf(name));
    setStatus({ state: "loading" });
    onChange(null, { reason: "reset" });
    try {
      const page = await fetchJson(`/v1/flash-news?${flashQuery(name, { limit: PAGE })}`, gen);
      const store = createFlashStore(name);
      store.acceptPage(page, { first: true });
      keep(name, store);
      onChange(store, { reason: "first", added: 0, fresh: [] });
      connect(gen);
    } catch (error) {
      fail(error, gen, () => loadFirst(gen));
    }
  }

  // 从最后成功处理的位置补齐缺口，空页也保存返回的 cursor，直到 has_more=false。
  async function catchUp(gen) {
    const store = current();
    let pages = 0;
    let added = 0;
    const fresh = new Set();
    for (;;) {
      if (++pages > MAX_CATCHUP_PAGES) return "too_far";
      const reply = await fetchJson(`/v1/flash-news/changes?${flashQuery(channel, { after: store.cursor, limit: CHANGES_PAGE })}`, gen);
      if (!Array.isArray(reply?.items)) throw Object.assign(new Error("补发响应无效"), { kind: "invalid_response" });
      for (const change of reply.items) {
        const result = store.applyChange(change);
        if (result.kind === "added") added++;
        if (result.fresh) fresh.add(result.id);
      }
      store.cursor = reply.cursor;
      if (!reply.has_more) break;
    }
    onChange(store, { reason: "catchup", added, fresh: [...fresh] });
    return "ok";
  }

  // quiet：回到页面或前台时的例行补齐，不提示「连接中断」。
  async function resume(gen = generation, quiet = false) {
    if (!current()) return loadFirst(gen);
    setStatus({ state: quiet ? "syncing" : "reconnecting", hasData: true });
    try {
      if (await catchUp(gen) === "too_far") return loadFirst(gen);
      connect(gen);
    } catch (error) {
      if (error?.stale || gen !== generation) return;
      // 410：位点已过期，丢弃本频道进度重拿首屏。
      if (error?.status === 410) return loadFirst(gen);
      wasBroken = true;
      fail(error, gen, () => resume(gen));
    }
  }

  function connect(gen) {
    if (gen !== generation) return;
    closeStream();
    const store = current();
    const source = openStream(`/v1/flash-news/stream?${flashQuery(channel, { after: store.cursor })}`);
    stream = source;
    source.onopen = () => {
      if (stream !== source) return;
      failures = 0;
      setStatus({ state: "live", recovered: wasBroken });
      wasBroken = false;
    };
    // 原生 EventSource 看不到 HTTP 状态：出错先关闭，再用补发接口判断是 410、身份失效还是网络问题。
    source.onerror = () => {
      if (stream !== source) return;
      closeStream();
      wasBroken = true;
      setStatus({ state: "reconnecting", hasData: true });
      schedule(() => resume(gen), gen);
    };
    const handle = (event) => {
      if (stream !== source || gen !== generation) return;
      let change;
      try { change = JSON.parse(event.data); } catch { return; }
      if (change && change.type == null) change.type = event.type;
      const result = store.applyChange(change);
      if (result.kind === "added" || result.kind === "updated" || result.kind === "removed") {
        onChange(store, { reason: "live", added: result.kind === "added" ? 1 : 0, fresh: result.fresh ? [result.id] : [],
          kind: result.kind, id: result.id });
      }
    };
    for (const type of EVENTS) source.addEventListener(type, handle);
    // 流内位点过期：服务端发 reset 后关闭，重取首屏。
    source.addEventListener("reset", () => {
      if (stream !== source || gen !== generation) return;
      closeStream();
      void loadFirst(gen);
    });
  }

  return {
    // 打开筛选（如 "all"、"important/美股"、"crypto/OI异动"）：首次进入取首屏；返回已有进度的筛选时先补齐缺口再续流。
    open(name) {
      halt();
      channel = filterOf(name).key;
      failures = 0;
      wasBroken = false;
      const gen = generation;
      const store = current();
      if (store) {
        keep(channel, store);
        onChange(store, { reason: "restore", added: 0, fresh: [] });
        void resume(gen, true);
      } else void loadFirst(gen);
    },
    // 离开页面、切到后台：关闭订阅和请求，保留频道进度。
    pause() { halt(); setStatus({ state: "idle" }); },
    // 回到前台或网络恢复：立即补齐并续流。
    resume() {
      if (!channel) return;
      if (stream && stream.readyState !== 2) return;
      halt();
      failures = 0;
      void resume(generation, !wasBroken);
    },
    retry() {
      if (!channel) return;
      halt();
      failures = 0;
      void resume(generation);
    },
    reload() {
      if (!channel) return;
      halt();
      failures = 0;
      void loadFirst(generation);
    },
    // 历史翻页：同样筛选加 next_cursor，不改实时游标。
    async more() {
      const store = current();
      if (!store || store.exhausted) return { done: true };
      const gen = generation;
      const page = await fetchJson(`/v1/flash-news?${flashQuery(channel, { limit: PAGE, cursor: store.nextCursor })}`, gen);
      if (current() !== store) throw stale();
      store.acceptPage(page);
      onChange(store, { reason: "more", added: 0, fresh: [] });
      return { done: store.exhausted };
    },
    // 退出登录：清理所有身份的进度。
    clear() { halt(); stores.clear(); channel = null; setStatus({ state: "idle" }); },
    store: current,
    get channel() { return channel; },
    get status() { return status; },
    get streaming() { return Boolean(stream); },
  };
}

function stale() {
  return Object.assign(new Error("过期的快讯请求"), { stale: true });
}
