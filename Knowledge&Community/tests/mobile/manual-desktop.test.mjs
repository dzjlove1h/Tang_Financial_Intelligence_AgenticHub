import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { test } from "node:test";

const { chromium } = createRequire(import.meta.url)(process.env.MOBILE_PLAYWRIGHT || "playwright");
const id = randomUUID();
const root = "/v2/contents/" + id + "/versions/2/analysis/manual";
const session = { session_id: randomUUID(), csrf_token: randomUUID(), nickname: "测试成员", role: "admin" };
const text = "订单回暖带动第三季度营收增长，出口业务仍受汇率波动影响。";
const article = { id, version: 2, platform: "wechat", title: "出口订单与汇率风险",
  author_name: "合成研究组", published_at: "2026-12-14T00:00:00Z", content_status: "ready",
  body_chars: 72, summary_status: "succeeded",
  content_blocks: [{ type: "paragraph", id: "p1", style: "body", text },
    { type: "paragraph", id: "p2", style: "body", text: "本季度营业收入约为 1,200 万元，毛利率同比增长 3.8 个百分点。" }] };
const status = { mode: "manual", automatic: false, version: 2, images: [], videos: [],
  revision: null, job: null, speech_available: false, image_export: false, video_export: false };
const estimate = { plan_hash: "0".repeat(64), cost_ceiling_cny: "0.300000", models: ["deepseek-flash"],
  blocked: "manual_cloud_disabled", estimated_calls: 1, cached_images: 0, new_images: 0, clips: 0, reused_videos: 0 };

async function listen(server) {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return server.address().port;
}

async function gateway(t) {
  const calls = [];
  const stub = createServer((req, res) => {
    res.setHeader("Content-Type", "application/json");
    const reply = data => res.end(JSON.stringify(data));
    if (req.headers.cookie !== "tang_session=test-only") { res.statusCode = 401; return reply({}); }
    if (req.url === "/v1/auth/session") return reply(session);
    calls.push([req.url, req.method, req.headers["x-session-id"] === session.session_id,
      req.headers["x-csrf-token"] === session.csrf_token, Boolean(req.headers.authorization)]);
    if (req.url.startsWith("/v1/contents?")) return reply({ items: [article] });
    if (req.url === "/v2/contents/" + id) return reply(article);
    if (req.url === root) return reply(status);
    if (req.url === root + "/estimate") return reply(estimate);
    if (req.url.endsWith("/processing")) return reply({ input_content_version: 2, summary: "原版摘要，已发布。" });
    res.statusCode = 404;
    reply({});
  });
  const upstream = "http://127.0.0.1:" + await listen(stub);
  t.after(() => { stub.closeAllConnections(); stub.close(); });
  const reserve = createServer();
  const port = await listen(reserve);
  await new Promise(resolve => reserve.close(resolve));
  const proc = spawn(process.execPath, ["scripts/serve-members.mjs"], {
    env: { SystemRoot: process.env.SystemRoot, MEMBER_PORT: String(port), MEMBER_LOCAL: "1",
      MEMBER_READER: "pc", READER_FUSION: "manual", MEMBER_UPSTREAM: upstream }, windowsHide: true
  });
  t.after(() => proc.kill());
  await Promise.race([once(proc.stdout, "data"), once(proc, "exit").then(() => { throw Error("gateway failed"); })]);
  return { base: "http://localhost:" + port, calls };
}

test("G8 PC member gateway denies anonymous access, worker controls and unlisted assets", async t => {
  const { base, calls } = await gateway(t);
  const entry = await fetch(base, { redirect: "manual" });
  assert.equal(entry.status, 302);
  assert.equal(entry.headers.get("location"), "/ui/account.html?reader=1");
  assert.equal((await fetch(base + root)).status, 401);
  for (const path of ["/pc/workers", "/reader/ops.mjs", "/reader/index.html", "/v1/ai/models"]) {
    assert.equal((await fetch(base + path)).status, 404);
  }
  assert.deepEqual(calls, []);
});

test("G8 PC member signs in, opens real reading UI, reads official copy and estimates without new jobs", async t => {
  const { base, calls } = await gateway(t);
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1366, height: 840 } });
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.setDefaultTimeout(8000);
  await page.context().addCookies([{ name: "tang_session", value: "test-only", url: base, httpOnly: true }]);
  await page.goto(base);
  await page.getByText(article.title, { exact: true }).click();
  await page.getByText(text, { exact: true }).waitFor();
  await page.getByText("查看正式摘要", { exact: true }).click();
  await page.getByText("原版摘要，已发布。").waitFor();
  await page.getByRole("button", { name: "关闭", exact: true }).click();
  await page.getByText("选择材料", { exact: true }).click();
  await page.getByText("估算费用", { exact: true }).click();
  await page.getByText("云端手动调用尚未开启。").waitFor();
  assert.equal(await page.getByText("确认生成", { exact: true }).count(), 0);
  assert.equal(await page.locator("[data-ask],[data-pick]").count(), 0);
  assert.ok(await page.locator(".fx-panel").evaluate(n => n.scrollWidth <= n.clientWidth + 1));
  if (process.env.G8_PC_SHOT) await page.screenshot({ path: process.env.G8_PC_SHOT });
  await page.getByText("深色模式", { exact: true }).click();
  await page.locator(".crumbs a").click();
  await page.getByText(article.title, { exact: true }).waitFor();
  assert.deepEqual(calls.filter(([,method]) => method !== "GET"), [[root + "/estimate", "POST", true, true, false]]);
  assert.ok(calls.every(([, , signed, , bearer]) => signed && !bearer));
  assert.deepEqual(errors, []);
});
