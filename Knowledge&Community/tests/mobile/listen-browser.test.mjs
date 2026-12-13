import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { after, before, test } from "node:test";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";

const require = createRequire(import.meta.url);
const { chromium, devices } = require(process.env.MOBILE_PLAYWRIGHT || "playwright");

const uuid = (number) => `00000000-0000-0000-0000-${String(number).padStart(12, "0")}`;
const catalog = { id: "qwen3-tts", enabled: true, default_voice: "Serena", voices: [
  { id: "Vivian", label: "明亮女声" }, { id: "Serena", label: "温柔女声" }, { id: "Uncle_Fu", label: "成熟男声" }, { id: "Dylan", label: "青年男声" },
] };
const items = [
  { id: uuid(1), version: 1, title: "原文 A", platform: "wechat", author_name: "验收编辑部", display_time: "2026-12-10T01:00:00Z", body_preview: "正文" },
  { id: uuid(2), version: 1, title: "原文 B", platform: "wechat", author_name: "验收编辑部", display_time: "2026-12-10T00:30:00Z", body_preview: "正文" },
  { id: uuid(3), version: 1, title: "只有视频", platform: "douyin", author_name: "某博主", display_time: "2026-12-10T00:10:00Z",
    source_url: "https://www.douyin.com/video/3" },
];

// 0.5 秒 24kHz 单声道 PCM（s16le），base64。
function pcm(seconds = 0.5) {
  const samples = Math.round(24000 * seconds);
  const buffer = Buffer.alloc(samples * 2);
  for (let index = 0; index < samples; index++) buffer.writeInt16LE(Math.round(Math.sin(index * 0.0576) * 3000), index * 2);
  return buffer.toString("base64");
}
const audio = (seconds) => `${JSON.stringify({ type: "audio", audio_base64: pcm(seconds), sample_rate: 24000 })}\n`;
const ndjson = (events) => `${events.map((event) => JSON.stringify(event)).join("\n")}\n`;

// 模拟中台语音接口：首段音频发出后保持连接，由测试决定何时结束。
const speech = { submits: [], streams: new Map(), next: 1 };
let upstream;
let server;
let base;
let browser;

before(async () => {
  upstream = createServer(async (request, response) => {
    const url = new URL(request.url, "http://upstream");
    if (url.pathname === "/v1/speech/models/qwen3-tts") {
      response.writeHead(200, { "Content-Type": "application/json" });
      return response.end(JSON.stringify(catalog));
    }
    if (request.method === "POST" && /\/speech$/.test(url.pathname)) {
      const chunks = [];
      for await (const chunk of request) chunks.push(chunk);
      const job = uuid(900 + speech.next++);
      speech.submits.push({ path: url.pathname, body: JSON.parse(Buffer.concat(chunks).toString()), job });
      response.writeHead(202, { "Content-Type": "application/json" });
      return response.end(JSON.stringify({ job_id: job, status: "queued" }));
    }
    const stream = /\/speech\/jobs\/([0-9a-f-]{36})\/stream$/.exec(url.pathname);
    if (stream) {
      response.writeHead(200, { "Content-Type": "application/x-ndjson", "X-Accel-Buffering": "no" });
      response.write(audio(0.5));
      let finish;
      const done = new Promise((resolve) => { finish = resolve; });
      speech.streams.set(stream[1], { finish, closed: false });
      response.once("close", () => { speech.streams.get(stream[1]).closed = true; finish(); });
      await done;
      if (!response.destroyed) response.end(audio(1) + ndjson([{ type: "completed" }]));
      return;
    }
    response.writeHead(404, { "Content-Type": "application/json" });
    response.end('{"code":"not_found"}');
  }).listen(0, "127.0.0.1");
  await once(upstream, "listening");
  server = createMobileServer({ upstream: `http://127.0.0.1:${upstream.address().port}`, previewToken: "member" }).listen(0, "127.0.0.1");
  await once(server, "listening");
  base = `http://127.0.0.1:${server.address().port}`;
  browser = await chromium.launch({ args: ["--no-proxy-server", "--autoplay-policy=no-user-gesture-required"] });
});

after(async () => {
  for (const stream of speech.streams.values()) stream.finish();
  await browser?.close();
  server?.closeAllConnections();
  server?.close();
  upstream?.closeAllConnections();
  upstream?.close();
});

async function open(t, { summary, tts } = {}) {
  speech.submits.length = 0;
  const context = await browser.newContext(devices["Pixel 7"]);
  t.after(() => context.close());
  const bridge = [];
  await context.route("**/v1/contents**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/v1/contents") return route.fulfill({ json: { items, next_cursor: null } });
    const id = /^\/v1\/contents\/([0-9a-f-]{36})$/.exec(path)?.[1];
    if (id) return route.fulfill({ json: { ...items.find((entry) => entry.id === id), paragraphs: [{ text: "可朗读的正文。" }] } });
    return route.fallback();
  });
  await context.route("**/v2/contents/**", (route) => {
    const id = /^\/v2\/contents\/([0-9a-f-]{36})$/.exec(new URL(route.request().url()).pathname)?.[1];
    if (id !== uuid(3)) return route.fulfill({ status: 404, json: { code: "not_found" } });
    return route.fulfill({ json: { ...items[2], body_text: "", content_blocks: [{ type: "video", availability: "reference_only" }] } });
  });
  await context.route("**/bridge/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    bridge.push([path, route.request().postDataJSON()]);
    if (path === "/bridge/summary/stream") return summary ? summary(route) : route.fulfill({ status: 503, json: { code: "deepseek_not_configured" } });
    return tts ? tts(route) : route.fulfill({ contentType: "application/x-ndjson", body: audio(1) + ndjson([{ type: "completed" }]) });
  });
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  t.after(() => assert.deepEqual(errors, []));
  return { page, bridge };
}

async function openArticle(page, item) {
  await page.goto(`${base}/#/a/${item.id}`);
  await page.locator("#page-article .article h1", { hasText: item.title }).waitFor();
}

const player = (page) => page.locator("#player-sheet");
const playLabel = (page) => player(page).locator(".controls .play").getAttribute("aria-label");

test("10 article listening starts on the first streamed chunk and keeps a mini player after collapsing", async (t) => {
  const { page } = await open(t);
  await openArticle(page, items[0]);
  await page.getByRole("button", { name: "听这篇文章" }).click();
  await player(page).getByText("正在生成语音").waitFor();
  await page.waitForFunction(() => document.querySelector("#player-sheet .controls .play").getAttribute("aria-label") === "暂停");
  assert.equal(speech.submits.length, 1);
  assert.deepEqual(speech.submits[0].body, { text_source: "article", format: "with_intro", voice: "Serena", language: "zh-CN" });
  assert.equal(speech.submits[0].path, `/v1/contents/${items[0].id}/versions/1/speech`);
  const stream = speech.streams.get(speech.submits[0].job);
  assert.equal(stream.closed, false, "playback began while the stream is still open");
  assert.match(await player(page).locator(".clock").innerText(), /合成中/);

  stream.finish();
  await page.waitForFunction(() => /00:01$/.test(document.querySelector("#player-sheet .clock").innerText.replace(/\s+/g, "")));
  await player(page).getByRole("button", { name: "收起播放器" }).click();
  const mini = page.locator("#mini");
  await mini.waitFor();
  assert.match(await mini.innerText(), /原文 A/);
  await page.getByRole("button", { name: "返回" }).click();
  await page.locator("#feed .item.playing", { hasText: "原文 A" }).waitFor();
  await mini.getByRole("button", { name: "停止并关闭" }).click();
  await page.waitForFunction(() => document.querySelector("#mini").hidden);
});

test("11 switching voices interrupts the running job and the speed choice persists", async (t) => {
  const { page } = await open(t);
  await openArticle(page, items[1]);
  await page.getByRole("button", { name: "听这篇文章" }).click();
  await page.waitForFunction(() => document.querySelector("#player-sheet .controls .play").getAttribute("aria-label") === "暂停");
  const first = speech.submits[0];
  await player(page).locator(".voice", { hasText: "Dylan" }).click();
  await page.locator("#toast", { hasText: "已切换为 Dylan" }).waitFor();
  await page.waitForFunction(() => document.querySelector("#player-sheet .controls .play").getAttribute("aria-label") === "暂停");
  assert.equal(speech.submits.length, 2);
  assert.deepEqual(speech.submits[1].body, { text_source: "article", format: "with_intro", voice: "Dylan", language: "zh-CN",
    interrupt_job_id: first.job });
  for (let index = 0; index < 60 && !speech.streams.get(first.job).closed; index++) await new Promise((resolve) => setTimeout(resolve, 50));
  assert.equal(speech.streams.get(first.job).closed, true, "the old stream is dropped");

  await player(page).getByRole("button", { name: "1.5×" }).click();
  assert.equal(await player(page).getByRole("button", { name: "1.5×" }).getAttribute("aria-pressed"), "true");
  assert.equal(await page.evaluate(() => localStorage.getItem("lingkuan.mobile.listen-rate.v2")), "1.5");
  assert.equal(speech.submits.length, 2, "changing speed does not resynthesize");
  await page.reload();
  await page.getByRole("button", { name: "听这篇文章" }).click();
  assert.equal(await player(page).getByRole("button", { name: "1.5×" }).getAttribute("aria-pressed"), "true");
  for (const stream of speech.streams.values()) stream.finish();
});

test("12 listening to the AI summary shows it first, then speaks it, and collapsing returns to the summary", async (t) => {
  let release;
  const text = "## 一句话\n美股或将调整。\n## 关键信息\n- 市值为 GDP 的 2.3 倍\n";
  const { page, bridge } = await open(t, {
    async summary(route) {
      await new Promise((resolve) => { release = resolve; });
      return route.fulfill({ contentType: "application/x-ndjson", body: ndjson([
        { type: "stage", stage: "writing" }, { type: "delta", text: text.slice(0, 20) }, { type: "delta", text: text.slice(20) },
        { type: "done", template: "finance-zh-stream-v1" }]) });
    },
  });
  await openArticle(page, items[0]);
  await page.locator(".ai-entry").click();
  const sheet = page.locator("#summary-sheet");
  await sheet.locator(".gen").waitFor();
  release();
  await sheet.getByRole("button", { name: "听摘要" }).click();
  await player(page).locator(".p-summary .sum-lead", { hasText: "美股或将调整。" }).waitFor();
  assert.equal(await player(page).getByRole("button", { name: "AI 摘要" }).getAttribute("aria-pressed"), "true");
  await page.waitForFunction(() => document.querySelector("#player-sheet .controls .play").getAttribute("aria-label") === "暂停");
  assert.deepEqual(bridge.map(([path]) => path), ["/bridge/summary/stream", "/bridge/tts/stream"], "the summary is generated once and spoken after it is shown");
  const [, spoken] = bridge[1];
  assert.equal(spoken.voice, "Serena");
  assert.equal(spoken.interrupt, true);
  assert.equal(spoken.text, "以下是验收编辑部的《原文 A》的 AI 摘要。\n美股或将调整。\n关键信息。第一，市值为 GDP 的 2.3 倍。");
  assert.equal(speech.submits.length, 0, "the stored-summary speech API is not used");

  await player(page).getByRole("button", { name: "收起播放器" }).click();
  await sheet.locator(".sum-lead", { hasText: "美股或将调整。" }).waitFor();
  assert.equal(await sheet.evaluate((node) => node.open), true, "collapsing goes back to the summary, not the article");
  await sheet.getByRole("button", { name: "关闭摘要" }).click();
  await page.locator("#mini").getByRole("button", { name: "展开播放器" }).click();
  await player(page).getByRole("button", { name: "看原文" }).click();
  await page.waitForTimeout(300);
  assert.equal(await sheet.evaluate((node) => node.open), false, "看原文 lands on the article");
});

test("13 content without readable text switches listening to summary mode and reports a missing model key", async (t) => {
  const { page, bridge } = await open(t);
  await openArticle(page, items[2]);
  await page.locator(".media-note.video", { hasText: "视频在抖音原文中" }).waitFor();
  await page.getByRole("button", { name: "听这篇文章" }).click();
  await page.locator("#toast", { hasText: "这篇没有可朗读的正文" }).waitFor();
  await player(page).locator(".p-summary").getByText("AI 摘要服务未配置").waitFor();
  assert.equal(await player(page).getByRole("button", { name: "AI 摘要" }).getAttribute("aria-pressed"), "true");
  assert.equal(await playLabel(page), "重试");
  assert.equal(speech.submits.length, 0);
  assert.deepEqual(bridge.map(([path, body]) => [path, body]), [["/bridge/summary/stream", { content_id: items[2].id }]]);
});
