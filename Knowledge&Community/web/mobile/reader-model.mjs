// 文章阅读模型：把中台 /v2 的 content_blocks 规范化并排成可渲染的结构。
// 不依赖 DOM，便于单独测试。契约见 Data_Platform/docs/008-数据中台API接口手册.md「阅读顺序与样式」。

const text = (value) => (typeof value === "string" ? value : "");
const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const mediaRoute = new RegExp(`^/v2/contents/(${UUID})/versions/([1-9]\\d*)/media/(${UUID})$`, "i");
const PLACEHOLDER = "http://reader.invalid";

export const STYLES = new Set(["body", "heading", "quote", "caption", "list_item", "table_cell", "divider"]);
export const AVAILABILITY = new Set(["ready", "reference_only", "pending", "unavailable"]);
export const COVER_SOURCES = new Set(["original", "share", "video_poster", "gallery", "inline", "archive"]);
export const LAYOUTS = new Set(["original", "reconstructed", "grouped", "text", "empty"]);
export const CONTENT_STATUS = new Set(["ready", "partial", "unavailable", "missing"]);

const positive = (value) => (Number.isSafeInteger(value) && value > 0 ? value : null);
export const count = (value) => (Number.isSafeInteger(value) && value >= 0 ? value : null);

// 只接受中台的相对媒体路径：文章、版本、媒体 ID 都要对上；查询串只允许缩略图参数。
export function mediaUrl(value, { id, version, mediaId, thumbnail = false } = {}) {
  if (typeof value !== "string" || !value.startsWith("/v2/")) return null;
  let url;
  try { url = new URL(value, PLACEHOLDER); } catch { return null; }
  if (url.origin !== PLACEHOLDER || url.hash) return null;
  const match = mediaRoute.exec(url.pathname);
  if (!match) return null;
  if (id && match[1].toLowerCase() !== String(id).toLowerCase()) return null;
  if (version && Number(match[2]) !== Number(version)) return null;
  if (mediaId && match[3].toLowerCase() !== String(mediaId).toLowerCase()) return null;
  if (url.search && !(thumbnail && url.search === "?variant=thumbnail")) return null;
  return url.pathname + url.search;
}

export function safeHref(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  try {
    const url = new URL(value.trim());
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}

export function mediaOf(raw, owner) {
  if (!raw || (raw.type !== "image" && raw.type !== "video")) return null;
  const mediaId = text(raw.media_id);
  const url = raw.availability === "ready" ? mediaUrl(raw.url, { ...owner, mediaId }) : null;
  const thumb = url && raw.type === "image" ? mediaUrl(raw.thumbnail_url, { ...owner, mediaId, thumbnail: true }) : null;
  const posterId = text(raw.poster_media_id);
  const poster = raw.type === "video" && posterId ? mediaUrl(raw.poster_url, { ...owner, mediaId: posterId }) : null;
  // 声称 ready 却没有合规地址的，按不可用处理，不加载外链。
  const availability = url ? "ready" : raw.availability !== "ready" && AVAILABILITY.has(raw.availability) ? raw.availability : "unavailable";
  return {
    type: raw.type, role: text(raw.role), mediaId, availability, url, thumb,
    ...(poster ? { poster } : {}),
    ...(["background", "decoration", "qr", "promotion"].includes(raw.purpose) ? { purpose: raw.purpose } : {}),
    ...(Number.isSafeInteger(raw.display_width) && raw.display_width >= 32 && raw.display_width <= 2048 ? { displayWidth: raw.display_width } : {}),
    ...(raw.purpose === "background" && Number.isSafeInteger(raw.background_chars)
      && raw.background_chars >= 0 && raw.background_chars <= 2000000 ? { backgroundChars: raw.background_chars } : {}),
    mediaType: text(raw.media_type), width: positive(raw.width), height: positive(raw.height), alt: text(raw.alt).trim(),
  };
}

export function coverOf(raw, owner) {
  const media = raw && raw.type === "image" ? mediaOf(raw, owner) : null;
  if (!media || media.availability !== "ready") return null;
  return { ...media, source: COVER_SOURCES.has(raw.source) ? raw.source : "archive", repeated: raw.repeated_in_body === true };
}

function marksOf(raw) {
  if (!Array.isArray(raw)) return [];
  return raw.filter((mark) => Number.isSafeInteger(mark?.start) && Number.isSafeInteger(mark?.end) && mark.end > mark.start && mark.start >= 0)
    .map((mark) => ({ start: mark.start, end: mark.end, bold: mark.bold === true, italic: mark.italic === true,
      highlight: mark.highlight === true, href: safeHref(mark.href) }));
}

export function paragraphOf(raw) {
  let style = STYLES.has(raw.style) ? raw.style : "body";
  const block = { type: "paragraph", id: text(raw.id), style, text: text(raw.text), marks: marksOf(raw.marks) };
  if (style === "heading") block.level = Math.min(positive(raw.level) ?? 1, 6);
  if (style === "list_item") block.ordered = raw.ordered === true;
  if (style === "table_cell") {
    const [table, row, column] = [positive(raw.table), positive(raw.row), positive(raw.column)];
    if (table && row && column) Object.assign(block, { table, row, column, header: raw.header === true });
    else block.style = style = "body";
  }
  if (style !== "divider" && !block.text.trim()) return null;
  if (style === "divider") block.text = "";
  return block;
}

export function blockOf(raw, owner) {
  if (raw?.type === "paragraph") return paragraphOf(raw);
  return mediaOf(raw, owner);
}

// body_text 按行编号（p1、p2…），只在没有可用块时兜底。
export function paragraphsFromBody(bodyText) {
  return text(bodyText).split("\n").map((line, index) => (line.trim()
    ? { type: "paragraph", id: `p${index + 1}`, style: "body", text: line, marks: [] } : null)).filter(Boolean);
}

export const readable = (blocks) => blocks.some((block) => (block.type === "paragraph" ? block.style !== "divider" : true));

// 正文里的明文网址独立于文章的 source_url。保留查询串和锚点，把句末标点留给正文。
const urlPattern = /(?<![\w@/+=.-])https?:\/\/[^\s<>"“”‘’《》【】（），。！？、；：\u200b]+/giu;

function* rawUrls(value) {
  for (const match of value.matchAll(urlPattern)) {
    let raw = match[0].replace(/[.,!?;:']+$/, "");
    for (const [open, close] of [["(", ")"], ["[", "]"]]) {
      if (raw.endsWith(close) && raw.split(close).length > raw.split(open).length) raw = raw.slice(0, -1);
    }
    yield { index: match.index, raw };
  }
}

function* bodyUrls(value) {
  let lastIndex = 0, offset = 0;
  for (const { index, raw } of rawUrls(value)) {
    const href = safeHref(raw);
    if (!href) continue;
    // 正则的 index 是 UTF-16 偏移；与富文本、划线一样按码点给出区间。
    const start = offset + Array.from(value.slice(lastIndex, index)).length;
    const end = start + Array.from(raw).length;
    lastIndex = index + raw.length;
    offset = end;
    yield { start, end, href };
  }
}

// 各平台的标题和列表预览都可能截在网址中间。去掉网址和只包住它的括号，正文仍用完整地址。
const closingBracket = { "（": "）", "(": ")", "【": "】", "[": "]" };
export function stripPostUrls(value) {
  if (!/https?:\//i.test(value)) return value.trim();
  let result = "", cursor = 0;
  for (const { index, raw } of rawUrls(value)) {
    let start = index, end = index + raw.length;
    const close = closingBracket[value[start - 1]];
    if (close && (value[end] === close || end === value.length)) {
      start--;
      if (value[end] === close) end++;
    }
    result += value.slice(cursor, start);
    cursor = end;
  }
  return (result + value.slice(cursor)).replace(/[（(【\[]?https?:\/\/?$/i, "").replace(/[ \t]{2,}/g, " ").trim();
}

// marks 的 start 含、end 不含，按 Unicode 码点（Array.from）切分。
export function markSegments(value, marks = []) {
  const chars = Array.from(text(value));
  if (!chars.length) return [];
  const cuts = new Set([0, chars.length]);
  for (const mark of marks) {
    cuts.add(Math.min(mark.start, chars.length));
    cuts.add(Math.min(mark.end, chars.length));
  }
  const urls = new Map();
  for (const { start, end, href } of bodyUrls(value)) {
    const linked = marks.find(mark => mark.href && mark.start < end && mark.end > start);
    if (linked && (linked.start !== start || linked.end !== end)) continue;
    cuts.add(start);
    cuts.add(end);
    urls.set(start, { end, href: linked?.href || href });
  }
  const points = [...cuts].sort((a, b) => a - b);
  const segments = [];
  for (let index = 0; index < points.length - 1; index++) {
    const [start, end] = [points[index], points[index + 1]];
    if (end <= start) continue;
    const url = urls.get(start);
    if (url) {
      segments.push({ text: chars.slice(start, url.end).join(""), href: url.href, isUrl: true });
      while (points[index + 1] < url.end) index++;
      continue;
    }
    const active = marks.filter((mark) => mark.start <= start && mark.end >= end);
    const segment = {
      text: chars.slice(start, end).join(""),
      bold: active.some((mark) => mark.bold), italic: active.some((mark) => mark.italic),
      highlight: active.some((mark) => mark.highlight), href: active.find((mark) => mark.href)?.href ?? null,
    };
    const last = segments.at(-1);
    if (last && !last.isUrl && last.bold === segment.bold && last.italic === segment.italic && last.highlight === segment.highlight && last.href === segment.href) {
      last.text += segment.text;
    } else segments.push(segment);
  }
  return segments;
}

// 连续的表格单元格按坐标还原成二维表；缺的格子留空。
function tableOf(cells) {
  const rows = Math.max(...cells.map((cell) => cell.row));
  const columns = Math.max(...cells.map((cell) => cell.column));
  const grid = Array.from({ length: rows }, () => Array(columns).fill(null));
  // 同一格可包含多个段落，各自保留划线定位 ID 和段内样式偏移。
  for (const cell of cells) {
    const row = grid[cell.row - 1];
    const index = cell.column - 1;
    const first = row[index];
    if (!first) row[index] = cell;
    else if (first.paragraphs) first.paragraphs.push(cell);
    else row[index] = { ...first, paragraphs: [first, cell] };
  }
  const headRows = [];
  for (const row of grid) {
    if (row.every((cell) => !cell || cell.header) && row.some(Boolean)) headRows.push(row); else break;
  }
  return { kind: "table", table: cells[0].table, head: headRows, body: grid.slice(headRows.length), columns, cells };
}

// 原文顺序：逐块输出，只把相邻的同类段落（表格、列表、引用）合成一组，不改动先后、不按媒体去重。
export function planBlocks(blocks, layout = "original") {
  const textual = layout === "grouped" ? blocks.filter((block) => block.type === "paragraph") : blocks;
  const plan = [];
  for (let index = 0; index < textual.length; index++) {
    const block = textual[index];
    if (block.type !== "paragraph") { plan.push({ kind: "media", block }); continue; }
    const run = (match) => {
      const members = [block];
      while (index + 1 < textual.length && textual[index + 1].type === "paragraph" && match(textual[index + 1])) members.push(textual[++index]);
      return members;
    };
    if (block.style === "table_cell") plan.push(tableOf(run((next) => next.style === "table_cell" && next.table === block.table)));
    else if (block.style === "list_item") plan.push({ kind: "list", ordered: block.ordered, items: run((next) => next.style === "list_item" && next.ordered === block.ordered) });
    else if (block.style === "quote") plan.push({ kind: "quote", items: run((next) => next.style === "quote") });
    else if (block.style === "divider") plan.push({ kind: "divider", block });
    else if (block.style === "heading") plan.push({ kind: "heading", block });
    else if (block.style === "caption") plan.push({ kind: "caption", block });
    else plan.push({ kind: "paragraph", block });
  }
  if (layout === "grouped") {
    const media = blocks.filter((block) => block.type !== "paragraph");
    const images = media.filter((block) => block.type === "image");
    const videos = media.filter((block) => block.type === "video");
    if (images.length) plan.push({ kind: "group", label: "文章配图", items: images });
    if (videos.length) plan.push({ kind: "group", label: "视频", items: videos });
  }
  return plan;
}

// 头图：只用来源指定、且没在正文里出现过的原封面。
export function headImage(article) {
  const cover = article.cover;
  return cover && cover.source === "original" && !cover.repeated && cover.availability === "ready" ? cover : null;
}

// 预计阅读时长只在详情页展示，和信息流中的发布时间分开。
export function readingEstimate(item) {
  return item.readingMinutes > 0 ? `预计阅读 ${item.readingMinutes} 分钟` : "";
}

export function mediaFacts(item) {
  const facts = [];
  if (item.imageCount > 0) facts.push(`${item.imageCount} 图`);
  if (item.videoCount > 0) facts.push(item.videoCount > 1 ? `${item.videoCount} 个视频` : "视频");
  return facts;
}

export const coverLabel = { original: "原封面", share: "分享封面", video_poster: "视频海报", gallery: "图集", inline: "配图", archive: "配图" };
