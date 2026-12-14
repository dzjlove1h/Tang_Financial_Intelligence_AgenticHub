export const platforms = new Map([
  ["wechat", "微信公众号"],
  ["x", "X"],
  ["xiaohongshu", "小红书"],
  ["douyin", "抖音"],
]);

export class ApiError extends Error {
  constructor(status, { requestId, retryAfter, kind, code, detail } = {}) {
    super(`Content request failed (${status || kind})`);
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.requestId = requestId;
    this.retryAfter = retryAfter;
    this.kind = kind;
    this.retryable = status === 0 || [500, 502, 503, 504].includes(status);
  }
}

export function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(signal.reason);
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", cancel);
      resolve();
    }, ms);
    function cancel() {
      clearTimeout(timer);
      reject(signal.reason);
    }
    signal?.addEventListener("abort", cancel, { once: true });
  });
}

function text(value) {
  return typeof value === "string" ? value : "";
}

const shanghaiDate = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
});

export function isDateOnly(value) {
  return /^\d{4}-\d{2}-\d{2}$/.test(value);
}

function articleDisplayTime(item) {
  const timestamp = [item.display_time, item.published_at, item.collected_at]
    .map(text).find((value) => Number.isFinite(Date.parse(value)));
  if (!timestamp || isDateOnly(timestamp)) return timestamp || "";

  const date = new Date(timestamp);
  if (date.getTime() !== Date.parse(text(item.published_at))) return timestamp;
  // Older WeChat exports stored date-only publications as midnight in UTC+8.
  const legacyWeChatDate = item.platform === "wechat" && item.published_precision == null
    && date.toISOString().endsWith("T16:00:00.000Z");
  return item.published_precision === "day" || legacyWeChatDate ? shanghaiDate.format(date) : timestamp;
}

function metadata(item) {
  const details = {
    id: item.id,
    title: text(item.title) || "未命名文章",
    platform: text(item.platform),
    author: text(item.author_name),
    displayTime: articleDisplayTime(item),
  };
  if (Number.isSafeInteger(item.version) && item.version > 0) details.version = item.version;
  if (typeof item.summary_status === "string") details.summaryStatus = item.summary_status;
  if (item.listen?.mode) details.listen = item.listen;
  return details;
}

// 原文链接只使用中台提供的地址，保留签名参数与锚点。旧公众号文章统一走 HTTPS。
export function originalUrl(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  try {
    const url = new URL(value);
    if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) return null;
    if (url.hostname === "mp.weixin.qq.com" && !url.port) url.protocol = "https:";
    return url.href;
  } catch { return null; }
}

function imageUrls(article) {
  if (!Array.isArray(article.images)) return [];
  const namespace = `/v1/contents/${encodeURIComponent(article.id)}/images/`;
  return article.images.filter((image) => (
    typeof image?.id === "string" && /^[a-f0-9-]{36}$/i.test(image.id) && image.url === namespace + image.id
  )).map((image) => image.url);
}

export function createContentsClient({ onUnauthorized, timeoutMs = 8000, retryDelayMs = 450,
  fetcher = globalThis.fetch, log = (event) => console.debug("中台内容请求", event) }) {
  async function attempt(path, { endpoint, signal, method = "GET", body, audio = false, stream = false }) {
    if (signal?.aborted) throw signal.reason;
    const request = new AbortController();
    const cancel = () => request.abort(signal.reason);
    signal?.addEventListener("abort", cancel, { once: true });
    const timer = setTimeout(() => request.abort(), audio ? Math.max(timeoutMs, 60000) : timeoutMs);
    const started = performance.now();
    let status = 0;
    let requestId;
    let keepAbort = false;
    try {
      const headers = { Accept: stream ? "application/x-ndjson" : audio ? "audio/*" : "application/json" };
      if (body !== undefined) headers["Content-Type"] = "application/json";
      const response = await fetcher(path, {
        method, headers, body: body === undefined ? undefined : JSON.stringify(body),
        cache: "no-store",
        redirect: "error",
        signal: request.signal,
      });
      if (signal?.aborted) throw signal.reason;
      status = response.status;
      requestId = response.headers.get("X-Request-ID");
      if (!response.ok) {
        if (status === 401) onUnauthorized?.({ path });
        // 读取错误码：区分“接口不存在”和“内容不存在或不可见”。
        const problem = /json/i.test(response.headers.get("Content-Type") || "") ? await response.json().catch(() => null) : null;
        throw new ApiError(status, { requestId, retryAfter: response.headers.get("Retry-After"),
          code: typeof problem?.code === "string" ? problem.code : undefined,
          detail: typeof problem?.detail === "string" ? problem.detail : undefined });
      }
      if (stream) {
        if (response.body && /^application\/x-ndjson\b/i.test(response.headers.get("Content-Type") || "")) {
          keepAbort = true;
          return response.body;
        }
        void response.body?.cancel().catch(() => {});
        throw new ApiError(status, { requestId, kind: "invalid_response" });
      }
      return audio ? await response.blob() : await response.json();
    } catch (error) {
      if (error instanceof ApiError) throw error;
      if (signal?.aborted) throw signal.reason;
      if (error instanceof SyntaxError) throw new ApiError(status, { requestId, kind: "invalid_response" });
      throw new ApiError(0, { requestId, kind: request.signal.aborted ? "timeout" : "network" });
    } finally {
      clearTimeout(timer);
      if (!keepAbort) signal?.removeEventListener("abort", cancel);
      if (!signal?.aborted || status === 401) {
        log({ endpoint, status, requestId, elapsedMs: Math.round(performance.now() - started) });
      }
    }
  }

  async function get(path, { retry = true, ...options }) {
    try {
      return await attempt(path, options);
    } catch (error) {
      if (!retry || !error.retryable || options.signal?.aborted) throw error;
      await wait(retryDelayMs, options.signal);
      return attempt(path, options);
    }
  }

  return {
    async list({ platform, cursor, signal, retry, listen = false } = {}) {
      const endpoint = "/v1/contents";
      const params = new URLSearchParams({ limit: "20" });
      if (platform) params.set("platform", platform);
      if (cursor) params.set("cursor", cursor);
      if (listen) params.set("listen", "true");
      const page = await get(`${endpoint}?${params}`, { endpoint, signal, retry });
      if (!Array.isArray(page?.items)) throw new ApiError(200, { kind: "invalid_response" });
      return {
        items: page.items.filter((item) => typeof item?.id === "string" && item.id).map((item) => ({
          ...metadata(item), preview: text(item.body_preview),
        })),
        nextCursor: text(page.next_cursor) || null,
      };
    },
    async article(id, { signal, version } = {}) {
      const endpoint = version ? "/v1/contents/{content_id}/versions/{version}" : "/v1/contents/{content_id}";
      const path = `/v1/contents/${encodeURIComponent(id)}${version ? `/versions/${version}` : ""}`;
      const article = await get(path, { endpoint, signal });
      if (!article || article.id !== id) throw new ApiError(200, { kind: "invalid_response" });
      return {
        ...metadata(article),
          paragraphIds: Array.isArray(article.paragraphs)
            ? article.paragraphs.filter((p) => text(p?.text).trim()).map((p) => text(p.id)) : [],
          paragraphs: Array.isArray(article.paragraphs)
          ? article.paragraphs.map((paragraph) => text(paragraph?.text)).filter((value) => value.trim())
          : [],
        sourceUrl: originalUrl(article.source_url),
        images: imageUrls(article),
        hasUnavailableImages: article.has_unavailable_images === true,
      };
    },
    request(path, { method = "GET", ...options } = {}) {
      const requestOptions = { endpoint: options.endpoint || path, ...options, method };
      return method === "GET" ? get(path, requestOptions) : attempt(path, requestOptions);
    },
  };
}
