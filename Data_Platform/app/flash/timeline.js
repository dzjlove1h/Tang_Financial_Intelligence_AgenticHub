config => {
  "use strict";
  const [platform, selector] = config;
  const cls = platform === "cls";
  const visible = el => Boolean(el && el.checkVisibility({opacityProperty:true, visibilityProperty:true}) &&
    el.getClientRects().length && !el.closest('[hidden],[inert],[aria-hidden="true"]'));
  const text = el => visible(el) ? el.innerText.replace(/\s+/g, " ").trim() : "";
  const clockPattern = /^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$/;
  function permalink(box, node) {
    for (const a of box.querySelectorAll("a[href]")) {
      if (!visible(a) || (cls && node.contains(a))) continue;
      try {
        const url = new URL(a.href);
        if (url.username || url.password) continue;
        if (cls ? url.origin === "https://www.cls.cn" && /^\/detail\/\d+\/?$/.test(url.pathname)
                : url.origin === "https://flash.jin10.com" && /^\/detail\/[a-zA-Z0-9_-]+(?:\.html)?$/.test(url.pathname))
          return url.origin + url.pathname;
      } catch {}
    }
    return null;
  }

  function subjects(box, node, link) {
    const ids = new Set(), topics = new Map();
    if (!link || box === node) return [];
    for (const a of box.querySelectorAll("a[href]")) {
      if (!visible(a) || node.contains(a) || a.closest(".p-t-20.p-b-20") !== box) continue;
      let url;
      try { url = new URL(a.href); } catch { continue; }
      if (url.origin !== "https://www.cls.cn" || url.username || url.password) continue;
      const detail = url.pathname.match(/^\/detail\/(\d+)\/?$/);
      if (detail) ids.add(detail[1]);
      const match = url.pathname.match(/^\/subject\/(\d{1,24})\/?$/);
      if (!match) continue;
      const id = match[1], name = text(a);
      if (!name || name.length > 100) continue;
      if (topics.has(id) && topics.get(id) !== name) return [];
      topics.set(id, name);
    }
    if (ids.size !== 1 || !ids.has(link.replace(/\/$/, "").split("/").pop()) || topics.size > 64) return [];
    return [...topics].map(([id, name]) => ({id, name}));
  }

  function parse(el) {
    const box = cls ? el.closest(".p-t-20.p-b-20") || el : el;
    if (!visible(el) || box.closest(".is-vip,.is-ad,.is-locked") ||
        box.querySelector('.ad-tag,.is-locked,.vip-tag,.is-vip,.paywall,[aria-label="广告"]') ||
        /开通会员|开通VIP|点击解锁|登录后查看|付费阅读|查看全文需|会员专享|仅限会员|会员可见|解锁全文|订阅后可见|VIP专享|展开全文|展开剩余/.test(text(box))) return;
    const node = cls ? el : el.querySelector(".right-content .flash-text");
    if (!visible(node) || node.closest(".is-collapsed,.collapsed")) return;
    for (let parent=node; parent && parent!==box; parent=parent.parentElement) {
      if (/(hidden|clip)/.test(getComputedStyle(parent).overflowY) && parent.scrollHeight > parent.clientHeight+2) return;
    }
    const card = !cls && el.closest(".jin-flash-item-container.is-normal");
    const locked = ".is-plus,.is-vip,.is-locked,.need-unlock,.unlock-flash-btn,.paywall";
    if (card && (card.closest(locked) || card.querySelector(locked))) return;
    let full = text(node);
    // After midnight older CLS cards put a calendar heading before the clock.
    const calendar = cls && full.match(/^(\d{4})\.(\d\d)\.(\d\d)\s+星期[一二三四五六日天]\s*(?=\d\d:\d\d:\d\d)/);
    if (calendar) full = full.slice(calendar[0].length);
    const clock = cls ? full.slice(0,8) : text(el.querySelector(".item-time"));
    const body = cls ? full.slice(8).trim() : full;
    if (!clockPattern.test(clock) || !body || /^(广告|推广|点击解锁|(?:PLUS\s*)*专享快讯[，,]解锁直达)$/.test(body)) return;
    const title = cls ? body.match(/^【([^】]{1,160})】/)?.[1] : text(el.querySelector(".right-common-title"));
    const link = permalink(box, node);
    const meta = {};
    if (calendar) meta.display_day = calendar.slice(1).join("-");
    if (cls) {
      const tags = subjects(box, node, link);
      if (tags.length) meta.native_categories = tags;
    } else if (card) {
      const id = card.id.match(/^flash(\d{1,32})$/)?.[1];
      if (id && (!link || link.split("/").pop().replace(/\.html$/, "") === id)) meta.card_id = id;
    }
    return {clock, title:title || null, body, link, ...meta,
      // The previous day's red date heading is separate from the news highlight.
      important_hint:cls ? [...el.querySelectorAll(".c-de0422")].some(mark =>
        visible(mark) && (!calendar || text(mark) !== calendar[0].trim())) : el.matches(".is-important"),
      status:link && /^(?:该条(?:消息|电报|快讯)已撤回|已撤回)$/.test(body) ? "withdrawn" : "active"};
  }

  let rows = [], previous = new Map(), seq = 0, scheduled = false, error = null, emptySince;
  let scanned = 0, wake = null;
  const listRoot = cls ? ".f-l.w-894" : ".jin-flash_list";
  const batches = [];
  function scan() {
    scheduled = false;
    scanned = Date.now();
    if (error) return;
    const root = document.body;
    if (!root) { emptySince ??= Date.now(); return; }
    if (/请完成安全验证|请完成验证|拖动滑块|人机验证|请输入验证码|访问过于频繁|请先登录后继续|^安全验证$|verify you are human|captcha challenge/i.test(root.innerText) ||
        [...root.querySelectorAll('iframe[title*="captcha" i],input[autocomplete="one-time-code"]')].some(visible)) {
      error = "challenge";
      observer.disconnect();
      wake?.();
      return;
    }
    rows = [...root.querySelectorAll(selector)].map(parse).filter(Boolean);
    if (!rows.length) emptySince ??= Date.now();
    else emptySince = null;
    const counts = new Map();
    const entries = rows.filter(entry => {
      const key = JSON.stringify(entry), count = (counts.get(key) || 0) + 1;
      counts.set(key, count);
      return count > (previous.get(key) || 0);
    });
    previous = counts;
    if (entries.length) batches.push({baseline:seq === 0, seq:++seq, seen_ms:Date.now(), entries});
    if (batches.length > 512) { error = "queue_overflow"; observer.disconnect(); }
    if (batches.length || error) wake?.();
  }
  const observer = new MutationObserver(records => {
    // Price tickers and clocks outside the timeline should not trigger a layout on every tick.
    if (scheduled || !records.some(m => {
      const el = m.target.nodeType === 1 ? m.target : m.target.parentElement;
      return el?.closest(listRoot) ||
        [...m.addedNodes].some(node => node.nodeType === 1 &&
          (node.matches(listRoot) || node.querySelector(listRoot))) ||
        [...m.addedNodes].some(node => /请完成安全验证|验证码|captcha challenge/i.test(node.textContent || ""));
    })) return;
    if (!scheduled) { scheduled = true; setTimeout(scan,25); }
  });
  observer.observe(document.documentElement, {subtree:true, childList:true, characterData:true,
    attributes:true, attributeFilter:["class","hidden","aria-hidden","href","id"]});
  scan();
  return {
    async read(snapshot, waitMs = 0) {
      if (!navigator.onLine) return {error:"offline"};
      if (snapshot || Date.now() - scanned >= 1000) scan();
      // One owner reads this handle. Return as soon as scan has a complete batch.
      // A missed signal cannot lose it: ack is still explicit and follows fsync.
      if (waitMs > 0 && !snapshot && !batches.length && !error) {
        await new Promise(resolve => {
          const timer = setTimeout(resolve, waitMs);
          wake = () => { clearTimeout(timer); resolve(); };
        });
        wake = null;
        if (!navigator.onLine) return {error:"offline"};
        if (!batches.length && !error && Date.now() - scanned >= 1000) scan();
      }
      return {error, empty_ms:emptySince ? Date.now()-emptySince : 0,
        batches:snapshot ? [{seq, seen_ms:Date.now(), baseline:true, entries:rows}] : batches};
    },
    ack(n) { while (batches.length && batches[0].seq <= n) batches.shift(); }
  };
}
