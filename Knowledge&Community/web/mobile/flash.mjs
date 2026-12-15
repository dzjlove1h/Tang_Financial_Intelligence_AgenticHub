// 财经电报：五个一级频道（全部 / 财联社 / 金十数据 / 加密货币 / 重点）的只读快讯时间线，二级单选随一级频道切换。
// 原四个频道 × 七个分类选项（不限分类 + 中台六类）可组合，切换来源保留分类；加密货币由方程式新闻独占，
// 二级换成「全部异动 + 价格异动、OI 异动、重大行情」，与普通分类分开记忆。筛选交给中台，每个组合独立保存进度。
// 每条只展示发布时间、正文、原文链接、重点标签和来源五个字段；方程式新闻另用同步层的分类标出异动类型。正文一律按纯文本渲染。
// 用户在看历史时，新快讯照常写入列表但保持当前阅读位置，用「有 N 条新快讯」提示，点了再回到最新。
import { client } from "./data.mjs";
import { FLASH_CHANNELS, FLASH_PLATFORMS, channelOf, createFilterMemory, eqnKinds, filterKey, readingFields } from "./flash-model.mjs";
import { createFlashSync } from "./flash-sync.mjs";
import { button, dayKey, dayLabel, el, errorText, icon, skeleton, stateBlock } from "./ui.mjs";

const ANY_CATEGORY = "不限分类";
const ANY_KIND = "全部异动";

const clock = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
const fullClock = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", year: "numeric", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });

function flashError(error) {
  if (error?.status === 403) return "当前账号没有查看财经电报的权限";
  if (error?.status === 404) return "财经电报服务暂未开放";
  return errorText(error);
}

export function createFlash({ tabs, cats, root, request = (path, options) => client.request(path, { endpoint: path.split("?")[0], retry: false, ...options }),
  openStream = (url) => new EventSource(url) }) {
  let active = false;
  // 一级频道与两套二级选项按账号记忆：原四个频道共用一个分类，加密货币单独记异动类型。
  const account = () => (globalThis.tangMember ? `${globalThis.tangMember.org_id}:${globalThis.tangMember.user_id}` : "local");
  const memory = createFilterMemory();
  let { channel, category } = memory.current(account());
  const filter = () => filterKey(channel, category);
  const inCrypto = () => channelOf(channel).group === "crypto";
  let unseen = new Set();
  let loadingMore = null;
  let moreError = null;
  let status = { state: "idle" };
  let recoveredTimer = null;
  const rows = new Map();
  const days = new Map();

  const line = el("div", "flash-status");
  line.setAttribute("role", "status");
  const list = el("div", "flash-list");
  const tail = el("div", "more");
  const sentinel = el("div");
  const pill = button("flash-new", "", () => jumpToLatest());
  pill.hidden = true;
  root.replaceChildren(line, list, tail, sentinel, pill);

  const sync = createFlashSync({
    request,
    openStream,
    identity: account,
    onChange: (store, detail) => paint(store, detail),
    // 状态行高度变化也会推动正文，同样保持阅读位置。
    onStatus: (next) => { status = next; keepPosition(paintStatus); },
  });

  // 只在轨道内横向滚动，不牵动页面纵向位置。
  const smooth = () => (matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");
  function center(track, node, behavior = smooth()) {
    if (!node) return;
    const left = node.offsetLeft - (track.clientWidth - node.offsetWidth) / 2;
    track.scrollTo({ left: Math.max(0, left), behavior });
  }
  // 两端还有未露出的选项时显示渐隐，提示可以横向滑动。
  function paintEdges(track) {
    const max = track.scrollWidth - track.clientWidth;
    track.classList.toggle("more-start", track.scrollLeft > 2);
    track.classList.toggle("more-end", max - track.scrollLeft > 2);
  }
  function slider(track) {
    track.addEventListener("scroll", () => paintEdges(track), { passive: true });
    new ResizeObserver(() => paintEdges(track)).observe(track);
  }

  // ── 一级频道：五个入口；窄屏放不下时可横滑，选中或键盘聚焦的入口滚到可见处 ──
  // 外层是吸顶的栏（底色、分隔线），内层轨道负责横向滚动和两端渐隐，渐隐不会让栏底色变透明。
  const tabTrack = el("div", "flash-tab-track");
  tabs.replaceChildren(tabTrack);
  for (const { key, label } of FLASH_CHANNELS) {
    const tab = button("channel", label, () => {
      if (channel === key) return jumpToLatest();
      ({ channel, category } = memory.channel(account(), key));
      switchFilter();
      center(tabTrack, tab);
    }, { "aria-pressed": "false" });
    tab.dataset.value = key;
    tab.addEventListener("focus", () => { if (tab.matches(":focus-visible")) center(tabTrack, tab); });
    tabTrack.append(tab);
  }
  slider(tabTrack);
  function paintTabs() {
    for (const tab of tabTrack.children) tab.setAttribute("aria-pressed", String(tab.dataset.value === channel));
  }

  // ── 二级选项：单选，横向滑动。原四个频道是「不限分类」+ 六类，加密货币换成「全部异动」+ 三种异动 ──
  const track = el("div", "flash-cat-track");
  cats.replaceChildren(track);
  slider(track);
  let built = null;
  function renderCats() {
    const { group, options } = channelOf(channel);
    if (built === group) return paintCats();
    built = group;
    cats.setAttribute("aria-label", group === "crypto" ? "按异动类型筛选" : "按分类筛选");
    track.replaceChildren(...options.map(({ value, label }) => {
      const chip = button("flash-cat", label, () => {
        if (category === value) return jumpToLatest();
        ({ channel, category } = memory.category(account(), value));
        switchFilter();
        center(track, chip);
      }, { "aria-pressed": "false" });
      chip.dataset.value = value ?? "";
      return chip;
    }));
    paintCats();
    // 换组后直接露出记住的选项，不做滑动动画。
    track.scrollLeft = 0;
    center(track, track.querySelector('[aria-pressed="true"]'), "auto");
    paintEdges(track);
  }
  function paintCats() {
    for (const chip of track.children) chip.setAttribute("aria-pressed", String(chip.dataset.value === (category ?? "")));
  }
  paintTabs();
  renderCats();

  // 切换任一筛选：旧订阅与请求由同步层关闭，列表换成新组合的进度。
  // 筛选栏已吸顶时停在吸顶位置，栏位不跳动，方便连续点选；未吸顶时不滚动。
  function switchFilter() {
    paintTabs();
    renderCats();
    unseen = new Set();
    moreError = null;
    loadingMore = null;
    line.className = "flash-status";
    line.replaceChildren();
    clearList();
    window.scrollTo(0, Math.min(window.scrollY, stuckAt()));
    if (active) sync.open(filter());
  }
  // 频道栏本身吸顶时量不出原位，用它上方随页面滚走的品牌行推算开始吸顶的滚动距离。
  const stuckAt = () => {
    const above = tabs.previousElementSibling;
    if (!above) return 0;
    return Math.max(0, above.getBoundingClientRect().bottom + window.scrollY - (parseFloat(getComputedStyle(tabs).top) || 0));
  };

  function clearList() {
    rows.clear();
    days.clear();
    list.replaceChildren();
    paintPill();
  }

  // ── 单条快讯：五个字段；方程式新闻在时间后标出异动类型 ──
  function renderRow(news) {
    const { publishedAt, body, link, important, platform } = readingFields(news);
    // 异动类型取自同步层的分类（categories，兼容 category），只用来画标签，不进入阅读字段。
    const kinds = eqnKinds(news);
    const row = el("article", ["flash-item", important ? "key" : "", kinds.some((kind) => kind.tone === "major") ? "major" : ""].filter(Boolean).join(" "));
    row.dataset.id = news.id;
    row.dataset.p = platform;
    const date = new Date(publishedAt);
    const stamp = el("time", null, clock.format(date));
    stamp.dateTime = publishedAt;
    stamp.title = fullClock.format(date);
    const source = el("span", "flash-src", FLASH_PLATFORMS.get(platform));
    source.dataset.p = platform;
    const tags = kinds.map(({ label, tone }) => {
      const tag = el("span", "flash-kind", label);
      tag.dataset.kind = tone;
      return tag;
    });
    const meta = el("div", "flash-meta", stamp, ...tags, source);
    if (important === true) meta.append(el("span", "flash-key", "重点"));
    if (link) {
      const original = el("a", "source-link", "原文", icon("external"));
      original.href = link;
      original.target = "_blank";
      original.rel = "noopener noreferrer";
      original.setAttribute("aria-label", `查看${FLASH_PLATFORMS.get(platform)}原文`);
      meta.append(original);
    }
    const text = el("p", "flash-body");
    text.textContent = body;
    row.append(meta, text);
    return row;
  }

  function dayHeader(date) {
    const key = dayKey(date);
    let header = days.get(key);
    if (!header) {
      const label = dayLabel(date);
      header = el("h2", "day", label.name, el("small", null, label.sub));
      days.set(key, header);
    }
    return header;
  }

  // ── 阅读位置：不在最新处时，记录视口内首条的位置，变更后补偿滚动，内容不跳 ──
  // 两级筛选栏一起吸顶，以分类栏底边为阅读区上沿。
  const barBottom = () => cats.getBoundingClientRect().bottom;
  const atLatest = () => window.scrollY <= 4 || list.getBoundingClientRect().top >= barBottom() - 4;
  function anchors() {
    const edge = barBottom();
    const found = [];
    for (const node of list.children) {
      if (!node.classList.contains("flash-item")) continue;
      const rect = node.getBoundingClientRect();
      if (rect.bottom > edge) found.push([node, rect.top]);
      if (found.length >= 4) break;
    }
    return found;
  }
  function keepPosition(mutate) {
    if (root.closest(".page")?.hidden || atLatest()) return mutate();
    const marks = anchors();
    mutate();
    const kept = marks.find(([node]) => node.isConnected);
    if (kept) {
      const shift = kept[0].getBoundingClientRect().top - kept[1];
      if (Math.abs(shift) >= 1) window.scrollBy(0, shift);
    }
  }

  function reconcile(store) {
    const wanted = [];
    const live = new Set();
    let lastDay = null;
    for (const news of store.list()) {
      const date = new Date(news.publishedAt);
      const key = dayKey(date);
      if (key !== lastDay) { lastDay = key; wanted.push(dayHeader(date)); }
      live.add(news.id);
      const known = rows.get(news.id);
      if (!known || known.version !== news.version) {
        const node = renderRow(news);
        if (known) known.node.replaceWith(node);
        rows.set(news.id, { node, version: news.version });
      }
      wanted.push(rows.get(news.id).node);
    }
    for (const [id, { node }] of rows) if (!live.has(id)) { node.remove(); rows.delete(id); }
    // 按目标顺序就地移动节点，已渲染的条目不重建。
    let cursor = list.firstChild;
    for (const node of wanted) {
      if (node === cursor) { cursor = cursor.nextSibling; continue; }
      list.insertBefore(node, cursor);
    }
    while (cursor) { const next = cursor.nextSibling; cursor.remove(); cursor = next; }
    for (const [key, header] of days) if (!header.isConnected) days.delete(key);
  }

  function paint(store, detail) {
    if (!store) {
      clearList();
      list.replaceChildren(skeleton(6));
      paintTail(null);
      return;
    }
    // 同步层已按代数丢弃旧筛选的结果，这里再核对一次，任何情况下都不把别的组合画进当前列表。
    if (store.key !== filter()) return;
    if (detail.reason === "first" || detail.reason === "reset") list.replaceChildren();
    const browsing = active && !atLatest() && ["live", "catchup"].includes(detail.reason);
    keepPosition(() => reconcile(store));
    // 只有本列表第一次出现、且已渲染出来的快讯才计入提示；修订、补充分类、移出后再归入都不重复提醒。
    if (browsing) for (const id of detail.fresh || []) if (rows.has(id)) unseen.add(id);
    for (const id of unseen) if (!store.has(id)) unseen.delete(id);
    paintPill();
    paintTail(store);
    // 一页不够填满屏幕时继续向下翻。
    requestAnimationFrame(() => { if (nearEnd()) void more(); });
  }

  function paintPill() {
    pill.hidden = unseen.size === 0;
    pill.replaceChildren(icon("chevronDown"), `有 ${unseen.size > 99 ? "99+" : unseen.size} 条${inCrypto() ? "新异动" : "新快讯"}`);
    pill.firstChild.style.transform = "rotate(180deg)";
  }

  function jumpToLatest() {
    unseen = new Set();
    paintPill();
    window.scrollTo({ top: 0, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }

  function paintTail(store) {
    if (!store) { tail.replaceChildren(); return; }
    if (!store.size && store.exhausted) {
      list.replaceChildren(emptyState());
      tail.replaceChildren();
      return;
    }
    if (loadingMore) tail.replaceChildren(el("span", "spinner"));
    else if (moreError) tail.replaceChildren(button("btn small ghost", `${flashError(moreError)} · 点此重试`, () => { moreError = null; void more(); }));
    else tail.replaceChildren(store.exhausted ? "已经到底了" : "");
  }

  // 空状态说明当前组合，并给出放宽一级的出口：有分类先「不限分类」或「全部异动」，否则回到「全部」。
  // 只有中台确实返回空列表才显示；方程式新闻长时间没有新异动时保留原列表，不走这里。
  function emptyState() {
    const current = channelOf(channel);
    if (current.group === "crypto") {
      const kind = current.options.find((option) => option.value === category);
      return stateBlock(category
        ? { title: "暂无此类异动", text: `方程式新闻的${kind.label}会自动出现在这里`, action: ANY_KIND, onAction: () => track.firstElementChild.click() }
        : { title: "暂无行情异动", text: "方程式新闻的价格异动、OI 异动和重大行情会自动出现在这里", action: "查看全部", onAction: () => tabTrack.firstElementChild.click() });
    }
    const label = current.label;
    const kind = channel === "important" ? "重点快讯" : "快讯";
    if (category) {
      return stateBlock({
        title: `暂时没有${category}${kind}`,
        text: `${channel === "all" ? "" : `${label} · `}${category}的新快讯会自动出现在这里`,
        action: ANY_CATEGORY, onAction: () => track.firstElementChild.click(),
      });
    }
    return stateBlock({
      title: `暂时没有${kind}`,
      text: channel === "all" ? "有新快讯时会自动出现在这里" : `${label}的新快讯会自动出现在这里`,
      action: channel === "all" ? null : "查看全部", onAction: () => tabTrack.firstElementChild.click(),
    });
  }

  function paintStatus() {
    clearTimeout(recoveredTimer);
    const { state, error, retry, recovered, hasData } = status;
    // 离开页面与例行补齐时保留上一次的状态行，避免闪动。
    if (state === "idle" || state === "syncing") return;
    line.className = "flash-status";
    line.replaceChildren();
    if (state === "loading") return;
    if (state === "live") {
      if (recovered) {
        const shown = status;
        line.classList.add("ok");
        line.append(el("i", "dot"), "连接已恢复，缺失的快讯已补齐");
        recoveredTimer = setTimeout(() => { if (status === shown) { status = { state: "live" }; keepPosition(paintStatus); } }, 3000);
      } else {
        line.classList.add("live");
        line.append(el("i", "dot"), "实时更新中");
      }
      return;
    }
    if (state === "reconnecting") {
      line.classList.add("warn");
      line.append(el("span", "spinner"), "连接中断，正在重新连接…");
      return;
    }
    if (state === "error") {
      const text = flashError(error);
      if (!hasData) {
        list.replaceChildren(stateBlock({ title: "财经电报暂时打不开", text: retry ? `${text}，稍后会自动重试` : text,
          action: "重新加载", onAction: () => sync.reload() }));
        tail.replaceChildren();
        return;
      }
      line.classList.add("warn");
      line.append(el("span", null, retry ? `${text}，正在等待重试` : text), button("btn small ghost", "立即重试", () => sync.retry()));
    }
  }

  // ── 历史翻页 ──
  const nearEnd = () => active && !root.closest(".page")?.hidden && sentinel.getBoundingClientRect().top < innerHeight + 600;
  async function more() {
    const store = sync.store();
    if (!store || store.exhausted || loadingMore || moreError) return;
    const pending = sync.more();
    loadingMore = pending;
    paintTail(store);
    try {
      await pending;
    } catch (error) {
      if (!error?.stale && sync.store() === store) moreError = error;
    } finally {
      if (loadingMore === pending) loadingMore = null;
      if (sync.store() === store) paintTail(store);
    }
  }
  new IntersectionObserver((entries) => {
    if (entries.some((entry) => entry.isIntersecting)) void more();
  }, { rootMargin: "600px 0px" }).observe(sentinel);

  // 回到最新处时清掉提示。
  window.addEventListener("scroll", () => {
    if (active && unseen.size && atLatest()) { unseen = new Set(); paintPill(); }
  }, { passive: true });

  // 切到后台关闭订阅；回到前台或网络恢复时补齐缺口再续流。
  document.addEventListener("visibilitychange", () => {
    if (!active) return;
    if (document.hidden) sync.pause(); else sync.resume();
  });
  window.addEventListener("online", () => { if (active && !document.hidden) sync.resume(); });

  return {
    enter() {
      if (active) return;
      active = true;
      document.documentElement.classList.add("flash-active");
      if (sync.channel === filter()) sync.resume(); else sync.open(filter());
      // 页面刚显示时轨道才有宽度：露出选中的一级频道和二级选项，并刷新两端渐隐。
      requestAnimationFrame(() => {
        center(tabTrack, tabTrack.querySelector('[aria-pressed="true"]'), "auto");
        center(track, track.querySelector('[aria-pressed="true"]'), "auto");
        paintEdges(tabTrack);
        paintEdges(track);
      });
    },
    leave() {
      if (!active) return;
      active = false;
      document.documentElement.classList.remove("flash-active");
      sync.pause();
    },
    jumpToLatest,
    get channel() { return channel; },
    get category() { return category; },
    get unseen() { return unseen.size; },
  };
}
