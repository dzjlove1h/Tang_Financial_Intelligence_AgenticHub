const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");
const base = process.env.TEST_BASE_URL || "http://127.0.0.1:4173";
const entry = new URL(base).href;
const stage = process.argv[2] || "all";
async function run() {
  const browser = await chromium.launch({
    channel: process.env.TEST_BROWSER || "msedge",
    headless: true,
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1280, height: 850 },
    });
    const errors = [];
    page.setDefaultTimeout(5000);
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("response", (r) => {
      if (r.status() >= 400) errors.push(r.status() + " " + r.url());
    });
    const act = (name, root = page) =>
      root.locator('[data-action="' + name + '"]:visible').first();
    const click = (name) => act(name).click();
    const go = async (route) => {
      await page.goto(entry + "#/" + route);
      await page.locator("main").waitFor();
    };
    const checkText = async (selector, text) =>
      assert.ok(
        (await page.locator(selector).innerText()).includes(text),
        text,
      );
    const demo = async (settings) => {
      await click("demo");
      for (const [key, val] of Object.entries(settings))
        await page.locator('[data-setting="' + key + '"]').selectOption(val);
      await click("applyDemo");
    };
    const visibleMain = (text) => checkText("main", text);
    const press = (label) =>
      page.getByRole("button", { name: label, exact: true }).click();
    async function viewport(width, height) {
      await page.setViewportSize({ width, height });
      await page.goto(base);
      await page.locator("main").waitFor();
      assert.equal(
        await page.locator("h1").innerText(),
        width < 768 ? "内容中心" : "情报工作台",
      );
    }
    const fits = async () =>
      assert.ok(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
        "overflow at " + page.url(),
      );
    if (stage === "all" || stage === "03") {
      for (const [width, height, theme] of [
        [1585, 992, "dark"],
        [1585, 992, "warm"],
        [426, 923, "dark"],
        [426, 923, "warm"],
        [360, 800, "dark"],
        [768, 920, "warm"],
        [1280, 800, "dark"],
      ]) {
        await viewport(width, height);
        if ((await page.locator("html").getAttribute("data-theme")) !== theme)
          await click("theme");
        const sourceRows = width < 768 ? ".reading-list" : ".tasks";
        const expectedIcons = { "公众号": "wechat", X: "x", "小红书": "xiaohongshu", "抖音": "douyin" };
        for (const [name, asset] of Object.entries(expectedIcons)) {
          const label = page.locator(sourceRows + " .platform-label").filter({hasText: name}).first();
          const image = label.locator("img");
          assert.equal(await image.getAttribute("src"), "assets/platform-" + asset + ".svg");
          await image.evaluate(img => img.decode());
          assert.ok(await image.isVisible());
        }
        await fits();
        if (width < 768) {
          assert.equal(await page.locator(".bottom:visible a").count(), 3);
          await page.waitForFunction(() =>
            document.querySelector(".factory")?.naturalWidth > 0,
          );
          await click("menu");
          await checkText("dialog", "群组");
          await page.keyboard.press("Escape");
        } else
          assert.equal(await page.locator(".rail:visible nav a").count(), 10);
        if (process.env.SHOT_DIR)
          await page.screenshot({
            path: path.join(
              process.env.SHOT_DIR,
              "tang-" + width + "-" + theme + ".png",
            ),
          });
      }
      console.log(
        "03 PASS desktop, tablet, mobile, both themes and navigation",
      );
    }
    if (stage === "all" || stage === "04") {
      await viewport(1280, 810);
      const boxes = page.locator("[data-select]");
      assert.deepEqual(await page.locator(".intel-table thead th").allTextContents(),
        ["", "来源", "AI摘要", "作者", "发布时间"]);
      const medium = page.getByLabel("选择媒体");
      await medium.selectOption("小红书");
      assert.equal(await boxes.count(), 1);
      await checkText(".intel-table tbody", "小红书");
      await click("theme");
      assert.equal(await medium.inputValue(), "小红书");
      await press("企业信息源");
      await visibleMain("当前筛选下没有文章");
      await click("clear");
      assert.equal(await medium.inputValue(), "");
      await boxes.first().focus();
      await page.keyboard.press("Space");
      assert.equal(await act("analysis").isDisabled(), true);
      await visibleMain("请选择至少两篇文章");
      await boxes.nth(1).check();
      await click("theme");
      await click("analysis");
      await checkText("dialog", "航运价格周度跟踪");
      assert.equal(await page.locator(".materials li").count(), 2);
      await page.keyboard.press("Escape");
      await click("deselect");
      assert.equal(await page.locator(".bulk").count(), 0);
      await press("我的关注");
      assert.equal(await boxes.count(), 2);
      await demo({ scenario: "loading" });
      assert.equal(await page.locator(".skeleton").count(), 1);
      await demo({ scenario: "failed" });
      await click("retry");
      assert.equal(await boxes.count(), 2);
      await demo({ scenario: "empty" });
      await click("clear");
      assert.equal(await boxes.count(), 4);
      console.log("04 PASS filters, selection, analysis preview, list states");
    }
    if (stage === "all" || stage === "05-07") {
      await viewport(1280, 820);
      await go("content");
      await press("企业信息源");
      await page.locator('a[href="#/article/inventory"]').first().click();
      await click("favorite");
      const phrase = await page
        .locator('[data-paragraph="p2"]')
        .evaluate((p) => {
          const r = document.createRange();
          r.setStart(p.firstChild, 3);
          r.setEnd(p.firstChild, 16);
          const s = getSelection();
          s.removeAllRanges();
          s.addRange(r);
          return r.toString();
        });
      await page.locator('[data-action="highlight"][data-value="p2"]').click();
      assert.equal(await page.locator("dialog blockquote").innerText(), phrase);
      await page.locator("#note").fill("   ");
      await press("保存笔记");
      assert.ok(await page.locator("dialog").isVisible());
      await page.locator("#note").fill("仅本人可读的验收笔记");
      await act("theme", page.locator("dialog")).click();
      assert.equal(
        await page.locator("#note").inputValue(),
        "仅本人可读的验收笔记",
      );
      await press("保存笔记");
      await visibleMain("仅本人可读的验收笔记");
      await click("back");
      await page.waitForURL(entry + "#/content");
      assert.equal(
        await page
          .locator('[data-value="企业信息源"]')
          .getAttribute("aria-pressed"),
        "true",
      );
      await go("article/orders");
      assert.equal(await page.locator("main .summary").count(), 0);
      assert.equal(await page.locator('main a[href*="source/"]').count(), 0);
      await click("speech");
      await checkText("dialog", "语音服务待接入");
      await click("close");
      console.log(
        "05 PASS text range, note, theme draft, article variants and return",
      );
      await go("library");
      await page.locator('.story[href="#/article/inventory"]').click();
      await click("favorite");
      await go("library");
      assert.equal(
        await page.locator('.story[href="#/article/inventory"]').count(),
        0,
      );
      await page.locator('[data-action="library"][data-value="笔记"]').click();
      await page
        .locator(".story")
        .filter({ hasText: "仅本人可读的验收笔记" })
        .click();
      await page.locator("#para-p2.located").waitFor();
      assert.equal(await page.locator("mark").innerText(), phrase);
      console.log("06 PASS library, removal sync, paragraph navigation");
      await go("plaza");
      const initialCount = await page.locator(".post-card").count();
      await go("article/inventory");
      await click("share");
      await page.locator("#opinion").fill("公开的研究观点");
      await press("预览发布");
      assert.ok(
        !(await page.locator("dialog").innerText()).includes(
          "仅本人可读的验收笔记",
        ),
      );
      await press("取消");
      await go("plaza");
      assert.equal(await page.locator(".post-card").count(), initialCount);
      await go("article/inventory");
      await click("share");
      await press("预览发布");
      await page.locator("dialog a").click();
      await go("plaza");
      assert.equal(await page.locator(".post-card").count(), initialCount);
      await go("article/inventory");
      await click("share");
      await page.locator("#opinion").fill("公开的研究观点");
      await press("预览发布");
      await click("publish");
      const published = page.url();
      await visibleMain(phrase);
      assert.ok(
        !(await page.locator("main").innerText()).includes(
          "仅本人可读的验收笔记",
        ),
      );
      await click("like");
      await click("savePost");
      await page.locator("#comment").fill("核对样本口径");
      await press("提交评论");
      await page.reload();
      await visibleMain("核对样本口径");
      await visibleMain("已点赞 1");
      await visibleMain("已收藏");
      await page.locator(".quote a").click();
      await page.locator("#para-p2.located").waitFor();
      await go("library");
      await page.locator('[data-value="收藏"]').click();
      assert.equal(
        await page.locator('a.story[href="#/article/inventory"]').count(),
        0,
      );
      await visibleMain("公开的研究观点");
      await go("plaza");
      assert.equal(await page.locator(".post-card").count(), initialCount + 1);
      await click("compose");
      await page.locator("#opinion").fill("原创材料");
      await press("预览发布");
      await click("publish");
      await visibleMain("原创材料");
      await page.goto(published);
      await demo({ identity: "lin" });
      await visibleMain(phrase);
      await visibleMain("无原文访问权限");
      assert.equal(await page.locator(".quote a").count(), 0);
      await go("article/inventory");
      await visibleMain("无原文访问权限");
      assert.equal(await page.locator("[data-paragraph]").count(), 0);
      await go("source/inventory");
      await visibleMain("无原文访问权限");
      await go("post/archive");
      await visibleMain("原文已失效");
      await go("library");
      assert.ok(
        !(await page.locator("main").innerText()).includes(
          "仅本人可读的验收笔记",
        ),
      );
      await demo({ identity: "tang" });
      await page.locator('[data-value="笔记"]').click();
      await visibleMain("仅本人可读的验收笔记");
      console.log(
        "07 PASS cancel, leave, publish, original posts, interactions, refresh and quote permissions",
      );
    }
    if (stage === "all" || stage === "08") {
      await go("home");
      await page.locator(".group-jump").click();
      await page.locator('a[href="#/activity/macro"]').click();
      await visibleMain("仅群组成员可见");
      await visibleMain("引用原文");
      await go("group/shipping");
      await visibleMain("访问受限");
      await go("activity/shipping");
      await visibleMain("访问受限");
      await demo({ identity: "lin" });
      await visibleMain("引用详情");
      await demo({ identity: "tang" });
      for (const id of [
        "sources",
        "search",
        "tasks",
        "reports",
        "briefing",
        "governance",
      ]) {
        await go(id);
        await visibleMain("待接入");
      }
      assert.equal(await page.locator('a[href="#/assistant"]').count(), 0);
      console.log(
        "08 PASS group access, references, module previews",
      );
    }
    if (stage === "all" || stage === "09") {
      for (const width of [360, 768, 1280]) {
        await viewport(width, 800);
        for (const theme of ["warm", "dark"]) {
          if ((await page.locator("html").getAttribute("data-theme")) !== theme)
            await click("theme");
          for (const r of [
            "home",
            "content",
            "article/inventory",
            "library",
            "plaza",
            "post/archive",
            "groups",
            "group/shipping",
            "reports",
          ]) {
            await go(r);
            await fits();
          }
          await go("content");
          for (const scenario of ["empty", "failed", "loading", "normal"]) {
            await demo({ scenario });
            await fits();
          }
        }
      }
      await viewport(360, 780);
      await go("content");
      await press("全部");
      await page.locator(".story").last().scrollIntoViewIfNeeded();
      const position = await page.evaluate(() => scrollY);
      await page.locator(".story").last().click();
      await click("back");
      await page.waitForURL(entry + "#/content");
      await page.waitForFunction((y) => Math.abs(scrollY - y) < 5, position);
      await page.setViewportSize({ width: 360, height: 410 });
      await go("article/freight");
      await page.locator('[data-action="highlight"]').first().click();
      await page.locator("#note").fill("窄屏笔记");
      await press("保存笔记");
      await visibleMain("窄屏笔记");
      await click("note");
      await press("取消");
      const touch = await browser.newContext({
        isMobile: true,
        hasTouch: true,
        viewport: { width: 360, height: 780 },
        deviceScaleFactor: 2,
      });
      const phone = await touch.newPage();
      for (const theme of ["dark", "warm"]) {
        await phone.goto(base);
        if ((await phone.locator("html").getAttribute("data-theme")) !== theme)
          await act("theme", phone).tap();
        await phone.getByRole("button", { name: "全部", exact: true }).tap();
        await phone.locator(".reading-list article h2 a").first().tap();
        await phone.locator('[data-action="highlight"]').first().tap();
        await phone.locator("#note").fill("触控评审");
        await phone.getByRole("button", { name: "保存笔记" }).tap();
        await act("share", phone).tap();
        await phone.getByText("预览发布", { exact: true }).tap();
        await phone.getByRole("button", { name: "模拟发布" }).tap();
        await phone.locator(".quote a").tap();
        await phone.locator("#para-p1.located").waitFor();
      }
      await touch.close();
      console.log(
        "09 PASS six theme/viewport combinations, scroll restoration and reduced-height input",
      );
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
