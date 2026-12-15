// 「需要处理」卡片的已读：模型规则（纯函数），以及经 PC 服务连真实中台的浏览器验收。
// 浏览器部分只读中台数据、只写本机 localStorage，不调用任何中台写接口。
// 运行：node --test tests/pc/issues-read.test.mjs
// 截图：设置 PC_SHOTS=<目录>（例如 .local）时额外各截一张浅色、深色整页图。
import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, before, test } from "node:test";
import {
  issuesOf, issueGroupKey, issueReadKey, readMarkOf, readMarkFor, splitIssues, pruneReadMarks,
} from "../../web/pc/model.mjs";
import { createPcServer } from "../../scripts/serve-pc.mjs";

const failure = (job, source, reason, at, extra = {}) => ({
  job_id: job, source_id: source, platform: "wechat", display_name: `来源${source}`, attempt: 1, finished_at: at,
  errors: [{ reason, stage: "discovery", retryable: false }], ...extra,
});
const T1 = "2026-12-14T06:00:00Z", T2 = "2026-12-14T07:00:00Z";

test("合并键：平台 + 原因码，单个来源再加来源 id", () => {
  const [many, one] = issuesOf([failure("j1", "a", "r_many", T1), failure("j2", "b", "r_many", T1), failure("j3", "c", "r_one", T1)]);
  assert.equal(issueReadKey(many), "wechat|r_many");
  assert.equal(issueReadKey(one), "wechat|r_one|c");
  assert.equal(issueGroupKey(one), "wechat|r_one");
});

test("已读后隐藏；最近一次失败更晚或来源变多时重新出现", () => {
  const base = issuesOf([failure("j1", "a", "r", T1), failure("j2", "b", "r", T1)]);
  const marks = { [issueReadKey(base[0])]: readMarkOf(base[0], 1) };
  assert.equal(splitIssues(base, marks).shown.length, 0);
  assert.equal(splitIssues(base, marks).hidden.length, 1);
  // 同一来源又失败一次（更晚的失败）
  const newer = issuesOf([failure("j1", "a", "r", T1), failure("j3", "b", "r", T2)]);
  assert.equal(readMarkFor(newer[0], marks), null);
  // 多了一个来源，但最近时间没变
  const more = issuesOf([failure("j1", "a", "r", T1), failure("j2", "b", "r", T1), failure("j4", "c", "r", T1)]);
  assert.equal(splitIssues(more, marks).shown.length, 1);
  // 来源变少、时间不变：仍算已读
  const fewer = issuesOf([failure("j1", "a", "r", T1), failure("j5", "c", "r", "2026-12-14T05:00:00Z")]);
  assert.ok(readMarkFor(fewer[0], marks));
});

test("整组已读后只剩一个来源仍隐藏；单个来源的已读不波及同原因的其他来源", () => {
  const group = issuesOf([failure("j1", "a", "r", T1), failure("j2", "b", "r", T1)]);
  const marks = { [issueReadKey(group[0])]: readMarkOf(group[0], 1) };
  const left = issuesOf([failure("j1", "a", "r", T1)]);
  assert.ok(readMarkFor(left[0], marks));

  const one = issuesOf([failure("j1", "a", "r", T1)]);
  const own = { [issueReadKey(one[0])]: readMarkOf(one[0], 1) };
  const other = issuesOf([failure("j9", "z", "r", T1)]);
  assert.equal(readMarkFor(other[0], own), null);
  // 单个来源变成两个来源：合并键变了，卡片重新出现
  const grown = issuesOf([failure("j1", "a", "r", T1), failure("j9", "z", "r", T1)]);
  assert.equal(readMarkFor(grown[0], own), null);
});

test("清理：失效记录和已不存在的卡片记录都会被删掉", () => {
  const now = issuesOf([failure("j1", "a", "r", T2), failure("j2", "b", "s", T1), failure("j3", "c", "s", T1)]);
  const marks = {
    "wechat|r|a": { lastAt: Date.parse(T1), count: 1, readAt: 1 }, // 之后又失败了 → 失效
    "wechat|s": { lastAt: Date.parse(T1), count: 2, readAt: 1 }, // 仍有效
    "x|gone": { lastAt: 0, count: 1, readAt: 1 }, // 卡片已不在
    "wechat|bad": "oops",
  };
  assert.deepEqual(Object.keys(pruneReadMarks(marks, now)), ["wechat|s"]);
  assert.deepEqual(pruneReadMarks({ "wechat|s": { lastAt: "x", count: 2 } }, now), {});
});

// ── 浏览器：真实中台数据 ──
const UPSTREAM = process.env.DATA_PLATFORM_URL || "http://127.0.0.1:18761";
const WAIT = 90000;
const require = createRequire(import.meta.url);
let chromium = null;
try { ({ chromium } = require(process.env.MOBILE_PLAYWRIGHT || "playwright")); } catch { /* 没装 Playwright 时跳过浏览器部分 */ }
let browser, server, base, skip = null;

before(async () => {
  if (!chromium) { skip = "没有找到 Playwright（设置 MOBILE_PLAYWRIGHT）"; return; }
  try {
    const res = await fetch(`${UPSTREAM}/v1/collection-failures?unresolved_only=true&limit=1`, { signal: AbortSignal.timeout(15000) });
    if (!res.ok && res.status !== 401) throw new Error(String(res.status));
  } catch (error) { skip = `连不上数据中台 ${UPSTREAM}：${error.message}`; return; }
  server = createPcServer({ upstream: UPSTREAM, token: process.env.PC_API_TOKEN?.trim() || undefined }).listen(0, "127.0.0.1");
  await once(server, "listening");
  base = `http://127.0.0.1:${server.address().port}`;
  browser = await chromium.launch({ args: ["--no-proxy-server"] });
});
after(async () => { await browser?.close(); server?.close(); });

async function open(t, theme = "light") {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, colorScheme: theme });
  t.after(() => context.close());
  const page = await context.newPage();
  page.setDefaultTimeout(WAIT);
  const writes = [];
  page.on("request", (r) => { if (r.method() !== "GET" && new URL(r.url()).pathname.startsWith("/v1/")) writes.push(`${r.method()} ${r.url()}`); });
  await page.goto(`${base}/?theme=${theme}#/overview`, { timeout: WAIT });
  await page.waitForSelector("[data-issues] .section-head", { timeout: WAIT });
  return { page, writes };
}
const shown = (page) => page.locator("[data-issues] > .issues:not(.read-list) .issue-item").count();
const note = (page) => page.locator("[data-issue-count]").textContent();
const marks = (page) => page.evaluate(() => JSON.parse(localStorage.getItem("lk.pc.issues.read") || "{}"));

test("真实中台：已读隐藏、计数更新、刷新后保持、新失败重新出现、可找回", { timeout: 600000 }, async (t) => {
  if (skip) return t.skip(skip);
  const { page, writes } = await open(t);
  const total = await shown(page);
  if (total < 2) return t.skip(`中台当前只有 ${total} 项未解决失败，不足以验收`);
  assert.match(await note(page), new RegExp(`${total} 项$`));
  assert.equal(await page.locator('[data-act="toggle-read"]').count(), 0);

  // 键盘：聚焦第一张卡片的「已读」，按回车
  const firstKey = await page.locator("[data-read]").first().getAttribute("data-read");
  const secondKey = await page.locator("[data-read]").nth(1).getAttribute("data-read");
  await page.locator("[data-read]").first().focus();
  await page.keyboard.press("Enter");
  await page.waitForFunction((n) => document.querySelectorAll("[data-issues] > .issues:not(.read-list) .issue-item").length === n, total - 1);
  assert.equal(await page.locator(`[data-issues] > .issues:not(.read-list) [data-issue="${firstKey}"]`).count(), 0);
  assert.match(await note(page), new RegExp(`${total - 1} 项$`));
  assert.equal((await page.locator('[data-act="toggle-read"]').textContent()).trim(), "显示已读 1 项");
  // 焦点落到下一张卡片的「已读」，且焦点可见
  assert.equal(await page.evaluate(() => document.activeElement?.dataset.read), secondKey);
  const outline = await page.evaluate(() => getComputedStyle(document.activeElement).outlineStyle);
  assert.notEqual(outline, "none");
  const stored = await marks(page);
  assert.equal(Object.keys(stored).length, 1);
  const [readKey] = Object.keys(stored);
  assert.ok(readKey.startsWith(firstKey));

  // 刷新后仍然隐藏
  await page.reload();
  await page.waitForSelector("[data-issues] .section-head");
  assert.equal(await shown(page), total - 1);

  // 模拟中台出现更晚的失败：把记下的最近一次时间往前拨，卡片应重新出现，记录被清掉
  await page.evaluate((key) => {
    const m = JSON.parse(localStorage.getItem("lk.pc.issues.read"));
    m[key].lastAt -= 1;
    localStorage.setItem("lk.pc.issues.read", JSON.stringify(m));
  }, readKey);
  await page.reload();
  await page.waitForSelector("[data-issues] .section-head");
  assert.equal(await shown(page), total);
  assert.deepEqual(await marks(page), {});

  // 来源数增加同样会重新出现
  await page.locator(`[data-read="${firstKey}"]`).click();
  await page.waitForFunction((n) => document.querySelectorAll("[data-issues] > .issues:not(.read-list) .issue-item").length === n, total - 1);
  await page.evaluate((key) => {
    const m = JSON.parse(localStorage.getItem("lk.pc.issues.read"));
    m[key].count -= 1;
    localStorage.setItem("lk.pc.issues.read", JSON.stringify(m));
  }, readKey);
  await page.reload();
  await page.waitForSelector("[data-issues] .section-head");
  assert.equal(await shown(page), total);

  // 全部标为已读 → 空状态，焦点落到「显示已读」
  for (let i = 0; i < total; i += 1) {
    await page.locator("[data-issues] > .issues:not(.read-list) [data-read]").first().click();
    await page.waitForFunction((n) => document.querySelectorAll("[data-issues] > .issues:not(.read-list) .issue-item").length === n, total - i - 1);
  }
  await page.waitForSelector(".issues-empty");
  assert.match(await page.locator(".issues-empty").textContent(), new RegExp(`${total} 项已读`));
  assert.match(await note(page), / 0 项$/);
  assert.equal(await page.evaluate(() => document.activeElement?.dataset.act), "toggle-read");
  // 选中的卡片都藏起来后，检查器回到内容质量
  await page.waitForSelector(".inspector [data-quality], .inspector dl.facts, .inspector .insp-head h3:text('内容质量')");

  // 键盘展开已读列表，恢复一项
  const toggle = page.locator('[data-act="toggle-read"]');
  assert.equal(await toggle.getAttribute("aria-expanded"), "false");
  await page.keyboard.press("Enter");
  assert.equal(await toggle.getAttribute("aria-expanded"), "true");
  assert.equal(await page.locator("#issues-read-list .issue-item").count(), total);
  await page.locator("#issues-read-list [data-unread]").first().focus();
  await page.keyboard.press("Enter");
  await page.waitForFunction(() => document.querySelectorAll("[data-issues] > .issues:not(.read-list) .issue-item").length === 1);
  assert.equal(await page.locator("#issues-read-list .issue-item").count(), total - 1);
  assert.equal(await page.evaluate(() => document.activeElement?.hasAttribute("data-unread")), true);

  // Tab 到「全部恢复」并回车
  await page.locator('[data-act="restore-all"]').focus();
  await page.keyboard.press("Enter");
  await page.waitForFunction((n) => document.querySelectorAll("[data-issues] > .issues:not(.read-list) .issue-item").length === n, total);
  assert.equal(await page.locator('[data-act="toggle-read"]').count(), 0);
  assert.deepEqual(await marks(page), {});

  assert.deepEqual(writes, [], "已读只写本机存储，不应调用中台写接口");
});

test("截图：浅色与深色（设置 PC_SHOTS 时）", { timeout: 300000 }, async (t) => {
  if (skip) return t.skip(skip);
  if (!process.env.PC_SHOTS) return t.skip("没有设置 PC_SHOTS");
  await mkdir(process.env.PC_SHOTS, { recursive: true });
  for (const theme of ["light", "dark"]) {
    const { page } = await open(t, theme);
    if ((await shown(page)) > 1) {
      await page.locator("[data-read]").last().click();
      await page.locator('[data-act="toggle-read"]').click();
      await page.evaluate(() => document.querySelector(".toast")?.remove());
      // 键盘移焦，截到可见的焦点环：第一张卡片 → Tab → 它的「已读」
      await page.locator("[data-issue]").first().focus();
      await page.keyboard.press("Tab");
      assert.equal(await page.evaluate(() => document.activeElement?.matches(":focus-visible[data-read]")), true);
    }
    await page.mouse.move(0, 0);
    await page.waitForTimeout(800);
    await page.locator("[data-issues]").screenshot({ path: join(process.env.PC_SHOTS, `pc-issues-read-${theme}.png`) });
    await page.screenshot({ path: join(process.env.PC_SHOTS, `pc-overview-issues-read-${theme}.png`) });
  }
});
