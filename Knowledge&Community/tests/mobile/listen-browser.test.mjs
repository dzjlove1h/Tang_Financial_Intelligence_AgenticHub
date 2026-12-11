import assert from "node:assert/strict";
import { once } from "node:events";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { test } from "node:test";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";

const require = createRequire(import.meta.url);
const { chromium, devices, webkit } = require(process.env.MOBILE_PLAYWRIGHT || "playwright");
const audio = await readFile(new URL("../../../Data_Platform/app/listen_prompts/Serena.flac", import.meta.url));
const frames = 24000 * 2;
const wav = Buffer.alloc(44 + frames * 2);
wav.write("RIFF", 0);
wav.writeUInt32LE(wav.length - 8, 4);
wav.write("WAVEfmt ", 8);
wav.writeUInt32LE(16, 16);
wav.writeUInt16LE(1, 20);
wav.writeUInt16LE(1, 22);
wav.writeUInt32LE(24000, 24);
wav.writeUInt32LE(48000, 28);
wav.writeUInt16LE(2, 32);
wav.writeUInt16LE(16, 34);
wav.write("data", 36);
wav.writeUInt32LE(frames * 2, 40);
for (let i = 0; i < frames; i++) wav.writeInt16LE(Math.round(Math.sin(i * .0576) * 1000), 44 + i * 2);

function audioReply(route) {
  const wantsWav = new URL(route.request().url()).searchParams.get("encoding") === "wav";
  const data = wantsWav ? wav : audio;
  const contentType = wantsWav ? "audio/wav" : "audio/flac";
  const range = /^bytes=(\d+)-(\d*)$/.exec(route.request().headers().range || "");
  if (!range) return route.fulfill({ body: data, contentType });
  const first = Number(range[1]);
  const last = Math.min(data.length - 1, range[2] ? Number(range[2]) : data.length - 1);
  const body = data.subarray(first, last + 1);
  return route.fulfill({ status: 206, body, headers: {
    "Content-Type": contentType, "Accept-Ranges": "bytes", "Content-Length": String(body.length),
    "Content-Range": `bytes ${first}-${last}/${data.length}`,
  } });
}
const uuid = (n) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`;
const item = (id, title, mode, extra = {}) => ({
  id: uuid(id), version: 1, title, platform: "wechat", author_name: "验收编辑部",
  display_time: "2026-12-10T01:00:00Z", summary_status: "succeeded",
  summary_preview: "摘要样例", listen: { mode, ...extra },
});
const items = [item(1, "原文 A", "article"),
  item(2, "媒体 B", "summary_fallback", { fallback_ready: true, ready_voices: ["Serena"] }),
  item(3, "原文 C", "article")];

for (const target of [
  { name: "Android Chromium", engine: chromium, device: "Pixel 7" },
  { name: "iPhone viewport and WAV compatibility in Chromium", engine: chromium, device: "iPhone 13" },
  { name: "iPhone WebKit", engine: webkit, device: "iPhone 13", skip: !process.env.MOBILE_TEST_WEBKIT },
]) {
  test(`08 media fallback and direct summary in ${target.name}`, { skip: target.skip }, async (t) => {
    const server = createMobileServer().listen(0, "127.0.0.1");
    await once(server, "listening");
    t.after(() => server.close());
    const browser = await target.engine.launch(target.engine === chromium ? { args: ["--no-proxy-server"] } : {});
    t.after(() => browser.close());
    const device = devices[target.device];
    const page = target.engine === webkit ? await browser.newPage() : await browser.newPage(device);
    if (target.engine === webkit) {
      await page.setViewportSize(device.viewport);
      await page.addInitScript((userAgent) => Object.defineProperty(navigator, "userAgent", { get: () => userAgent }),
        device.userAgent);
    }
    page.setDefaultTimeout(9000);
    const submissions = [];
    const prompts = new Set();
    const encodings = new Set();
    const requestedPages = [];
    await page.route("**/v1/**", async (route) => {
      const { pathname, searchParams } = new URL(route.request().url());
      if (pathname === "/v1/contents") {
        const cursor = searchParams.get("cursor");
        if (searchParams.get("listen") === "true") requestedPages.push(cursor);
        const pending = (entry) => ({ ...entry, summary_status: "queued", summary_preview: null });
        const response = cursor === uuid(4)
          ? { items: [item(5, "摘要 D", "article")], next_cursor: null }
          : cursor === uuid(3)
            ? { items: [pending(item(4, "无摘要", "article"))], next_cursor: uuid(4) }
            : { items: [items[0], ...items.slice(1).map(pending)], next_cursor: uuid(3) };
        return route.fulfill({ json: response });
      }
      if (pathname === `/v1/contents/${items[1].id}/versions/1`) return route.fulfill({ json: items[1] });
      if (pathname === "/v1/speech/models/qwen3-tts") return route.fulfill({
        json: { default_voice: "Serena", voices: [{ id: "Serena", label: "温柔女声" }] },
      });
      if (pathname.startsWith("/v1/speech/prompts/")) {
        prompts.add(pathname);
        return audioReply(route);
      }
      if (pathname.endsWith("/speech")) {
        submissions.push(route.request().postDataJSON());
        return route.fulfill({ json: { playback_url: `${pathname}/${uuid(11)}` } });
      }
      if (pathname.includes("/speech/")) {
        encodings.add(new URL(route.request().url()).searchParams.get("encoding"));
        return audioReply(route);
      }
      return route.fulfill({ status: 404, json: {} });
    });
    await page.goto(`http://127.0.0.1:${server.address().port}`, { waitUntil: "domcontentloaded" });
    await page.locator("#dock").getByRole("button", { name: "听模式" }).click();
    await page.locator("#listen-track").getByText("原文 A", { exact: true }).waitFor();
    await page.getByRole("button", { name: "下一条" }).click();
    await page.getByRole("button", { name: "开始朗读" }).click();
    await page.getByText("该文章将使用AI摘要来解读").waitFor();
    const notified = Date.now();
    await page.locator("#listen-meta").getByText(/AI 摘要/).waitFor();
    assert.ok(Date.now() - notified >= 2600);
    assert.equal(prompts.size, 1);
    assert.ok(encodings.has(target.device === "iPhone 13" ? "wav" : null));
    assert.deepEqual(submissions[0], { text_source: "summary", format: "with_intro", voice: "Serena", language: "zh-CN" });
    await page.waitForFunction(() => {
      const player = document.querySelector("#listen-audio");
      return player.error || !player.paused || document.querySelector("#listen-status").textContent === "已就绪，点按播放";
    });
    const playback = await page.locator("#listen-audio").evaluate((player) => ({
      error: player.error?.message || (player.error ? String(player.error.code) : ""),
      flac: player.canPlayType("audio/flac"),
    }));
    assert.equal(playback.error, "", JSON.stringify(playback));
    if (await page.getByText("已就绪，点按播放").isVisible()) await page.locator("#listen-toggle").click();
    await page.locator("#listen-track").getByText("原文 C", { exact: true }).waitFor();
    assert.equal(submissions[1].format, "with_intro");
    assert.equal(submissions[1].text_source, "article");
    await page.locator("#listen").getByRole("button", { name: "AI 摘要", exact: true }).click();
    await page.getByRole("button", { name: "开始朗读" }).click();
    await page.waitForFunction(() => ["暂停朗读", "继续朗读"].includes(document.querySelector("#listen-toggle").textContent));
    assert.equal(prompts.size, 1);
    assert.equal(submissions[2].format, "plain");
    await page.locator("#listen-track").getByText("摘要 D", { exact: true }).waitFor();
    assert.deepEqual(requestedPages, [null, uuid(3), uuid(4)]);
  });
}

test("07 preparation is visibly pending until speech bytes arrive", async (t) => {
  const server = createMobileServer().listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => server.close());
  const browser = await chromium.launch({ args: ["--no-proxy-server"] });
  t.after(() => browser.close());
  const page = await browser.newPage(devices["Pixel 7"]);
  let deliver;
  const delayed = new Promise((resolve) => { deliver = resolve; });
  await page.route("**/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/v1/contents") return route.fulfill({ json: { items: [items[0]], next_cursor: null } });
    if (path.includes("/models/")) return route.fulfill({
      json: { default_voice: "Serena", voices: [{ id: "Serena", label: "温柔女声" }] },
    });
    if (path.endsWith("/speech")) return route.fulfill({ json: { playback_url: `${path}/${uuid(11)}` } });
    await delayed;
    return audioReply(route);
  });
  await page.goto(`http://127.0.0.1:${server.address().port}`, { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "听模式" }).click();
  await page.getByRole("button", { name: "开始朗读" }).click();
  const bar = page.locator("#listen-preparation");
  await bar.waitFor();
  try {
    assert.equal(await bar.locator(".is-building").count(), 1);
    assert.equal(await bar.locator(".is-ready").count(), 0);
    assert.equal(await page.getByLabel("朗读进度").isDisabled(), true);
  } finally {
    deliver();
  }
  await page.waitForFunction(() => document.querySelector("#listen-audio").currentTime > 0);
  assert.equal(await page.getByLabel("朗读进度").isDisabled(), false);
});

test("streams the first audio before completion through the mobile proxy", async (t) => {
  let stream;
  let submitted = 0;
  const jobs = [];
  const pcm = wav.subarray(44).toString("base64");
  const event = JSON.stringify({ type: "audio", sequence: 0, sample_rate: 24000, channels: 1,
    encoding: "pcm_s16le", audio_base64: pcm }) + "\n";
  const upstream = createServer((request, response) => {
    const { pathname: path, search } = new URL(request.url, "http://localhost");
    if (path === "/v1/contents") return response.end(JSON.stringify({ items: [items[0]] }));
    if (path.includes("/models/")) return response.end(JSON.stringify({
      default_voice: "Serena", voices: [{ id: "Serena", label: "温柔女声" }],
    }));
    if (path.endsWith("/speech")) {
      submitted++;
      response.writeHead(202);
      return response.end(JSON.stringify({ job_id: uuid(9), status: "queued" }));
    }
    jobs.push(path + search);
    if (path.endsWith(`/jobs/${uuid(9)}/stream`)) {
      stream = response;
      response.writeHead(200, { "Content-Type": "application/x-ndjson" });
      response.write('{"type":"waiting"}\n');
      if (search === "?from_chunk=1") return;
      response.write(event.slice(0, 24));
      setTimeout(() => response.write(event.slice(24)), 350);
    } else {
      response.writeHead(404);
      response.end();
    }
  }).listen(0, "127.0.0.1");
  await once(upstream, "listening");
  const server = createMobileServer({ upstream: `http://127.0.0.1:${upstream.address().port}` }).listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => { server.close(); upstream.closeAllConnections(); upstream.close(); });
  const browser = await chromium.launch({ args: ["--no-proxy-server"] });
  t.after(() => browser.close());
  const page = await browser.newPage(devices["Pixel 7"]);
  await page.goto(`http://127.0.0.1:${server.address().port}`, { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "听模式" }).click();
  await page.getByRole("button", { name: "开始朗读" }).click();
  await page.locator("#listen-preparation").waitFor();
  await page.waitForFunction(() => Number(document.querySelector("#listen-seek").value) > 0.1);
  assert.equal(stream.writableEnded, false);
  assert.equal(await page.locator("#listen-duration").textContent(), "—");
  await page.locator("#listen-toggle").click();
  assert.equal(await page.locator("#listen-toggle").textContent(), "继续朗读");
  const reconnect = page.waitForResponse((response) => response.url().endsWith("/stream?from_chunk=1"));
  stream.end();
  await reconnect;
  stream.end('{"type":"completed","next_sequence":1}\n');
  await page.locator("#listen-toggle").click();
  await page.locator("#listen-duration").getByText("00:02").waitFor();
  assert.equal(submitted, 1);
  const path = `/v1/contents/${items[0].id}/versions/1/speech/jobs/${uuid(9)}/stream`;
  assert.deepEqual(jobs, [path, `${path}?from_chunk=1`]);
});

test("switching voices clears old streamed audio before queuing the replacement", async (t) => {
  const jobs = [uuid(21), uuid(22)];
  const posted = [];
  let oldClosed = false;
  let newStream;
  const chunk = JSON.stringify({ type: "audio", sequence: 0, sample_rate: 24000, channels: 1,
    encoding: "pcm_s16le", audio_base64: wav.subarray(44).toString("base64") }) + "\n";
  const upstream = createServer(async (request, response) => {
    const path = request.url;
    if (path.startsWith("/v1/contents?")) return response.end(JSON.stringify({ items: [items[0]] }));
    if (path.includes("/models/")) return response.end(JSON.stringify({ default_voice: "Serena", voices: [
      { id: "Serena", label: "温柔女声" }, { id: "Vivian", label: "明亮女声" },
    ] }));
    if (path.endsWith("/speech")) {
      const data = [];
      for await (const part of request) data.push(part);
      posted.push(JSON.parse(Buffer.concat(data)));
      response.writeHead(202);
      return response.end(JSON.stringify({ job_id: jobs[posted.length - 1], status: "queued" }));
    }
    if (path.endsWith("/stream")) {
      response.writeHead(200, { "Content-Type": "application/x-ndjson" });
      response.write('{"type":"start"}\n');
      if (path.endsWith(`${jobs[0]}/stream`)) {
        response.once("close", () => { oldClosed = true; });
        return response.write(chunk);
      }
      newStream = response;
      return;
    }
    response.writeHead(404);
    response.end();
  }).listen(0, "127.0.0.1");
  await once(upstream, "listening");
  const server = createMobileServer({ upstream: `http://127.0.0.1:${upstream.address().port}` }).listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => { server.close(); upstream.closeAllConnections(); upstream.close(); });
  const browser = await chromium.launch({ args: ["--no-proxy-server"] });
  t.after(() => browser.close());
  const page = await browser.newPage(devices["Pixel 7"]);
  await page.goto(`http://127.0.0.1:${server.address().port}`, { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "听模式" }).click();
  await page.getByRole("button", { name: "开始朗读" }).click();
  const isPlaying = () => Number(document.querySelector("#listen-seek").value) > 0.1;
  await page.waitForFunction(isPlaying);
  const next = page.waitForResponse((response) => response.url().endsWith(`${jobs[1]}/stream`));
  await page.locator("#listen-voice").selectOption("Vivian");
  await next;
  assert.equal(await page.locator("#listen-seek").inputValue(), "0");
  assert.equal(await page.locator("#listen-toggle").textContent(), "正在准备");
  assert.equal(posted[0].interrupt_job_id, undefined);
  assert.equal(posted[1].interrupt_job_id, jobs[0]);
  assert.equal(posted[1].voice, "Vivian");
  newStream.end(chunk + '{"type":"completed","next_sequence":1}\n');
  await page.waitForFunction(isPlaying);
  assert.equal(oldClosed, true);
});
