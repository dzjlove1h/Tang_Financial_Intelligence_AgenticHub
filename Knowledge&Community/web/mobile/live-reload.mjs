const stateKey = "tang.mobile.dev-reload";
const pendingStyles = new Map();

function updateStyle(path) {
  const current = Array.from(document.querySelectorAll('link[rel="stylesheet"]')).find((link) => (
    new URL(link.href).pathname === path && !link.hasAttribute("data-mobile-pending")
  ));
  if (!current) return;

  pendingStyles.get(path)?.remove();
  const next = current.cloneNode();
  const href = new URL(current.href);
  href.searchParams.set("updated", Date.now());
  next.href = href;
  next.setAttribute("data-mobile-pending", "");
  next.addEventListener("load", () => {
    if (pendingStyles.get(path) !== next) return;
    current.remove();
    next.removeAttribute("data-mobile-pending");
    pendingStyles.delete(path);
  }, { once: true });
  next.addEventListener("error", () => {
    if (pendingStyles.get(path) === next) pendingStyles.delete(path);
    next.remove();
  }, { once: true });
  pendingStyles.set(path, next);
  current.after(next);
}

export function connectLiveReload(captureState) {
  const events = new EventSource("/__mobile_reload");
  let state;
  try {
    const stored = sessionStorage.getItem(stateKey);
    sessionStorage.removeItem(stateKey);
    if (stored) state = JSON.parse(stored);
  } catch { /* Updates still work without session storage. */ }

  events.onmessage = ({ data }) => {
    const update = JSON.parse(data);
    if (update.reload) {
      try { sessionStorage.setItem(stateKey, JSON.stringify(captureState())); }
      catch { /* Reload the page even if the reading position cannot be saved. */ }
      events.close();
      location.reload();
    } else {
      update.styles.forEach(updateStyle);
    }
  };
  return state;
}
