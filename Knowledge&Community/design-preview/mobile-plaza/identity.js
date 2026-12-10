"use strict";

const brandMark = "marks/tang-sail.svg";
const appearanceKey = "lingkuan.mobile.appearance.v1";
const appearance = { theme: "light" };
try {
  const saved = JSON.parse(localStorage.getItem(appearanceKey) || "{}");
  if (saved.theme === "dark") appearance.theme = "dark";
} catch { /* The choices still work within this tab when storage is unavailable. */ }

const sunPath = "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5";
const moonPath = "M20.4 14.1A8.7 8.7 0 0 1 9.9 3.6a8.6 8.6 0 1 0 10.5 10.5z";
function showAppearance() {
  const dark = appearance.theme === "dark";
  const root = document.documentElement;
  root.dataset.theme = appearance.theme;
  root.style.setProperty("--selected-mark", 'url("' + brandMark + '")');
  document.querySelector('meta[name="theme-color"]').content = getComputedStyle(root).getPropertyValue("--paper").trim();
  const toggle = document.querySelector("#theme-switch");
  const target = dark ? "浅色" : "暗灰";
  toggle.setAttribute("aria-label", "切换为" + target + "主题");
  toggle.title = "切换为" + target + "主题";
  toggle.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="' +
    (dark ? sunPath : moonPath) + '"/></svg><span>' + target + '</span>';
  document.querySelector('link[rel="icon"]').href = brandMark;
}
function changeAppearance(key, value) {
  appearance[key] = value;
  showAppearance();
  try {
    const saved = JSON.parse(localStorage.getItem(appearanceKey) || "{}");
    localStorage.setItem(appearanceKey, JSON.stringify({ ...saved, [key]: value }));
  } catch { /* Optional storage. */ }
}
showAppearance();
