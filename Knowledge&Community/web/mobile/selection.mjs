// 坐标始终以服务端段落的 Unicode 码点计数。DOM Range 的偏移以 UTF-16 计数。
const cp = (value) => Array.from(value);
const pid = /^p[1-9]\d*$/;
const graphemes = typeof Intl.Segmenter === "function" ? new Intl.Segmenter("zh", { granularity: "grapheme" }) : null;
const expandParagraph = new WeakMap();

// 折叠的首段若命中旧划线，交回阅读器按原有富文本格式展开。
export function setContinuation(node, original, value, expand) {
  const trimmed = original.trimEnd();
  const generated = !trimmed.endsWith(value) && value.startsWith("…") ? 1 : 0;
  node.dataset.synthetic = String(generated);
  node.dataset.origin = String(cp(trimmed).length - cp(value).length + generated);
  expandParagraph.set(node, expand);
}

// 「查看原文」按一个整体选取。只在选区副本上还原网址，服务端始终收到原文和原坐标。
function restoreUrls(fragment) {
  for (const link of fragment.querySelectorAll("a[data-url-text]")) link.textContent = link.dataset.urlText;
  return fragment.textContent;
}

export function originalText(node) {
  return node.querySelector("a[data-url-text]") ? restoreUrls(node.cloneNode(true)) : node.textContent;
}

function endpoint(node, container, offset, atEnd, text) {
  if (!node.contains(container)) return atEnd ? text.length : 0;
  const before = document.createRange();
  before.selectNodeContents(node);
  before.setEnd(container, offset);
  if (!node.querySelector("a[data-url-text]")) return before.toString().length;
  const element = container.nodeType === Node.TEXT_NODE ? container.parentElement : container;
  const link = element.closest("a[data-url-text]");
  if (link) {
    const prefix = document.createRange();
    prefix.selectNodeContents(link);
    prefix.setEnd(container, offset);
    const length = prefix.toString().length;
    if (length === link.textContent.length || (atEnd && length)) before.setEndAfter(link);
    else before.setEndBefore(link);
  }
  return restoreUrls(before.cloneContents()).length;
}

function snap(text, offset, end) {
  if (offset <= 0 || offset >= text.length) return offset;
  if (graphemes) {
    const piece = graphemes.segment(text).containing(offset);
    if (piece && piece.index < offset) return piece.index + (end ? piece.segment.length : 0);
  }
  if (/[\uDC00-\uDFFF]/.test(text[offset])) return offset + (end ? 1 : -1);
  return offset;
}

function geometry(node) {
  const synthetic = Number(node.dataset.synthetic || 0);
  const origin = Number(node.dataset.origin || 0);
  return { origin, synthetic, shift: origin - synthetic };
}

export function capture(prose, blocks, selection = window.getSelection()) {
  if (!prose || !selection?.rangeCount || selection.isCollapsed) return [];
  const range = selection.getRangeAt(0);
  if (!prose.contains(range.commonAncestorContainer)) return [];
  const pieces = [];
  for (const p of prose.querySelectorAll("[data-pid]")) {
    const id = p.dataset.pid;
    if (!pid.test(id) || p.hidden || !range.intersectsNode(p)) continue;
    const text = originalText(p);
    const source = blocks.get(id);
    if (!source) return [];
    const { origin, shift } = geometry(p);
    const a = snap(text, endpoint(p, range.startContainer, range.startOffset, false, text), false);
    const b = snap(text, endpoint(p, range.endContainer, range.endOffset, true, text), true);
    const start = Math.max(origin, cp(text.slice(0, a)).length + shift);
    const end = cp(text.slice(0, b)).length + shift;
    if (end <= start) continue;
    const selected = cp(source).slice(start, end).join("");
    if (selected !== cp(text).slice(start - shift, end - shift).join("")) return [];
    pieces.push({ paragraph_id:id, start, end, selected_text:selected });
  }
  return pieces.some(part => part.selected_text.trim()) ? pieces : [];
}

function paintLeaf(node, base, segments) {
  const chars = cp(node.data);
  const raw = node.parentElement.dataset.urlText;
  const end = base + (raw ? cp(raw).length : chars.length);
  let local = segments.filter(r => r.start < end && r.end > base);
  if (!local.length) return end;
  // 旧划线可能只覆盖部分网址。标记整个链接，后文仍从原始末尾起算。
  const visibleEnd = base + chars.length;
  if (raw) local = local.map(r => ({...r, start:base, end:visibleEnd}));
  const breaks = new Set([base,visibleEnd]);
  for (const {start:a,end:b} of local) {
    breaks.add(Math.max(base,a));
    breaks.add(Math.min(visibleEnd,b));
  }
  const fragment = document.createDocumentFragment();
  let last = base;
  for (const next of [...breaks].sort((a,b) => a-b).slice(1)) {
    const text = chars.slice(last-base,next-base).join("");
    const hits = local.filter(r => r.start <= last && r.end >= next);
    if (!hits.length) fragment.append(text);
    else {
      const span = document.createElement("span");
      span.className = "k-ink";
      const mine = hits.filter(r => !r.public);
      const peers = hits.filter(r => r.public);
      if (mine.length) span.dataset.marks = mine.map(r => r.id).join(" ");
      if (peers.length) span.dataset.public = peers.map(r => r.id).join(" ");
      span.dataset.color = mine.length ? mine[0].color : "public";
      if (mine.length && peers.length) span.dataset.overlap = "public";
      else if (mine.length > 1) span.dataset.overlap = mine[1].color;
      if (!node.parentElement.closest("a")) {
        span.tabIndex = 0;
        span.setAttribute("role","button");
        span.setAttribute("aria-label", text+"，查看 "+mine.length+" 条私人划线，"+peers.length+" 条同事笔记");
      }
      span.textContent = text;
      fragment.append(span);
    }
    last = next;
  }
  node.replaceWith(fragment);
  return end;
}

export function paint(prose, blocks, items) {
  if (!prose) return;
  const byId = new Map();
  for (const item of items) {
    if (item.status !== "resolved" || (item.public && item.mine)) continue;
    for (const segment of item.ranges) {
      const id = segment.paragraph_id;
      if (!byId.has(id)) byId.set(id,[]);
      byId.get(id).push({...segment, id:item.id, color:item.color, public:item.public});
    }
  }
  for (const p of prose.querySelectorAll("[data-pid]")) {
    if (!p.querySelector(".k-ink") && !byId.has(p.dataset.pid)) continue;
    for (const mark of p.querySelectorAll(".k-ink")) mark.replaceWith(...mark.childNodes);
    p.normalize();
    const ranges = byId.get(p.dataset.pid);
    if (!ranges?.length) continue;
    let {origin,shift} = geometry(p);
    const length = cp(originalText(p)).length;
    if (p.hidden || ranges.some(r => r.start < origin || r.end > length + shift)) {
      // 首段在阅读模式可能与标题重复。历史划线落在折叠区域时展开原段。
      p.hidden = false;
      const expand = expandParagraph.get(p);
      if (expand) {
        expand();
        expandParagraph.delete(p);
      } else if (origin || length !== cp(blocks.get(p.dataset.pid)).length) {
        p.textContent = blocks.get(p.dataset.pid);
      }
      delete p.dataset.synthetic;
      delete p.dataset.origin;
      shift = 0;
    }
    const walker = document.createTreeWalker(p,NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    let pos = shift;
    for (const text of nodes) pos = paintLeaf(text,pos,ranges);
  }
}

export function jump(prose,id,signal) {
  if (!prose || !/^[a-f0-9-]{36}$/.test(id)) return false;
  const pieces = [...prose.querySelectorAll('[data-marks~="'+id+'"],[data-public~="'+id+'"]')];
  if (!pieces.length) return false;
  const first = pieces[0], target = first.closest("a") || first;
  let manual = false;
  const center = () => {
    if (manual || !first.isConnected || signal.aborted) return;
    target.focus({preventScroll:true});
    first.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
  };
  for (const type of ["wheel","touchstart","keydown","pointerdown"]) {
    window.addEventListener(type, () => { manual=true; }, {once:true,passive:true,signal});
  }
  center();
  requestAnimationFrame(center);
  for (const piece of pieces) piece.classList.add("k-flash");
  const observer = new ResizeObserver(center);
  observer.observe(prose);
  signal.addEventListener("abort",()=>observer.disconnect(),{once:true});
  setTimeout(()=>{ observer.disconnect(); pieces.forEach(p=>p.classList.remove("k-flash")); },1600);
  return true;
}
