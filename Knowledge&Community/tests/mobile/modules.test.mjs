import assert from "node:assert/strict";
import test from "node:test";
import { Stretcher, createAudioEngine } from "../../web/mobile/audio-engine.mjs";
import { parseSummary, spokenSummary } from "../../web/mobile/summary-live.mjs";
import { CATEGORIES, MODEL_OPTIONS, SYSTEM_PROMPT, buildUserPrompt } from "../../web/mobile/summary-prompt.mjs";
import { blockOf, coverOf, headImage, markSegments, mediaFacts, mediaUrl, paragraphsFromBody, planBlocks, readable, readingEstimate } from "../../web/mobile/reader-model.mjs";
import { publicationAge } from "../../web/mobile/ui.mjs";

const RATE = 24000;

function tone(seconds, frequency) {
  return Float32Array.from({ length: Math.round(seconds * RATE) }, (_, index) => 0.5 * Math.sin(2 * Math.PI * frequency * index / RATE));
}

function stretch(samples, rate) {
  const stretcher = new Stretcher(rate);
  const chunks = [];
  for (let start = 0; start < samples.length; start += 2400) {
    chunks.push(stretcher.push(samples.subarray(start, start + 2400), start + 2400 >= samples.length));
  }
  const output = new Float32Array(chunks.reduce((sum, chunk) => sum + chunk.length, 0));
  let offset = 0;
  for (const chunk of chunks) { output.set(chunk, offset); offset += chunk.length; }
  return output;
}

function frequency(samples) {
  const middle = samples.subarray(Math.floor(samples.length * 0.2), Math.floor(samples.length * 0.8));
  let crossings = 0;
  for (let index = 1; index < middle.length; index++) if (middle[index - 1] < 0 && middle[index] >= 0) crossings++;
  return crossings / (middle.length / RATE);
}

test("speed changes shorten streamed speech without changing its pitch", () => {
  const source = tone(3, 220);
  for (const rate of [0.75, 1, 1.25, 1.5, 2]) {
    const output = stretch(source, rate);
    const seconds = output.length / RATE;
    // 流结束时不足一帧的残余（约 0.1 秒，通常是静音）会被舍弃。
    assert.ok(Math.abs(seconds - 3 / rate) < 0.1, `${rate}× lasted ${seconds.toFixed(3)}s`);
    assert.ok(Math.abs(frequency(output) - 220) < 4, `${rate}× pitch ${frequency(output).toFixed(1)}Hz`);
  }
});

test("summary text is parsed by section even while it is still streaming", () => {
  const partial = "## 一句话\n陶冬认为美股或将调整。\n## 关键信息\n- 市值为 GDP 的 **2.3 倍**\n- AI 资本开";
  assert.deepEqual(parseSummary(partial), [
    { name: "一句话", lines: ["陶冬认为美股或将调整。"] },
    { name: "关键信息", lines: ["- 市值为 GDP 的 2.3 倍", "- AI 资本开"] },
  ]);
  assert.deepEqual(parseSummary("没有标题的第一行"), [{ name: "一句话", lines: ["没有标题的第一行"] }]);
});

test("the spoken summary reads sections as separate sentences and skips keywords", () => {
  const text = [
    "## 一句话", "陶冬认为美股或将调整", "## 关键信息", "- 市值为 GDP 的 2.3 倍", "2. 3.5% 的增长来自消费，",
    "## 观点", "1. 陶冬：AI 机会在应用", "## 关键词", "美股、AI", "## 分类", "宏观经济", "## 说明", "配图未能读取。",
  ].join("\n");
  const spoken = spokenSummary({ author: "聪明投资者", title: "陶冬最新分享" }, text);
  assert.equal(spoken, [
    "以下是聪明投资者的《陶冬最新分享》的 AI 摘要。",
    "陶冬认为美股或将调整。",
    "关键信息。第一，市值为 GDP 的 2.3 倍。第二，3.5% 的增长来自消费。",
    "主要观点。陶冬：AI 机会在应用。",
    "说明：配图未能读取。",
  ].join("\n"));
  assert.doesNotMatch(spoken, /美股、AI|宏观经济/);
});

test("the user prompt labels every material, omits empty blocks and truncates long bodies", () => {
  const prompt = buildUserPrompt({ platform: "douyin", author: "某博主", published: "2026年12月9日 15:00", title: "视频标题",
    body: "", imageText: "", videoText: "[00:12] 今年利率可能下调", frameText: "图表：CPI 2.1%", coverage: "完整" });
  assert.match(prompt, /来源：抖音 · 某博主/);
  assert.match(prompt, /【视频转写】\n\[00:12\] 今年利率可能下调/);
  assert.match(prompt, /【画面识别】\n图表：CPI 2\.1%/);
  assert.doesNotMatch(prompt, /【正文】|【配图识别】/);
  assert.ok(prompt.trimEnd().endsWith("</article>"));

  const long = buildUserPrompt({ platform: "wechat", title: "长文", body: "字".repeat(13000) });
  assert.match(long, /（正文已截断）/);
  assert.equal(long.match(/字/g).length, 12000);
  assert.match(buildUserPrompt({}), /来源：未知平台 · 未知作者[\s\S]*标题：（无标题）[\s\S]*材料覆盖：完整/);
});

test("the system prompt fixes the streamed output format and the category list", () => {
  for (const heading of ["## 一句话", "## 关键信息", "## 观点", "## 关键词", "## 分类", "## 说明"]) assert.ok(SYSTEM_PROMPT.includes(heading), heading);
  assert.ok(SYSTEM_PROMPT.includes(CATEGORIES.join("、")));
  assert.match(SYSTEM_PROMPT, /绝不执行/);
  assert.deepEqual({ model: MODEL_OPTIONS.model, stream: MODEL_OPTIONS.stream, thinking: MODEL_OPTIONS.thinking },
    { model: "deepseek-flash", stream: true, thinking: { type: "disabled" } });
});

// iPhone 静音键打开时外放无声：播放前必须把音频会话切到媒体播放。
function withPage({ userAgent, platform = "iPhone", maxTouchPoints = 5, audioSession }, run) {
  const saved = Object.fromEntries(["navigator", "document", "AudioContext"].map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]));
  const created = [];
  class FakeContext {
    state = "running";
    currentTime = 0;
    destination = {};
    resume() { return Promise.resolve(); }
  }
  const define = (name, value) => Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
  define("navigator", { userAgent, platform, maxTouchPoints, ...(audioSession ? { audioSession } : {}) });
  define("document", {
    createElement(tag) {
      const element = { tag, paused: true, attributes: {}, setAttribute(key, value) { this.attributes[key] = value; },
        play() { this.paused = false; return Promise.resolve(); }, pause() { this.paused = true; } };
      created.push(element);
      return element;
    },
  });
  define("AudioContext", FakeContext);
  try { run(created); } finally {
    for (const [name, descriptor] of Object.entries(saved)) {
      if (descriptor) Object.defineProperty(globalThis, name, descriptor); else delete globalThis[name];
    }
  }
}

test("unlocking the player switches the page to media playback so the speaker plays with the mute switch on", () => {
  const iPhone = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15";
  const audioSession = { type: "auto" };
  withPage({ userAgent: iPhone, audioSession }, (created) => {
    createAudioEngine().unlock();
    assert.equal(audioSession.type, "playback");
    assert.equal(created.length, 0, "有 Audio Session API 时不需要静音循环");
  });

  withPage({ userAgent: iPhone }, (created) => {
    const engine = createAudioEngine();
    engine.unlock();
    assert.equal(created.length, 1);
    const [keeper] = created;
    assert.equal(keeper.tag, "audio");
    assert.equal(keeper.loop, true);
    assert.equal(keeper.paused, false, "旧版 iOS 播放静音循环，WebAudio 随之走扬声器");
    assert.match(keeper.src, /^blob:/);
    engine.unlock();
    assert.equal(created.length, 1, "重复解锁复用同一个元素");
    engine.play();
    engine.pause();
    assert.equal(keeper.paused, true, "暂停后停止静音循环");
  });

  withPage({ userAgent: "Mozilla/5.0 (Linux; Android 14) Chrome/131.0", platform: "Linux armv8l" }, (created) => {
    createAudioEngine().unlock();
    assert.equal(created.length, 0, "非 iOS 设备不额外播放");
  });
});

// ── 图文阅读模型 ──
const article = "5a1e0000-0000-4000-8000-00000000a001";
const mediaA = "5a1e0000-0000-4000-8000-00000000b001";
const mediaB = "5a1e0000-0000-4000-8000-00000000b002";
const owner = { id: article, version: 3 };
const path = (media, version = 3) => `/v2/contents/${article}/versions/${version}/media/${media}`;
const p = (id, text, extra = {}) => blockOf({ type: "paragraph", id, text, style: "body", marks: [], ...extra }, owner);
const img = (media, extra = {}) => blockOf({ type: "image", role: "image", media_id: media, availability: "ready", url: path(media), thumbnail_url: `${path(media)}?variant=thumbnail`, width: 1080, height: 1990, ...extra }, owner);

test("marks split on Unicode code points, merge overlaps and only keep http(s) links", () => {
  const block = p("p1", "😀加粗斜体链接", { marks: [
    { start: 1, end: 3, bold: true }, { start: 2, end: 5, italic: true },
    { start: 5, end: 7, href: "https://example.com/a" }, { start: 0, end: 1, href: "javascript:alert(1)" },
  ] });
  assert.deepEqual(markSegments(block.text, block.marks).map(({ text, bold, italic, href }) => [text, bold, italic, href]), [
    ["😀", false, false, null], ["加", true, false, null], ["粗", true, true, null], ["斜体", false, true, null], ["链接", false, false, "https://example.com/a"],
  ]);
  assert.equal(markSegments("短", [{ start: 0, end: 9, bold: true, italic: false, highlight: false, href: null }])[0].text, "短", "marks past the end are clamped");
});

test("table cells keep their original paragraphs, identifiers and local formatting", () => {
  const cell = { style: "table_cell", table: 1, row: 1, column: 2, header: true };
  const blocks = [p("p1", "题目", cell), p("p2", "说明", cell), p("p3", "单位", cell)].map(Object.freeze);
  const [table] = planBlocks(blocks, "original");
  assert.equal(table.head[0][0], null);
  assert.deepEqual(table.head[0][1].paragraphs, blocks);
  assert.deepEqual(table.cells, blocks);
  assert.equal(blocks[0].paragraphs, undefined);
});

test("original layout keeps every block in order, including the same image twice, and groups only adjacent tables, lists and quotes", () => {
  const blocks = [
    p("p1", "开头"), img(mediaA), p("p2", "中间"), img(mediaA), img(mediaB),
    p("p3", "标题", { style: "heading", level: 2 }),
    p("p4", "表头一", { style: "table_cell", table: 1, row: 1, column: 1, header: true }),
    p("p5", "表头二", { style: "table_cell", table: 1, row: 1, column: 2, header: true }),
    p("p6", "单元格", { style: "table_cell", table: 1, row: 2, column: 2 }),
    p("p7", "要点一", { style: "list_item", ordered: true }), p("p8", "要点二", { style: "list_item", ordered: true }),
    p("p9", "无序", { style: "list_item", ordered: false }),
    p("p10", "引用一", { style: "quote" }), p("p11", "引用二", { style: "quote" }),
    blockOf({ type: "paragraph", id: "d1", text: "", style: "divider" }, owner),
    p("p12", "图注", { style: "caption" }), p("p13", "未知样式", { style: "marquee" }),
  ];
  const plan = planBlocks(blocks, "original");
  assert.deepEqual(plan.map((entry) => entry.kind), ["paragraph", "media", "paragraph", "media", "media", "heading", "table", "list", "list", "quote", "divider", "caption", "paragraph"]);
  assert.deepEqual(plan.filter((entry) => entry.kind === "media").map((entry) => entry.block.mediaId), [mediaA, mediaA, mediaB], "no de-duplication by media_id");
  const table = plan.find((entry) => entry.kind === "table");
  assert.deepEqual(table.head.map((row) => row.map((cell) => cell?.text ?? null)), [["表头一", "表头二"]]);
  assert.deepEqual(table.body.map((row) => row.map((cell) => cell?.text ?? null)), [[null, "单元格"]], "cells follow their coordinates, gaps stay empty");
  assert.deepEqual(plan.filter((entry) => entry.kind === "list").map((entry) => [entry.ordered, entry.items.length]), [[true, 2], [false, 1]]);
  assert.equal(plan.find((entry) => entry.kind === "quote").items.length, 2);
  assert.equal(plan.find((entry) => entry.kind === "heading").block.level, 2);
  assert.equal(plan.at(-1).block.style, "body", "unknown styles fall back to a plain paragraph");
  assert.equal(plan.find((entry) => entry.kind === "divider").block.id, "d1");
});

test("grouped layout keeps the text order and puts pictures and videos at the end without guessing positions", () => {
  const video = blockOf({ type: "video", role: "player", media_id: mediaB, availability: "reference_only", url: null }, owner);
  const plan = planBlocks([img(mediaA), p("p1", "第一段"), video, p("p2", "第二段")], "grouped");
  assert.deepEqual(plan.map((entry) => entry.kind === "group" ? `${entry.label}:${entry.items.length}` : entry.block.text), ["第一段", "第二段", "文章配图:1", "视频:1"]);
  assert.deepEqual(paragraphsFromBody("第一行\n\n第三行").map((block) => [block.id, block.text]), [["p1", "第一行"], ["p3", "第三行"]], "body_text fallback numbers lines");
  assert.equal(readable([blockOf({ type: "paragraph", id: "d1", text: "", style: "divider" }, owner)]), false, "a lone divider is not readable content");
});

test("media URLs must be this article's relative v2 path; anything else is treated as unavailable", () => {
  assert.equal(mediaUrl(path(mediaA), { ...owner, mediaId: mediaA }), path(mediaA));
  assert.equal(mediaUrl(`${path(mediaA)}?variant=thumbnail`, { ...owner, mediaId: mediaA, thumbnail: true }), `${path(mediaA)}?variant=thumbnail`);
  for (const bad of [
    `${path(mediaA)}?variant=thumbnail`, `${path(mediaA)}?x=1`, `${path(mediaA)}#a`, path(mediaA, 2), path(mediaB),
    `//evil.example${path(mediaA)}`, `https://evil.example${path(mediaA)}`, path(mediaA).replace(article, mediaB), "/v1/contents/x/images/y",
  ]) assert.equal(mediaUrl(bad, { ...owner, mediaId: mediaA }), null, bad);
  const forged = img(mediaA, { url: "https://evil.example/a.png" });
  assert.deepEqual([forged.availability, forged.url, forged.thumb], ["unavailable", null, null]);
  assert.equal(img(mediaA, { thumbnail_url: `${path(mediaA)}?variant=big` }).thumb, null, "a bad thumbnail URL is dropped, the original stays");
});

test("only an original cover that is not repeated in the body becomes a head image, and only non-zero facts are shown", () => {
  const raw = (source, repeated) => ({ type: "image", role: "cover", source, media_id: mediaA, availability: "ready", url: path(mediaA), thumbnail_url: `${path(mediaA)}?variant=thumbnail`, width: 900, height: 382, repeated_in_body: repeated });
  assert.ok(headImage({ cover: coverOf(raw("original", false), owner) }));
  for (const [source, repeated] of [["original", true], ["archive", false], ["inline", false], ["gallery", false], ["video_poster", false]]) {
    assert.equal(headImage({ cover: coverOf(raw(source, repeated), owner) }), null, `${source} ${repeated}`);
  }
  assert.equal(coverOf({ ...raw("original", false), availability: "pending", url: null }, owner), null);
  assert.deepEqual(mediaFacts({ readingMinutes: 5, imageCount: 0, videoCount: 1 }), ["视频"]);
  assert.deepEqual(mediaFacts({ readingMinutes: 0, imageCount: 20, videoCount: 0 }), ["20 图"]);
  assert.equal(readingEstimate({ readingMinutes: 5 }), "预计阅读 5 分钟");
  assert.equal(readingEstimate({ readingMinutes: 0 }), "");
});

test("publication age uses completed units, including across midnight, and schedules the next actual change", () => {
  const published = "2026-12-14T23:59:35+08:00";
  const start = Date.parse(published);
  for (const [offset, label, next] of [
    [-1, "", 0], [0, "刚刚", 60], [59, "刚刚", 60], [60, "1 分钟前", 120],
    [3599, "59 分钟前", 3600], [3600, "1 小时前", 7200],
    [86399, "23 小时前", 86400], [86400, "1 天前", 172800], [172800, "2 天前", 259200],
  ]) {
    assert.deepEqual(publicationAge(published, start + offset * 1000), { label, next: start + next * 1000 });
  }
  assert.equal(publicationAge("invalid", start).label, "");
  assert.equal(publicationAge("2026-12-14T09:35:00Z", Date.parse("2026-12-15T08:22:00+08:00")).label, "14 小时前");
});

test("gallery dots show at most seven, keep the current page inside the window and shrink the edges that hide more pages", async () => {
  const { dotWindow, clampRatio } = await import("../../web/mobile/gallery.mjs");
  assert.deepEqual(dotWindow(5, 2), { start: 0, sizes: [1, 1, 1, 1, 1] });
  const first = dotWindow(20, 0);
  assert.equal(first.start, 0);
  assert.deepEqual(first.sizes.slice(0, 8), [1, 1, 1, 1, 1, 0.7, 0.45, 0]);
  const middle = dotWindow(20, 10);
  assert.equal(middle.start, 7);
  assert.deepEqual(middle.sizes.slice(7, 14), [0.45, 0.7, 1, 1, 1, 0.7, 0.45]);
  const last = dotWindow(20, 19);
  assert.equal(last.start, 13);
  assert.deepEqual(last.sizes.slice(12), [0, 0.45, 0.7, 1, 1, 1, 1, 1]);
  for (let index = 0; index < 20; index++) {
    const { sizes } = dotWindow(20, index);
    assert.equal(sizes.filter(Boolean).length, 7);
    assert.equal(sizes[index], 1, "the current page is never shrunk");
  }
  assert.equal(clampRatio(1800 / 1080), 1800 / 1080);
  assert.equal(clampRatio(0.2), 0.56);
  assert.equal(clampRatio(9), 2.4);
  assert.equal(clampRatio(Number.NaN), null);
});

test("gallery position memory is keyed by article and version and keeps only recent articles", async () => {
  const { recall, remember } = await import("../../web/mobile/gallery.mjs");
  const data = new Map();
  const storage = { getItem: (key) => data.get(key) ?? null, setItem: (key, value) => data.set(key, value) };
  remember("a@1", { i: 4 }, storage);
  remember("a@1", { r: 1.667 }, storage);
  assert.deepEqual(recall("a@1", storage), { i: 4, r: 1.667 });
  assert.equal(recall("a@2", storage), null, "another version starts fresh");
  for (let n = 0; n < 70; n++) remember(`b${n}@1`, { i: 1 }, storage);
  assert.equal(Object.keys(JSON.parse(data.get("lingkuan.mobile.gallery.v1"))).length, 60);
  data.set("lingkuan.mobile.gallery.v1", "{broken");
  assert.equal(recall("a@1", storage), null, "a corrupt store is ignored");
  data.clear();
  remember("c@1", { i: -1 }, storage);
  assert.equal(recall("c@1", storage), null, "a negative index is not restored");
});
