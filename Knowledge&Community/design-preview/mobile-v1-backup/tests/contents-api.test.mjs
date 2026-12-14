import assert from "node:assert/strict";
import test from "node:test";
import { createContentsClient } from "../../web/mobile/contents-api.mjs";

const id = "00000000-0000-0000-0000-000000000001";
const imageId = "00000000-0000-0000-0000-000000000002";
const quiet = () => {};

test("maps list metadata and fetches details on demand", async () => {
  const requests = [];
  const logs = [];
  const client = createContentsClient({ log: (event) => logs.push(event),
    fetcher: async (path, options) => {
      requests.push(path);
      assert.equal(options.headers.Authorization, undefined);
      return Response.json(path.includes("?") ? {
        items: [{ id, title: "标题", platform: "x", author_name: null,
          display_time: "2026-12-10T08:00:00+08:00", body_preview: null }], next_cursor: id,
      } : {
        id, title: "标题", paragraphs: [{ id: "p1", text: "正文" }], source_url: "https://example.org/story",
        images: [{ id: imageId, url: `/v1/contents/${id}/images/${imageId}` },
          { id: imageId, url: "https://example.org/untrusted.gif" }],
      }, { headers: { "X-Request-ID": "req-01" } });
    },
  });

  const first = await client.list();
  assert.deepEqual(requests, ["/v1/contents?limit=20"]);
  assert.equal(first.items[0].preview, "");
  assert.equal(first.items[0].displayTime, "2026-12-10T08:00:00+08:00");
  assert.equal(first.nextCursor, id);
  await client.list({ platform: "wechat", cursor: id });
  assert.equal(requests[1], `/v1/contents?limit=20&platform=wechat&cursor=${id}`);
  const article = await client.article(id);
  assert.equal(requests[2], `/v1/contents/${id}`);
  assert.deepEqual(article.paragraphs, ["正文"]);
  assert.equal(article.sourceUrl, "https://example.org/story");
  assert.deepEqual(article.images, [`/v1/contents/${id}/images/${imageId}`]);
  assert.equal(logs[2].requestId, "req-01");
  assert.equal(logs[2].endpoint, "/v1/contents/{content_id}");
  assert.doesNotMatch(JSON.stringify(logs), /正文/);
});

test("rejects unsafe original URL and reports an unavailable article", async () => {
  const responses = [Response.json({ id, source_url: "javascript:alert(1)", paragraphs: [] }),
    Response.json({ code: "not_found" }, { status: 404, headers: { "X-Request-ID": "req-404" } })];
  const client = createContentsClient({ log: quiet, fetcher: async () => responses.shift() });
  assert.equal((await client.article(id)).sourceUrl, null);
  await assert.rejects(client.article(id), (error) => error.status === 404 && error.requestId === "req-404");
});

test("05 times out, retries once and drops explicitly cancelled requests", async () => {
  let attempts = 0;
  const client = createContentsClient({ timeoutMs: 18, retryDelayMs: 1, log: quiet,
    fetcher: async (_, { signal }) => {
      attempts++;
      return new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason), { once: true }));
    },
  });
  await assert.rejects(client.list(), (error) => error.kind === "timeout");
  assert.equal(attempts, 2);
  const request = new AbortController();
  const cancelled = client.list({ signal: request.signal });
  request.abort();
  await assert.rejects(cancelled, (error) => error.name === "AbortError");
  assert.equal(attempts, 3);
});
