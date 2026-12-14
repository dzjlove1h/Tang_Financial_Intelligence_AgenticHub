config => {
  "use strict";
  // Test only. Share one document with the live reader. Never access resource URLs or payloads.
  const [platform, selector, until] = config;
  const legacy = (__REFERENCE_READER__)(platform === "cls" ? "cls" : "jin");
  const phase = [];
  const first = new Map();
  const rows = [];
  let overflow = 0;
  let closed = false;
  const resource = new PerformanceObserver(list => {
    for (const e of list.getEntries()) {
      if (e.initiatorType !== "xmlhttprequest" && e.initiatorType !== "fetch") continue;
      if (phase.length >= 512) { overflow++; continue; }
      phase.push([Math.round(performance.timeOrigin + e.startTime),
                  Math.round(performance.timeOrigin + e.responseEnd)]);
    }
  });
  resource.observe({type:"resource", buffered:true});
  const root = platform === "cls" ? ".f-l.w-894" : ".jin-flash_list";
  const observe = () => {
    for (const node of document.querySelectorAll(selector)) {
      const clock = platform === "cls" ? node : node.querySelector(".item-time");
      if (!clock || !clock.checkVisibility({opacityProperty:true, visibilityProperty:true}) ||
          clock.closest('[hidden],[inert],[aria-hidden=true]')) continue;
      const text = clock.innerText.trim().slice(0,8);
      if (/^\d\d:\d\d:\d\d$/.test(text) && !first.has(text)) first.set(text,Date.now());
    }
    while (first.size > 512) first.delete(first.keys().next().value);
  };
  const changed = new MutationObserver(records => {
    if (records.some(r => r.target.parentElement?.closest(root) ||
        (r.target.nodeType===1 && r.target.closest(root)) ||
        [...r.addedNodes].some(n => n.nodeType === 1 &&
          (n.matches(root) || n.querySelector(root))))) observe();
  });
  changed.observe(document.documentElement,{childList:true,characterData:true,subtree:true,
     attributes:true,attributeFilter:["class","hidden","aria-hidden"]});
  observe();
  const close = () => {
    if (closed) return;
    closed = true;
    clearInterval(timer);
    legacy.close();
    changed.disconnect();
    resource.disconnect();
    first.clear();
  };
  const timer = setInterval(() => {
    if (Date.now() >= until) { close(); return; }
    for (const batch of legacy.drain().groups) {
      if (batch.stop) { close(); return; }
      for (const row of batch.entries) {
        if (rows.length >= 128) { overflow++; continue; }
        rows.push({row, base:batch.baseline, visible:first.get(row.clock) || null, legacy:batch.seen_ms});
      }
    }
  },60);
  return () => ({rows:rows.splice(0), phase:phase.splice(0), overflow, closed,
                 foreground:document.visibilityState === "visible" && document.hasFocus()});
}
