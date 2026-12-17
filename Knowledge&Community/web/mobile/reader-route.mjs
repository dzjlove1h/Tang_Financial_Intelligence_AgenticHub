// Only transfer a validated public route between sites with the same identity mode.
export function unifiedReader(origin, hash, live) {
  if (!live) return null;
  const target = new Map([
    ["http://127.0.0.1:4173", "http://127.0.0.1:4186"],
    ["http://127.0.0.1:4183", "http://127.0.0.1:4186"],
    ["http://127.0.0.1:4184", "http://127.0.0.1:4186"],
    ["http://localhost:4180", "http://localhost:4187"],
    ["http://localhost:4185", "http://localhost:4187"],
  ]).get(origin);
  if (!target) return null;
  const allowed = /^#\/a\/[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}(?:\/v\/[1-9]\d{0,8})?$/i.test(hash) ||
    ["#/", "#/me", "#/flash-news", "#/plaza"].includes(hash);
  return target + "/" + (allowed ? hash : "");
}
