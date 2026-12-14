// 数据层：复用现有 /mobile/contents-api.mjs 与 listen-api.mjs。
import { ApiError, createContentsClient } from "/mobile/contents-api.mjs";
import { createListenApi } from "/mobile/listen-api.mjs";

export const client = createContentsClient({ onUnauthorized: () => {} });
export const listenApi = createListenApi(client);

const text = (value) => (typeof value === "string" ? value : "");
const shanghai = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit" });

function timeOf(raw) {
  const time = [raw.display_time, raw.published_at, raw.collected_at].map(text).find((value) => Number.isFinite(Date.parse(value))) || "";
  const legacyDay = raw.platform === "wechat" && raw.published_precision == null && time.endsWith("T16:00:00Z");
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(time) || raw.published_precision === "day" || legacyDay;
  return { displayTime: dateOnly && time.includes("T") ? shanghai.format(new Date(time)) : time, dateOnly };
}

function mapItem(raw) {
  return {
    id: raw.id,
    version: Number.isSafeInteger(raw.version) && raw.version > 0 ? raw.version : undefined,
    platform: text(raw.platform),
    title: text(raw.title),
    author: text(raw.author_name),
    ...timeOf(raw),
    preview: text(raw.body_preview),
    sourceUrl: text(raw.source_url),
    ...(raw.listen?.mode && { listen: raw.listen }),
  };
}

export async function listContents({ platform, cursor, signal }) {
  const params = new URLSearchParams({ limit: "20" });
  if (platform) params.set("platform", platform);
  if (cursor) params.set("cursor", cursor);
  const page = await client.request(`/v1/contents?${params}`, { endpoint: "/v1/contents", signal });
  if (!Array.isArray(page?.items)) throw new ApiError(200, { kind: "invalid_response" });
  return { items: page.items.filter((item) => item?.id).map(mapItem), nextCursor: text(page.next_cursor) || null };
}

// ── 文章详情：优先 /v2（content_blocks：段落 / 图片 / 视频，含媒体可用状态）──
const mediaPath = /^\/v2\/contents\/[0-9a-f-]{36}\/versions\/[1-9]\d*\/media\/[0-9a-f-]{36}$/i;

function blockOf(raw) {
  if (raw?.type === "paragraph") return text(raw.text).trim() ? { type: "paragraph", text: text(raw.text) } : null;
  if (raw?.type === "image" || raw?.type === "video") {
    const ready = raw.availability === "ready" && mediaPath.test(text(raw.url));
    return { type: raw.type, availability: ready ? "ready" : text(raw.availability) || "unavailable",
      url: ready ? raw.url : null, mediaType: text(raw.media_type) };
  }
  return null;
}

function fromV2(raw) {
  const blocks = (Array.isArray(raw.content_blocks) ? raw.content_blocks : []).map(blockOf).filter(Boolean);
  if (!blocks.length && text(raw.body_text).trim()) {
    for (const line of raw.body_text.split(/\n+/)) if (line.trim()) blocks.push({ type: "paragraph", text: line });
  }
  return {
    via: "v2", id: raw.id, version: raw.version, platform: text(raw.platform), title: text(raw.title),
    author: text(raw.author_name), sourceUrl: text(raw.source_url), bodyText: text(raw.body_text), ...timeOf(raw), blocks,
  };
}

// v2 暂不可用时（例如运行中的 API 尚未部署新接口），把 v1 详情转成同一结构兜底。
function fromV1(article) {
  const blocks = article.paragraphs.map((paragraph) => ({ type: "paragraph", text: paragraph }));
  for (const url of article.images) blocks.push({ type: "image", availability: "ready", url });
  if (article.hasUnavailableImages) blocks.push({ type: "image", availability: "pending", url: null });
  if (/douyin\.com\/video\//.test(article.sourceUrl || "")) blocks.unshift({ type: "video", availability: "reference_only", url: null });
  return { via: "v1", ...article, sourceUrl: article.sourceUrl || "", bodyText: article.paragraphs.join("\n"),
    dateOnly: /^\d{4}-\d{2}-\d{2}$/.test(article.displayTime || ""), blocks };
}

export async function readArticle(id, signal) {
  try {
    const raw = await client.request(`/v2/contents/${encodeURIComponent(id)}`, { endpoint: "/v2/contents/{content_id}", signal, retry: false });
    if (raw?.id === id) return fromV2(raw);
  } catch (error) {
    if (signal?.aborted || ![404, 405, 501].includes(error.status)) throw error;
  }
  return fromV1(await client.article(id, { signal }));
}

// AI 摘要不存储、不读取：点击时现场生成（summary-live.mjs），不再调用 /processing。
export { ApiError };
