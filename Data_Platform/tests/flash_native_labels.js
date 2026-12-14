// 015.8 research only. Match the adapter snapshot to a unique rendered card.
// No request, page mutation, framework state or text classification.
([platform, selector, rows]) => {
  const cls = platform === "cls";
  const visible = e => !!e && e.checkVisibility({opacityProperty:true, visibilityProperty:true}) &&
    e.getClientRects().length > 0 && !e.closest('[hidden],[inert],[aria-hidden=true]');
  const all = (root, css) => [...root.querySelectorAll(css)].filter(visible);
  const text = e => visible(e) ? (e.innerText || "").replace(/\s+/g, " ").trim() : "";
  const texts = css => all(document, css).map(text).filter(Boolean);
  const channels = texts(".classify-newest-panel .category-tag");
  const selected = texts(".classify-newest-panel .category-tag.active");
  const tabs = texts(cls ? "h3.level-2-nav a.c-ef9524" : ".classify-item.active");
  const cards = [], nodes = all(document, selector);
  const container = cls ? ".p-t-20.p-b-20" : ".jin-flash-item-container.is-normal";

  function clsInfo(box, node, row) {
    const topics = new Map(), ids = new Set();
    for (const a of all(box, "a[href]")) {
      if (a.closest(container) !== box || node.contains(a)) continue;
      let url;
      try { url = new URL(a.href); } catch { continue; }
      if (url.origin !== "https://www.cls.cn" || url.username || url.password) continue;
      const detail = url.pathname.match(/^\/detail\/(\d+)\/?$/);
      if (detail) ids.add(detail[1]);
      const subject = url.pathname.match(/^\/subject\/(\d+)\/?$/);
      if (!subject || !text(a)) continue;
      if (topics.has(subject[1]) && topics.get(subject[1]) !== text(a)) return null;
      topics.set(subject[1], text(a));
    }
    const [id] = ids;
    if (ids.size !== 1 || row.link !== "https://www.cls.cn/detail/" + id) return null;
    return {id, topics:[...topics]};
  }

  function jinInfo(box) {
    const match = box.id.match(/^flash(\d+)$/);
    if (!match) return null;
    // Only count exact native label elements. A product badge or a related article is not a channel.
    const badges = all(box, ".category-tag,.jin-tag,[class*='channel'],[class*='category']")
      .filter(e => !e.closest(".flash-text,.right-common-title,.flash-remark")).map(text);
    const fields = "[data-category],[data-categories],[data-channel],[data-tag],[data-tags],[data-classify],[data-market],[data-topic]";
    return {id:match[1], badges:badges.filter(Boolean), fields:box.matches(fields) || !!all(box, fields).length};
  }

  for (const [i, row] of rows.entries()) {
    if (row.status !== "active") continue;
    const matches = nodes.filter(e => {
      if (cls) {
        const body = text(e).replace(/^\d{4}\.\d\d\.\d\d\s+星期[一二三四五六日天]\s*(?=\d\d:\d\d:\d\d)/, "");
        return body.slice(0,8) === row.clock && body.slice(8).trim() === row.body;
      }
      return text(e.querySelector(".item-time")) === row.clock &&
        text(e.querySelector(".right-content .flash-text")) === row.body &&
        text(e.querySelector(".right-common-title")) === (row.title || "") &&
        e.matches(".is-important") === row.important_hint;
    });
    if (matches.length !== 1) continue;
    const [node] = matches, box = node.closest(container);
    const locked = ".is-plus,.is-vip,.is-locked,.need-unlock,.unlock-flash-btn,.paywall";
    if (!visible(box) || box.closest(locked) || box.querySelector(locked)) continue;
    const info = cls ? clsInfo(box, node, row) : jinInfo(box);
    if (info) cards.push({i, ...info});
  }
  const unique = cards.filter(c => cards.filter(x => x.id === c.id).length === 1);
  return {tabs, selected, channels, skipped:rows.length - unique.length, cards:unique};
}
