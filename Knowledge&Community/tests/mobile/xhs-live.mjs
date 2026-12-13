// 小红书图集阅读：真实接口逐项验收。只读，不触发摘要、语音等计费任务。
// 用法（先运行 scripts/run-mobile-local.ps1 启动 4173）：
//   node tests/mobile/xhs-live.mjs --out .local/xhs-check
// 需要 MOBILE_PLAYWRIGHT 指向 playwright 包。截图含真实内容，只写到本机目录，不要提交。
import { mkdir, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";

const require = createRequire(import.meta.url);
const { chromium, devices } = require(process.env.MOBILE_PLAYWRIGHT || "playwright");
const args = Object.fromEntries(process.argv.slice(2).reduce((pairs, value, index, all) => (value.startsWith("--") ? [...pairs, [value.slice(2), all[index + 1]]] : pairs), []));
const base = args.base || "http://127.0.0.1:4173";
const out = resolve(args.out || ".local/xhs-check");
const MEMORY_KEY = "lingkuan.mobile.gallery.v1";

const results = [];
function record(name, ok, note = "", extra = {}) {
  results.push({ name, ok, note, ...extra });
  console.log(`${ok ? "✔" : "✖"} ${name}${note ? ` · ${note}` : ""}`);
}

async function getJson(path) {
  const response = await fetch(new URL(path, base), { headers: { Accept: "application/json" } });
  if (response.status !== 200) throw new Error(`${path} → ${response.status}`);
  return response.json();
}

// 当前停在哪一张：以与视口左缘对齐的那一页为准，页码、圆点、图片地址分别读出来对照。
const galleryState = (page) => page.evaluate(() => {
  const viewport = document.querySelector(".g-viewport")?.getBoundingClientRect();
  const slides = [...document.querySelectorAll(".g-slide")];
  const visible = viewport ? slides.findIndex((slide) => Math.abs(slide.getBoundingClientRect().left - viewport.left) < 2) : -1;
  const dots = [...document.querySelectorAll(".g-dots i")];
  const win = document.querySelector(".g-dots-win")?.getBoundingClientRect();
  const shown = win ? dots.filter((dot) => {
    const rect = dot.getBoundingClientRect();
    return Number(dot.style.getPropertyValue("--s")) > 0 && rect.left >= win.left - 1 && rect.right <= win.right + 1;
  }).length : 0;
  return {
    count: document.querySelector(".g-count")?.textContent || null, visible, dotOn: dots.findIndex((dot) => dot.classList.contains("on")), dotsShown: shown,
    src: slides[visible]?.querySelector("img")?.getAttribute("src") || null, state: slides[visible]?.dataset.state || null,
    viewer: document.querySelector("#viewer").open, viewerCount: document.querySelector(".v-count")?.textContent || "", y: Math.round(scrollY),
  };
});

// 等吸附动画结束：轨道上没有进行中的过渡，且有一页与视口左缘对齐。
const settle = (page) => page.waitForFunction(() => {
  const viewport = document.querySelector(".g-viewport").getBoundingClientRect();
  const track = document.querySelector(".g-track");
  return !track.getAnimations().length && [...document.querySelectorAll(".g-slide")].some((slide) => Math.abs(slide.getBoundingClientRect().left - viewport.left) < 0.5);
}, null, { timeout: 3000 });

// 舞台与当前图的几何：object-fit 必须是 contain，图片盒与舞台重合（不溢出即不裁剪），并给出实际显示尺寸。
const geometry = (page) => page.evaluate(() => {
  const stage = document.querySelector(".g-stage").getBoundingClientRect();
  const viewport = document.querySelector(".g-viewport").getBoundingClientRect();
  const slide = [...document.querySelectorAll(".g-slide")].find((node) => Math.abs(node.getBoundingClientRect().left - viewport.left) < 2);
  const image = slide?.querySelector("img");
  if (!image || !image.naturalWidth) return null;
  const box = image.getBoundingClientRect();
  const scale = Math.min(box.width / image.naturalWidth, box.height / image.naturalHeight);
  return {
    fit: getComputedStyle(image).objectFit, natural: [image.naturalWidth, image.naturalHeight], box: [box.left, box.top, box.right, box.bottom].map(Math.round), stageBox: [stage.left, stage.top, stage.right, stage.bottom].map(Math.round),
    shown: [Math.round(image.naturalWidth * scale), Math.round(image.naturalHeight * scale)],
    inside: box.left >= stage.left - 0.5 && box.right <= stage.right + 0.5 && box.top >= stage.top - 0.5 && box.bottom <= stage.bottom + 0.5,
    stage: [Math.round(stage.width), Math.round(stage.height)],
  };
});

async function swipe(page, cdp, from, to, steps = 8) {
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: from[0], y: from[1] }] });
  for (let step = 1; step <= steps; step++) {
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: from[0] + ((to[0] - from[0]) * step) / steps, y: from[1] + ((to[1] - from[1]) * step) / steps }] });
    await page.waitForTimeout(16);
  }
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
}

async function openNote(context, id, { fresh = true } = {}) {
  const page = await context.newPage();
  page.errors = [];
  page.on("pageerror", (error) => page.errors.push(error.message));
  await page.goto(`${base}/#/a/${id}`, { waitUntil: "domcontentloaded" });
  if (fresh) {
    await page.evaluate((key) => localStorage.removeItem(key), MEMORY_KEY);
    await page.reload({ waitUntil: "domcontentloaded" });
  }
  await page.locator(".g-slide[data-state=loaded]").first().waitFor({ timeout: 15000 });
  return page;
}

const theme = (page, value) => page.evaluate((next) => document.dispatchEvent(new CustomEvent("theme-change", { detail: next })), value);

async function main() {
  await mkdir(out, { recursive: true });
  const shot = (page, name, options = {}) => page.screenshot({ path: join(out, `${name}.png`), ...options });
  const notes = (await getJson("/v1/contents?limit=50&platform=xiaohongshu")).items;
  const target = notes.find((item) => item.image_count > 1);
  if (!target) throw new Error("前 50 条小红书内容里没有多图帖子");
  const detail = await getJson(`/v2/contents/${target.id}`);
  const images = detail.content_blocks.filter((block) => block.type === "image");
  const urls = images.map((block) => block.url);
  const total = images.length;
  console.log(`验收帖子：《${detail.title}》 ${detail.author_name} · ${total} 张图 · 正文 ${detail.body_chars} 字 · ${detail.layout_source} · 封面 ${detail.cover?.source}${detail.cover?.repeated_in_body ? "（在正文中重复）" : ""}`);

  const browser = await chromium.launch({ args: ["--no-proxy-server"] });
  const errors = [];
  try {
    // ── 1. 信息流点开即进入图集 ──
    const phone = await browser.newContext(devices["iPhone 13"]);
    let page = await phone.newPage();
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(base, { waitUntil: "domcontentloaded" });
    await page.locator("#channels").getByRole("button", { name: "小红书", exact: true }).click();
    const card = page.locator(`#feed .item[data-id="${target.id}"]`);
    await card.waitFor({ timeout: 15000 });
    await card.click();
    await page.locator(".g-slide[data-state=loaded]").first().waitFor({ timeout: 15000 });
    const entered = await page.evaluate(() => ({ hash: location.hash, note: document.querySelector("#page-article").classList.contains("xhs-note"),
      stacked: document.querySelectorAll("#page-article .prose img, #page-article .fig").length, who: document.querySelector(".topbar .who").innerText.replace(/\s+/g, " ") }));
    record("点击信息流帖子直接进入图集阅读", entered.hash === `#/a/${target.id}` && entered.note && entered.stacked === 0, `顶栏：${entered.who}`);
    await page.close();

    // ── 2–4. 手机：触摸滑动逐张翻完，页码 / 圆点 / 图片地址同步；纵向滑动仍滚动页面；滑动不打开大图 ──
    page = await openNote(phone, target.id);
    await page.evaluate((key) => localStorage.removeItem(key), MEMORY_KEY);
    await shot(page, "xhs-mobile-light-top");
    const cdp = await phone.newCDPSession(page);
    const box = await page.locator(".g-viewport").boundingBox();
    const cy = box.y + box.height / 2;
    const left = [box.x + box.width * 0.82, cy];
    const right = [box.x + box.width * 0.18, cy];
    const seen = [];
    const geometries = [];
    let synced = true;
    let first = await galleryState(page);
    seen.push(first.src);
    synced &&= first.count === `1/${total}` && first.visible === 0 && first.dotOn === 0 && first.src === urls[0];
    geometries.push(await geometry(page));
    for (let at = 1; at < total; at++) {
      await swipe(page, cdp, left, right);
      await settle(page);
      await page.locator(".g-slide").nth(at).locator("img").waitFor({ timeout: 10000 });
      await page.waitForFunction((index) => document.querySelectorAll(".g-slide")[index].dataset.state !== "loading", at, { timeout: 15000 });
      const state = await galleryState(page);
      seen.push(state.src);
      synced &&= state.count === `${at + 1}/${total}` && state.visible === at && state.dotOn === at && state.src === urls[at] && !state.viewer;
      if (at === 6) await shot(page, "xhs-mobile-light-7");
      geometries.push(await geometry(page));
    }
    const last = await galleryState(page);
    record(`手机触摸滑动：不进全屏从第 1 张翻到第 ${total} 张`, synced && last.count === `${total}/${total}`, `每一页的页码、高亮圆点、显示图片与接口顺序一致；圆点同时显示 ${last.dotsShown} 颗`);
    record("滑动不会误判为点击放大", !last.viewer);
    await swipe(page, cdp, left, right);
    await page.waitForTimeout(500);
    const edge = await galleryState(page);
    record("最后一张继续左滑停在末页（首尾不循环）", edge.count === `${total}/${total}` && edge.visible === total - 1);
    const beforeY = await page.evaluate(() => scrollY);
    await swipe(page, cdp, [box.x + box.width / 2, cy + 160], [box.x + box.width / 2, cy - 160]);
    await page.waitForTimeout(500);
    const vertical = await galleryState(page);
    record("纵向滑动正常滚动详情页，不翻页", vertical.y > beforeY + 100 && vertical.count === edge.count, `页面下移 ${vertical.y - beforeY}px`);
    await shot(page, "xhs-mobile-light-info");
    await page.evaluate(() => scrollTo(0, 0));

    // 圆点上限与动态窗口
    record("圆点为动态窗口，最多同时显示 7 颗", first.dotsShown <= 7 && last.dotsShown <= 7 && first.dotsShown > 0, `首页 ${first.dotsShown} 颗，末页 ${last.dotsShown} 颗`);

    // ── 6. 不裁剪、不变形、不重复，封面不另外展示 ──
    const unique = new Set(seen).size === total && seen.every((src, at) => src === urls[at]);
    const noCrop = geometries.every((item) => item && item.fit === "contain" && item.inside);
    const sizes = [...new Set(geometries.map((item) => `${item.natural.join("×")} → ${item.shown.join("×")}`))];
    const extra = await page.evaluate(() => document.querySelectorAll("#page-article img:not(.g-img)").length);
    const bad = geometries.map((item, at) => (item && item.fit === "contain" && item.inside ? null : { at: at + 1, item })).filter(Boolean);
    record("图片完整显示、不变形（object-fit: contain，图片盒不超出舞台）", noCrop, `实际像素与显示尺寸：${sizes.join("；")}；舞台 ${geometries[0].stage.join("×")}${bad.length ? `；异常 ${JSON.stringify(bad)}` : ""}`);
    record(`${total} 张图各出现一次且顺序与 content_blocks 一致，封面不重复展示`, unique && extra === 0, `图集外图片 ${extra} 张`);

    // ── 7. 纯图片帖子不出现正文缺失提示 ──
    const text = await page.locator("#page-article .article").innerText();
    record("纯图片帖子不出现「暂无正文」类提示", !/暂无|没有留存|正文缺失/.test(text) && (await page.locator("#page-article .state").count()) === 0,
      detail.body_chars ? "" : "该帖正文为 0 字");

    // ── 5. 全屏：放大、翻页、退出后回到同一张；返回键只关查看器 ──
    await page.evaluate((key) => localStorage.removeItem(key), MEMORY_KEY);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator(".g-slide[data-state=loaded]").first().waitFor();
    for (let step = 0; step < 4; step++) { await swipe(page, cdp, left, right); await settle(page); }
    await page.locator(".g-viewport").tap();
    await page.locator("#viewer[open]").waitFor();
    const opened = await galleryState(page);
    await page.locator(".v-zoom").click();
    await page.waitForTimeout(200);
    const zoomed = await page.evaluate(() => ({ zoomed: document.querySelector(".v-stage").classList.contains("zoomed"), width: Math.round(document.querySelector(".v-img").getBoundingClientRect().width), screen: innerWidth }));
    await shot(page, "xhs-viewer-zoom-mobile");
    await page.locator(".v-zoom").click();
    const unzoomed = await page.evaluate(() => document.querySelector(".v-stage").classList.contains("zoomed"));
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("ArrowRight");
    const inViewer = await galleryState(page);
    await page.locator(".v-close").click();
    await page.waitForTimeout(300);
    const afterClose = await galleryState(page);
    record("全屏预览从当前图打开，可放大、还原", opened.viewerCount === `5 / ${total}` && zoomed.zoomed && zoomed.width > zoomed.screen && !unzoomed, `放大后图宽 ${zoomed.width}px（屏宽 ${zoomed.screen}px）`);
    record("全屏内翻页后退出，图集回到同一张", inViewer.viewerCount === `7 / ${total}` && afterClose.count === `7/${total}` && afterClose.visible === 6 && !afterClose.viewer);
    await page.locator(".g-viewport").tap();
    await page.locator("#viewer[open]").waitFor();
    await page.keyboard.press("ArrowRight");
    await page.goBack();
    await page.waitForTimeout(400);
    const afterBack = await galleryState(page);
    record("系统返回键只关闭全屏，停在全屏里看到的那张", !afterBack.viewer && afterBack.count === `8/${total}` && (await page.evaluate(() => location.hash)) === `#/a/${target.id}`);

    // 记忆：按文章 ID 与版本
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator(".g-slide[data-state=loaded]").first().waitFor();
    const restored = await galleryState(page);
    const memory = await page.evaluate((key) => Object.keys(JSON.parse(localStorage.getItem(key) || "{}")), MEMORY_KEY);
    record("重新打开回到上次看到的图片（按文章 ID@版本记忆）", restored.count === `8/${total}` && memory.includes(`${target.id}@${detail.version}`), `记忆键 ${target.id.slice(0, 8)}…@${detail.version}`);

    // 深色主题
    await page.evaluate((key) => localStorage.removeItem(key), MEMORY_KEY);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator(".g-slide[data-state=loaded]").first().waitFor();
    await theme(page, "dark");
    await page.waitForTimeout(300);
    await shot(page, "xhs-mobile-dark-top");
    const darkStage = await page.evaluate(() => getComputedStyle(document.querySelector(".g-stage")).backgroundColor);
    await page.evaluate(() => scrollTo(0, document.querySelector(".note-info").offsetTop - 120));
    await page.waitForTimeout(200);
    await shot(page, "xhs-mobile-dark-info");
    await theme(page, "light");
    await page.waitForTimeout(200);
    const lightStage = await page.evaluate(() => getComputedStyle(document.querySelector(".g-stage")).backgroundColor);
    record("深色、浅色主题下舞台与信息区随主题切换", darkStage !== lightStage, `浅色 ${lightStage} / 深色 ${darkStage}`);
    errors.push(...page.errors);
    await phone.close();

    // ── 3. 电脑：箭头、拖动、方向键、触控板；首尾状态 ──
    const desk = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    page = await openNote(desk, target.id);
    const nav = async () => page.evaluate(() => ({ prev: document.querySelector(".g-prev").disabled, next: document.querySelector(".g-next").disabled,
      visible: getComputedStyle(document.querySelector(".g-next")).display !== "none", autoplay: false }));
    const startNav = await nav();
    await page.locator(".g-stage").hover();
    await page.waitForTimeout(250);
    await shot(page, "xhs-desktop-light");
    await page.locator(".g-next").click();
    await settle(page);
    const byArrow = await galleryState(page);
    await page.waitForTimeout(3500);
    const noAutoplay = await galleryState(page);
    const area = await page.locator(".g-viewport").boundingBox();
    await page.mouse.move(area.x + area.width * 0.7, area.y + area.height / 2);
    await page.mouse.down();
    for (let step = 1; step <= 12; step++) await page.mouse.move(area.x + area.width * (0.7 - 0.04 * step), area.y + area.height / 2, { steps: 2 });
    await page.mouse.up();
    await settle(page);
    const byDrag = await galleryState(page);
    await page.mouse.move(area.x + area.width * 0.4, area.y + area.height / 2);
    await page.mouse.down();
    for (let step = 1; step <= 3; step++) await page.mouse.move(area.x + area.width * (0.4 + 0.01 * step), area.y + area.height / 2);
    await page.mouse.up();
    await settle(page);
    const shortDrag = await galleryState(page);
    await page.keyboard.press("ArrowRight");
    await settle(page);
    const byKey = await galleryState(page);
    await page.keyboard.press("ArrowLeft");
    await settle(page);
    const byKeyBack = await galleryState(page);
    for (let step = 0; step < total; step++) await page.keyboard.press("ArrowRight");
    await page.waitForTimeout(500);
    const end = await galleryState(page);
    const endNav = await nav();
    record("电脑：首张时左箭头隐藏，末张时右箭头隐藏", startNav.prev && !startNav.next && startNav.visible && endNav.next && !endNav.prev && end.count === `${total}/${total}`);
    record("电脑：点击箭头翻页，且不自动轮播", byArrow.count === `2/${total}` && noAutoplay.count === `2/${total}`, "停留 3.5 秒页码不变");
    record("电脑：鼠标按住拖动翻页，轻微拖动回弹不翻页、不打开大图", byDrag.count === `3/${total}` && shortDrag.count === `3/${total}` && !shortDrag.viewer,
      JSON.stringify({ byDrag: [byDrag.count, byDrag.viewer], shortDrag: [shortDrag.count, shortDrag.viewer] }));
    record("电脑：左右方向键翻页", byKey.count === `4/${total}` && byKeyBack.count === `3/${total}`, JSON.stringify([byKey.count, byKeyBack.count]));
    await page.locator(".g-viewport").click();
    await page.locator("#viewer[open]").waitFor();
    await page.keyboard.press("ArrowLeft");
    await page.keyboard.press("Escape");
    await page.waitForTimeout(300);
    const deskViewer = await galleryState(page);
    record("电脑：单击打开全屏，Esc 退出后回到全屏里的那一张", deskViewer.count === `${total - 1}/${total}` && !deskViewer.viewer);
    const deskGeometry = await geometry(page);
    await theme(page, "dark");
    await page.locator(".g-stage").hover();
    await page.waitForTimeout(250);
    await shot(page, "xhs-desktop-dark");
    await theme(page, "light");
    errors.push(...page.errors);
    record("电脑：图片完整显示在舞台内", deskGeometry.fit === "contain" && deskGeometry.inside, `舞台 ${deskGeometry.stage.join("×")}，图片 ${deskGeometry.shown.join("×")}`);
    await desk.close();

    // 平板
    const tablet = await browser.newContext(devices["iPad Mini"]);
    page = await openNote(tablet, target.id);
    const tabletCdp = await tablet.newCDPSession(page);
    const tbox = await page.locator(".g-viewport").boundingBox();
    await swipe(page, tabletCdp, [tbox.x + tbox.width * 0.8, tbox.y + tbox.height / 2], [tbox.x + tbox.width * 0.2, tbox.y + tbox.height / 2]);
    await settle(page);
    const tabletState = await galleryState(page);
    const tabletGeometry = await geometry(page);
    await shot(page, "xhs-tablet-light");
    record("平板：触摸滑动翻页、图片完整显示、无箭头", tabletState.count === `2/${total}` && tabletGeometry.inside && (await page.locator(".g-next").isVisible()) === false,
      `舞台 ${tabletGeometry.stage.join("×")}，图片 ${tabletGeometry.shown.join("×")} ${JSON.stringify([tabletState.count, tabletGeometry.inside, await page.locator(".g-next").isVisible()])}`);
    errors.push(...page.errors);
    await tablet.close();

    // ── 9. 其他平台保持原有阅读方式 ──
    const pick = async (platform, test) => (await getJson(`/v1/contents?limit=20&platform=${platform}`)).items.find(test);
    const others = [
      ["公众号", await pick("wechat", (item) => item.image_count > 0 && item.content_status === "ready"), async (p) => (await p.locator(".prose .fig").count()) > 0 && (await p.locator(".prose p").count()) > 3],
      ["X", await pick("x", (item) => item.body_chars > 0), async (p) => (await p.locator(".prose p").count()) > 0],
      ["抖音", await pick("douyin", (item) => item.video_count > 0), async (p) => (await p.locator(".media-note.hero, .vid.hero").count()) === 1],
    ];
    const other = await browser.newContext(devices["iPhone 13"]);
    for (const [label, item, check] of others) {
      if (!item) { record(`${label}：原有阅读方式不变`, true, "本机中台没有该平台内容，跳过"); continue; }
      const p = await other.newPage();
      p.on("pageerror", (error) => errors.push(error.message));
      await p.goto(`${base}/#/a/${item.id}`, { waitUntil: "domcontentloaded" });
      await p.locator("#page-article .end").waitFor({ timeout: 15000 });
      const ok = (await p.locator(".gallery").count()) === 0 && !(await p.evaluate(() => document.querySelector("#page-article").classList.contains("xhs-note"))) && await check(p);
      record(`${label}：原有阅读方式不变（无图集）`, ok, `《${item.title.slice(0, 18)}》`);
      await p.screenshot({ path: join(out, `${{ 公众号: "wechat", X: "x", 抖音: "douyin" }[label]}-unchanged-mobile.png`) });
      await p.close();
    }
    await other.close();
    record("页面没有未捕获的脚本错误", errors.length === 0, errors.slice(0, 3).join(" | "));
  } finally {
    await browser.close();
  }
  await writeFile(join(out, "results.json"), JSON.stringify(results, null, 2));
  const passed = results.filter((item) => item.ok).length;
  console.log(`\n${passed}/${results.length} 项通过 · 截图与结果在 ${out}`);
  if (passed !== results.length) process.exitCode = 1;
}

await main();
