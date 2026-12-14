// 在样式加载前确定主题，避免闪烁。以普通脚本加载（非模块），保证同步执行。
document.documentElement.dataset.theme = new URLSearchParams(location.search).get("theme") || localStorage.getItem("lk.pc.theme") || "light";
