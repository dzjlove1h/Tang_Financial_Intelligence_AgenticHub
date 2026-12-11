import assert from "node:assert/strict";
import test from "node:test";
import { Stretcher } from "../../web/mobile/audio-engine.mjs";
import { parseSummary, spokenSummary } from "../../web/mobile/summary-live.mjs";
import { CATEGORIES, MODEL_OPTIONS, SYSTEM_PROMPT, buildUserPrompt } from "../../web/mobile/summary-prompt.mjs";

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
