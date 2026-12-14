// Read-only research probe. A returned URL is a candidate until its detail page is checked.
([selector, row]) => {
  const visible = e => !!e && e.checkVisibility({opacityProperty:true,visibilityProperty:true}) &&
    e.getClientRects().length > 0 && !e.closest('[aria-hidden=true],[hidden],[inert]');
  const all = (root, css) => [...root.querySelectorAll(css)].filter(visible);
  const text = e => visible(e) ? e.innerText.replace(/\s+/g," ").trim() : "";
  const menus = () => all(document, ".share-tools-popover");
  const active = () => all(document, ".detail-btn.is-active");
  function target() {
    const matches = all(document, selector).filter(e =>
      text(e.querySelector(".item-time")) === row.clock &&
      text(e.querySelector(".right-content .flash-text")) === row.body &&
      text(e.querySelector(".right-common-title")) === (row.title || "") &&
      e.matches(".is-important") === row.important_hint
    );
    return matches.length === 1 ? matches[0] : null;
  }

  // Bind to the actual rendered card, never to the list index.
  const card = target();
  if (!card || menus().length || active().length) return null;
  const buttons = all(card, ".detail-btn");
  if (buttons.length !== 1) return null;
  const button = buttons[0];
  return {
    button,
    read() {
      if (!card.isConnected || target() !== card || !card.contains(button) ||
          !button.matches(":hover") || active().length !== 1 || active()[0] !== button) return null;
      const shown = menus();
      if (shown.length !== 1) return null;
      const popup = shown[0];
      const a = button.getBoundingClientRect(), b = popup.getBoundingClientRect();
      if (b.right < a.left || a.right < b.left ||
          Math.min(Math.abs(b.top-a.bottom),Math.abs(a.top-b.bottom)) > 24) return null;
      const links = all(popup, "a[href]").filter(el => text(el) === "详情");
      if (links.length !== 1) return null;
      try {
        const url = new URL(links[0].href);
        if (url.username || url.password || url.protocol !== "https:") return null;
        return url.origin + url.pathname;
      } catch {
        return null;
      }
    }
  };
}
