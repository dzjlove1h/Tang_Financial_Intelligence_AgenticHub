const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { randomUUID } = require("node:crypto");
const path = require("node:path");
const { chromium } = require("playwright");

async function main() {
  const org = "acceptance-" + randomUUID();
  const token = execFileSync("docker", ["compose","run","--rm","--no-deps","-T","migrate",
    "python","-m","app.identity","--org",org,"--name","UI test","--role","admin"], {encoding:"utf8"}).trim();
  const browser = await chromium.launch({ channel: process.env.TEST_BROWSER || "msedge", headless:true });
  try {
    const page = await browser.newPage({ viewport:{width:1280,height:840} });
    const issues = [];
    page.on("pageerror", error => issues.push(error.message));
    await page.goto((process.env.TEST_BASE_URL || "http://127.0.0.1:18761")+"/ui/");
    await page.locator("#key").fill(token);
    await page.getByRole("button",{name:"进入工作台"}).click();
    await page.getByText("批量导入",{exact:true}).click();
    await page.locator("#batch input").setInputFiles(path.resolve("docs/初始关注文档.json"));
    await page.locator("#batch select").selectOption("personal");
    await page.getByRole("button",{name:"预览文件"}).click();
    await page.waitForSelector("#confirm:visible");
    assert.equal(await page.locator(".preview-row").count(),94);
    assert.equal(await page.locator("#list article").count(),0);
    await page.getByRole("button",{name:"确认导入有效行"}).click();
    await page.waitForFunction(()=>document.querySelectorAll("#list article").length===94);
    await page.getByRole("button",{name:"预览文件"}).click();
    await page.waitForFunction(()=>document.querySelector("#preview").textContent.includes("已有来源"));
    assert.equal(await page.locator(".preview-row").filter({hasText:"已有来源"}).count(),94);
    await page.locator("#platform").selectOption("xiaohongshu");
    assert.equal(await page.locator("#list article").count(),1);
    await page.setViewportSize({width:360,height:800});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth),true);
    assert.deepEqual(issues,[]);
    console.log("PASS 94-row preview, confirm, replay, platform filter and mobile layout");
  } finally {
    await browser.close();
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
