// 数据层：复用 contents-api.mjs 与 listen-api.mjs。
import { ApiError, createContentsClient, originalUrl } from "./contents-api.mjs";
import { createListenApi } from "./listen-api.mjs";
import { CONTENT_STATUS, LAYOUTS, blockOf, count, coverOf, paragraphsFromBody, readable } from "./reader-model.mjs";

export const client = createContentsClient({ onUnauthorized: () => {} });
export const listenApi = createListenApi(client);

const text = (value) => (typeof value === "string" ? value : "");
const shanghai = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit" });

// 展示时间沿用发布时间的精度：只精确到日、月或年的，不显示时分。
function timeOf(raw) {
  const time = [raw.published_at, raw.display_time, raw.collected_at].map(text).find((value) => Number.isFinite(Date.parse(value))) || "";
  // 旧列表可能只返回 display_time。明确缺失发布时间或只知道采集时间时，不推算发布时长。
  const fromPublished = time && (Date.parse(time) === Date.parse(text(raw.published_at))
    || (raw.published_at === undefined && Date.parse(time) !== Date.parse(text(raw.collected_at))));
  const precision = fromPublished && ["year", "month", "day"].includes(raw.published_precision) ? raw.published_precision : null;
  const legacyDay = fromPublished && raw.platform === "wechat" && raw.published_precision == null
    && new Date(time).toISOString().endsWith("T16:00:00.000Z");
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(time) || Boolean(precision) || legacyDay;
  return {
    displayTime: dateOnly && time.includes("T") ? shanghai.format(new Date(time)) : time,
    publishedAt: fromPublished && !dateOnly ? time : "",
    dateOnly, precision: precision || (dateOnly ? "day" : null),
  };
}

// 信息流和详情共用的封面与媒体统计。旧部署没有这些字段时为 null，界面不展示。
function factsOf(raw) {
  const owner = { id: raw.id, version: raw.version };
  return {
    cover: coverOf(raw.cover, owner),
    bodyChars: count(raw.body_chars),
    readingMinutes: count(raw.reading_minutes),
    imageCount: count(raw.image_count),
    videoCount: count(raw.video_count),
    readyMediaCount: count(raw.ready_media_count),
    contentStatus: CONTENT_STATUS.has(raw.content_status) ? raw.content_status : null,
  };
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
    ...(raw.analysis_preview?.origin === "simulation" && {analysisPreview:raw.analysis_preview}),
    sourceUrl: originalUrl(raw.source_url) || "",
    ...factsOf(raw),
    canReference: raw.can_reference === true,
    referenceSourceId: text(raw.reference_source_id) || null,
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

// ── 文章详情：/v2 的 content_blocks 按原顺序给出段落、图片、视频 ──
function fromV2(raw) {
  const owner = { id: raw.id, version: raw.version };
  const layout = LAYOUTS.has(raw.layout_source) ? raw.layout_source : "original";
  const preview = raw.platform === "wechat" && Number.isSafeInteger(raw.source_preview?.visible_chars)
    && raw.source_preview.visible_chars >= 0 ? raw.source_preview : null;
  let blocks = (Array.isArray(raw.content_blocks) ? raw.content_blocks : []).map((block) => blockOf(block, owner)).filter(Boolean);
  // 只有确实没有可用块时才退到 body_text。
  const fallback = !readable(blocks) && Boolean(text(raw.body_text).trim());
  if (fallback) blocks = paragraphsFromBody(raw.body_text);
  return {
    via: "v2", id: raw.id, version: raw.version, platform: text(raw.platform), title: text(raw.title),
    author: text(raw.author_name), sourceUrl: originalUrl(raw.source_url) || "", bodyText: text(raw.body_text),
    layout: fallback ? "text" : layout, ...timeOf(raw), ...factsOf(raw), blocks,
    ...(preview ? {
      previewChars: preview.visible_chars, continued: count(preview.retained_chars) > 0,
      reconstructedSlots: layout === "reconstructed" && !fallback ? count(preview.reconstructed_slots) : 0,
      unplacedSlots: count(preview.unplaced_slots),
    } : {}),
  };
}

// 旧部署没有 /v2 时，把 v1 详情转成同一结构：配图位置未知，按 grouped 放在文末。
function fromV1(article) {
  const blocks = article.paragraphs.map((paragraph, index) => ({ type: "paragraph", id: article.paragraphIds?.[index] || (globalThis.privateReader ? "" : `p${index + 1}`), style: "body", text: paragraph, marks: [] }));
  for (const url of article.images) blocks.push({ type: "image", availability: "ready", url, mediaId: "", role: "image" });
  if (article.hasUnavailableImages) blocks.push({ type: "image", availability: "pending", url: null, mediaId: "", role: "image" });
  if (/douyin\.com\/video\//.test(article.sourceUrl || "")) blocks.unshift({ type: "video", availability: "reference_only", url: null, mediaId: "", role: "player" });
  return { via: "v1", ...article, sourceUrl: article.sourceUrl || "", bodyText: article.paragraphs.join("\n"),
    layout: "grouped", cover: null, contentStatus: null,
    dateOnly: /^\d{4}-\d{2}-\d{2}$/.test(article.displayTime || ""), blocks };
}

// 只有确认部署里没有 /v2 路由（框架的 Not Found、405、501）才读 v1；内容不存在、无权查看、版本不存在都直接报错。
export function v2Missing(error) {
  if ([405, 501].includes(error?.status)) return true;
  return error?.status === 404 && (error.detail === "Not Found" || (!error.detail && error.code === "not_found"));
}

export async function readArticle(id, { version, signal } = {}) {
  const path = `/v2/contents/${encodeURIComponent(id)}${version ? `/versions/${version}` : ""}`;
  try {
    const raw = await client.request(path, { endpoint: version ? "/v2/contents/{content_id}/versions/{version}" : "/v2/contents/{content_id}", signal });
    if (raw?.id !== id) throw new ApiError(200, { kind: "invalid_response" });
    return fromV2(raw);
  } catch (error) {
    if (signal?.aborted || !v2Missing(error)) throw error;
  }
  return fromV1(await client.article(id, { signal, version }));
}

// 列表只提供授权标记。打开抽屉后重新读取该版本的正式摘要或模拟修订。
export { ApiError };
