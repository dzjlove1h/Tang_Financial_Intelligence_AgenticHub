// 真实接口逐篇核对图文阅读：只读，不触发摘要、语音等计费任务。
// 用法（先运行 scripts/run-mobile-local.ps1 启动 4173）：
//   node tests/mobile/reader-live.mjs --report ../Data_Platform/.local/reader-20261213/report.html --out .local/reader-check
//   node tests/mobile/reader-live.mjs --base http://127.0.0.1:4186 --out .local/feed-check --feed-only
// 需要 MOBILE_PLAYWRIGHT 指向 playwright 包。截图含真实文章内容，只写到 Git 忽略或本机目录，不要提交。
import assert from "node:assert/strict";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { publicationAge } from "../../web/mobile/ui.mjs";

const require = createRequire(import.meta.url);
const { chromium, devices } = require(process.env.MOBILE_PLAYWRIGHT || "playwright");
const args = Object.fromEntries(process.argv.slice(2).reduce((pairs, value, index, all) => (value.startsWith("--") ? [...pairs, [value.slice(2), all[index + 1]]] : pairs), []));
const base = args.base || "http://127.0.0.1:4173";
const out = resolve(args.out || ".local/reader-check");
const nonSpace = (value) => Array.from(value).filter((char) => !/\s/u.test(char)).length;

// ── 核验报告：每篇的标题、版本和每张图之前的非空白字符数（仅作对照，不进入产品逻辑）──
function parseReport(html) {
  const plain = html.replace(/<style[\s\S]*?<\/style>/g, "").replace(/<script[\s\S]*?<\/script>/g, "")
    .replace(/<(br|\/p|\/h\d|\/li|\/tr|\/div|\/section|\/summary)[^>]*>/g, "\n").replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, "\"").replace(/&#39;/g, "'")
    .replace(/[ \t]+/g, " ").replace(/\n\s*\n+/g, "\n");
  const sections = plain.split(/\n\s*0\d　/).slice(1);
  return sections.map((section) => {
    const [head, title] = section.split("\n").map((line) => line.trim());
    const [, author, version] = /^(.+?)　·　版本 (\d+)/.exec(head) || [];
    const figures = [...section.matchAll(/(插图|背景图) (\d+) 　(\d+) × (\d+) 微信原文与接口均在(正文首字之前|第 ([\d,]+) 个非空白字符之后)/g)]
      .map((match) => ({ kind: match[1], width: Number(match[3]), height: Number(match[4]), before: match[6] ? Number(match[6].replace(/,/g, "")) : 0 }));
    const [, chars, images] = /([\d,]+) 个字符 · (\d+) 处图片/.exec(section) || [];
    return { author, version: Number(version), title, figures, chars: Number(chars?.replace(/,/g, "")), images: Number(images), video: /视频引用/.test(section) };
  });
}

// 接口块里每个媒体块之前的正文非空白字符数。
function expectedOffsets(detail) {
  let seen = 0;
  const media = [];
  const blocks = detail.layout_source === "grouped"
    ? [...detail.content_blocks.filter((block) => block.type === "paragraph"), ...detail.content_blocks.filter((block) => block.type !== "paragraph")]
    : detail.content_blocks;
  for (const block of blocks) {
    if (block.type === "paragraph") seen += nonSpace(block.text || "");
    else media.push({ type: block.type, id: block.media_id, availability: block.availability, before: seen });
  }
  return media;
}

async function getJson(path) {
  const response = await fetch(new URL(path, base), { headers: { Accept: "application/json" } });
  assert.equal(response.status, 200, `${path} → ${response.status}`);
  return response.json();
}

// 页面里按文档顺序：每个媒体节点之前的正文非空白字符数（不计媒体说明文字）。
function domOffsets() {
  const prose = document.querySelector("#page-article .prose");
  if (!prose) return [];  // 纯图片的小红书笔记没有正文区
  const media = [];
  let seen = 0;
  const walker = document.createTreeWalker(prose, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  const inMedia = (node) => node.parentElement?.closest(".fig, .vid, .media-note, .figures-head");
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.nodeType === Node.ELEMENT_NODE && node.matches(".fig, .vid, .media-note") && !node.parentElement.closest(".fig, .vid, .media-note")) {
      media.push({ kind: node.className.split(" ")[0], id: node.dataset.mediaId || null, before: seen,
        width: Number(node.querySelector("img")?.getAttribute("width")) || null, height: Number(node.querySelector("img")?.getAttribute("height")) || null });
    } else if (node.nodeType === Node.ELEMENT_NODE && node.matches("a[data-url-text]")) {
      seen += Array.from(node.dataset.urlText).length;
    } else if (node.nodeType === Node.TEXT_NODE && !inMedia(node) && !node.parentElement.closest("a[data-url-text]")) {
      seen += Array.from(node.textContent).filter((char) => !/\s/u.test(char)).length;
    }
  }
  return media;
}

async function scrollThrough(page) {
  // 依次滚动，让懒加载的图片全部请求，并等待完成。
  const height = await page.evaluate(() => document.documentElement.scrollHeight);
  for (let y = 0; y < height; y += 600) {
    await page.evaluate((top) => window.scrollTo(0, top), y);
    await page.waitForTimeout(60);
  }
  // 版面在图片加载后可能变化：把仍未完成的图逐张滚到视口，再等待；超时记为失败而不中断整轮核对。
  for (let round = 0; round < 3; round++) {
    const pending = await page.evaluate(() => [...document.querySelectorAll("#page-article .prose img")].filter((image) => !image.complete).length);
    if (!pending) break;
    await page.evaluate(() => [...document.querySelectorAll("#page-article .prose img")].filter((image) => !image.complete)
      .forEach((image) => { image.loading = "eager"; }));
    await page.waitForFunction(() => [...document.querySelectorAll("#page-article .prose img")].every((image) => image.complete), null, { timeout: 20000 }).catch(() => {});
  }
  // 图集只预载当前与相邻页，只要求首张已加载。
  return page.evaluate(() => [...document.querySelectorAll("#page-article img")]
    .filter((image) => !image.closest(".gallery") || image === document.querySelector("#page-article .g-slide img"))
    .map((image) => ({ ok: image.complete && image.naturalWidth > 0, src: image.getAttribute("src") })));
}

const results = [];
function record(name, ok, detail) {
  results.push({ name, ok, ...detail });
  console.log(`${ok ? "✔" : "✖"} ${name}${detail?.note ? ` · ${detail.note}` : ""}`);
}

async function main() {
  await mkdir(out, { recursive: true });
  const report = args.report ? parseReport(await readFile(resolve(args.report), "utf8")) : [];
  const browser = await chromium.launch({ args: ["--no-proxy-server"] });
  const phone = { ...devices["iPhone 13"] };
  const desktop = { viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 };

  // ── 1. 信息流：一次列表请求，不逐条读详情；封面、距发布时间、图数 ──
  const context = await browser.newContext(phone);
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const requests = [];
  page.on("request", (request) => { const url = new URL(request.url()); if (url.pathname.startsWith("/v")) requests.push(url.pathname + url.search); });
  await page.goto(base, { waitUntil: "domcontentloaded" });
  await page.locator("#feed .item").nth(10).waitFor();
  await page.waitForFunction(() => [...document.querySelectorAll("#feed .thumb img")].slice(0, 4).every((image) => image.complete && image.naturalWidth > 0), null, { timeout: 20000 });
  const detailReads = requests.filter((path) => /^\/v[12]\/contents\/[^/?]+(?:\/versions\/\d+)?$/.test(path));
  const listReads = requests.filter((path) => path.startsWith("/v1/contents?"));
  record("信息流只请求列表 JSON，不逐条读取详情", detailReads.length === 0 && listReads.length >= 1, { note: `列表请求 ${listReads.length} 次，详情请求 ${detailReads.length} 次，缩略图 ${requests.filter((path) => path.includes("variant=thumbnail")).length} 张` });
  const list = (await getJson("/v1/contents?limit=50")).items;
  const rows = await page.locator("#feed .item").evaluateAll((items) => items.map((item) => ({ id: item.dataset.id, cover: item.classList.contains("has-cover"),
    now: Date.now(), age: item.querySelector(".item-age")?.textContent || "", published: item.querySelector(".item-age")?.dateTime || "",
    meta: item.querySelector(".item-meta")?.innerText.replace(/\s+/g, " ") || "", thumb: item.querySelector(".thumb img")?.getAttribute("src") || null })));
  const mismatched = rows.filter((row) => {
    const raw = list.find((entry) => entry.id === row.id);
    if (!raw) return true;
    const coverOk = Boolean(raw.cover) === row.cover && (!raw.cover || row.thumb === raw.cover.thumbnail_url);
    const precise = raw.published_at && !["year", "month", "day"].includes(raw.published_precision)
      && !(raw.platform === "wechat" && !raw.published_precision && new Date(raw.published_at).toISOString().endsWith("T16:00:00.000Z"));
    const ageOk = (precise ? Date.parse(raw.published_at) === Date.parse(row.published)
      && row.age === publicationAge(raw.published_at, row.now).label : !row.published && !row.age)
      && !/分钟(?!前)/.test(row.meta);
    const images = raw.image_count > 0 ? row.meta.includes(`${raw.image_count} 图`) : !/\d+ 图/.test(row.meta);
    return !(coverOk && ageOk && images);
  });
  record("信息流卡片的封面缩略图、距发布时间和图数与接口一致", mismatched.length === 0, { note: `核对 ${rows.length} 行，不一致 ${mismatched.length} 行`, mismatched });
  await page.screenshot({ path: join(out, "feed-mobile-light.png") });
  if (process.argv.includes("--feed-only")) {
    await context.close();
    return finish(browser, errors);
  }

  // ── 2. 逐篇核对：报告中的 8 篇 + 小红书图集、grouped、缺正文、纯文本 ──
  const pick = (predicate) => list.find(predicate);
  const targets = report.map((entry) => ({ entry, raw: pick((item) => item.author_name === entry.author && item.title === entry.title) }));
  const extras = [
    ["小红书图集（gallery）", pick((item) => item.platform === "xiaohongshu" && item.image_count > 0)],
    ["历史分组配图（grouped，引用状态）", pick((item) => item.content_status === "partial" && item.ready_media_count === 0 && item.image_count > 0)],
    ["缺失正文（missing）", pick((item) => item.content_status === "missing")],
    ["纯文本、无封面", pick((item) => !item.cover && item.image_count === 0 && item.body_chars > 500)],
  ];
  for (const { entry, raw } of targets) {
    if (!raw) { record(`《${entry.title}》在信息流中`, false, { note: "未在前 50 条找到" }); continue; }
    const detail = await getJson(`/v2/contents/${raw.id}`);
    const versioned = await getJson(`/v2/contents/${raw.id}/versions/${detail.version}`);
    const api = expectedOffsets(detail);
    await page.goto(`${base}/#/a/${raw.id}`);
    await page.locator("#page-article .end").waitFor();
    const images = await scrollThrough(page);
    const dom = await page.evaluate(domOffsets);
    const head = await page.locator("#page-article .fig.head").count();
    const reportBefore = entry.figures.map((figure) => figure.before);
    const apiImages = api.filter((media) => media.type === "image");
    const domImages = dom.filter((media) => media.kind === "fig");
    const chars = nonSpace(detail.body_text);
    const checks = {
      version: detail.version === entry.version,
      versionedSame: JSON.stringify(versioned.content_blocks) === JSON.stringify(detail.content_blocks),
      length: Array.from(detail.body_text).length === entry.chars,
      imageCount: apiImages.length === entry.images,
      apiMatchesReport: JSON.stringify(apiImages.map((media) => media.before)) === JSON.stringify(reportBefore),
      domMatchesApi: JSON.stringify(dom.map((media) => [media.id, media.before])) === JSON.stringify(api.map((media) => [media.id, media.before])),
      sizes: domImages.every((media, index) => media.width === entry.figures[index]?.width && media.height === entry.figures[index]?.height),
      loaded: images.every((image) => image.ok),
      headImage: head === (detail.cover?.source === "original" && !detail.cover.repeated_in_body ? 1 : 0),
      noDuplicateCover: !detail.cover || detail.cover.repeated_in_body || !dom.some((media) => media.id === detail.cover.media_id),
      video: entry.video === dom.some((media) => media.kind === "media-note" || media.kind === "vid"),
    };
    const ok = Object.values(checks).every(Boolean);
    record(`《${entry.title.slice(0, 24)}》v${detail.version} 封面、正文与 ${apiImages.length} 处图位置`, ok, {
      note: `${Array.from(detail.body_text).length} 字符 · 图前字数 ${domImages.map((media) => media.before).join("/")}${ok ? "" : ` · ${Object.entries(checks).filter(([, value]) => !value).map(([key]) => key).join(",")}`}`,
      id: raw.id, checks, reportBefore, domBefore: domImages.map((media) => media.before), nonSpace: chars,
    });
  }
  for (const [label, raw] of extras) {
    if (!raw) { record(label, false, { note: "未找到样本" }); continue; }
    const detail = await getJson(`/v2/contents/${raw.id}`);
    await page.goto(`${base}/#/a/${raw.id}`);
    await page.locator("#page-article .end").waitFor();
    const images = await scrollThrough(page);
    const dom = await page.evaluate(domOffsets);
    const state = await page.evaluate(() => ({
      gallery: document.querySelectorAll("#page-article .g-slide").length,
      groupHead: document.querySelector("#page-article .figures-head")?.textContent || null,
      empty: document.querySelector("#page-article .prose .state")?.innerText.replace(/\s+/g, " ") || null,
      notes: [...document.querySelectorAll("#page-article .media-note b")].map((node) => node.textContent),
      paragraphs: document.querySelectorAll("#page-article .prose p").length,
      mediaTotal: [...document.querySelectorAll("#page-article .prose .fig, #page-article .prose .vid, #page-article .prose .media-note")].reduce((sum, node) => sum + Number(node.dataset.count || 1), 0),
    }));
    let ok = images.every((image) => image.ok);
    if (detail.layout_source === "grouped" && raw.platform === "xiaohongshu") ok &&= state.gallery === detail.content_blocks.filter((block) => block.type === "image").length;
    else if (detail.layout_source === "grouped") ok &&= Boolean(state.groupHead) && state.mediaTotal === detail.content_blocks.filter((block) => block.type !== "paragraph").length
      && dom.every((media) => media.before === dom[0].before);
    if (detail.content_status === "missing") ok &&= Boolean(state.empty);
    record(`${label}《${(detail.title || "").slice(0, 20)}》`, ok, { note: `${detail.layout_source} · ${JSON.stringify(state)}`, id: raw.id });
  }
  await context.close();

  // ── 3. 截图：手机与桌面，浅色与深色 ──
  const shots = [
    ["huiquan", targets.find((target) => target.entry.title.includes("2000倍"))?.raw?.id],
    ["fengxian-table", targets.find((target) => target.entry.author === "风险视界")?.raw?.id],
    ["chuangyebang-video", targets.find((target) => target.entry.author === "创业邦")?.raw?.id],
    ["grouped", extras[1][1]?.id], ["missing", extras[2][1]?.id], ["xiaohongshu", extras[0][1]?.id],
  ];
  for (const [device, options] of [["mobile", phone], ["desktop", desktop]]) {
    for (const theme of ["light", "dark"]) {
      const shotContext = await browser.newContext(options);
      await shotContext.addInitScript((value) => localStorage.setItem("lingkuan.mobile.appearance.v1", JSON.stringify({ theme: value })), theme);
      const shot = await shotContext.newPage();
      shot.on("pageerror", (error) => errors.push(error.message));
      await shot.goto(base, { waitUntil: "domcontentloaded" });
      await shot.locator("#feed .item").nth(6).waitFor();
      await shot.waitForTimeout(1200);
      await shot.screenshot({ path: join(out, `feed-${device}-${theme}.png`) });
      for (const [name, id] of shots) {
        if (!id) continue;
        await shot.goto(`${base}/#/a/${id}`);
        await shot.locator("#page-article .end").waitFor();
        await shot.waitForTimeout(1200);
        await shot.screenshot({ path: join(out, `${name}-${device}-${theme}-top.png`) });
        const focus = name === "fengxian-table" ? ".table-wrap" : name === "chuangyebang-video" ? ".media-note.video" : name === "grouped" ? ".figures-head" : name === "huiquan" ? ".fig:not(.head) >> nth=1" : null;
        if (focus && await shot.locator(`#page-article ${focus}`).count()) {
          await shot.locator(`#page-article ${focus}`).first().evaluate((node) => node.scrollIntoView({ block: "center" }));
          await shot.waitForTimeout(900);
          await shot.screenshot({ path: join(out, `${name}-${device}-${theme}-detail.png`) });
        }
      }
      // 长图查看：点开汇圈天眼的 1080×1990 长图
      if (theme === "light" && shots[0][1]) {
        await shot.goto(`${base}/#/a/${shots[0][1]}`);
        const tall = shot.locator('#page-article .fig img[height="1990"]').first();
        await tall.scrollIntoViewIfNeeded();
        await tall.click();
        await shot.locator("#viewer .v-img").waitFor();
        await shot.waitForFunction(() => document.querySelector("#viewer .v-img").complete);
        await shot.screenshot({ path: join(out, `viewer-long-${device}.png`) });
        const before = await shot.evaluate(() => window.scrollY);
        await shot.goBack();
        await shot.waitForFunction(() => !document.querySelector("#viewer").open);
        const after = await shot.evaluate(() => ({ y: window.scrollY, hash: location.hash }));
        record(`长图查看（${device}）：返回键只关闭查看器，阅读位置不变`, Math.abs(after.y - before) < 4 && after.hash.startsWith("#/a/"), { note: JSON.stringify({ before, ...after }) });
      }
      await shotContext.close();
    }
  }
  await finish(browser, errors);
}

async function finish(browser, errors) {
  record("页面没有未捕获的脚本错误", errors.length === 0, { note: errors.slice(0, 3).join(" | ") });
  await browser.close();
  await writeFile(join(out, "results.json"), JSON.stringify(results, null, 2));
  const failed = results.filter((result) => !result.ok);
  console.log(`\n${results.length - failed.length}/${results.length} 项通过 · 截图与结果在 ${out}`);
  process.exitCode = failed.length ? 1 : 0;
}

await main();
