// 我的关注：规则、请求重发与成员网关白名单。全部使用合成数据和本机假上游，不访问数据中台。
import { strict as assert } from "node:assert";
import { test } from "node:test";
import { createServer } from "node:http";
import { once } from "node:events";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import * as M from "../../web/mobile/follows-model.mjs";
import { call, FollowError } from "../../web/mobile/follows.mjs";

const sid = randomUUID(), job = randomUUID(), cand = randomUUID();
const personal = (extra = {}) => ({
  source_id: sid, scope: "personal", platform: "wechat", subscribed: true, business_status: "active", platform_enabled: true,
  external_account_id: "gh_demo", job_status: null, schedule_enabled: false, interval_seconds: null, ...extra,
});

test("confirm body keeps server candidate id, 30-day default and omits schedule where not allowed", () => {
  const op = randomUUID();
  const wechat = { candidate_id: cand, platform: "wechat" };
  assert.deepEqual(M.confirmBody(wechat, "none", {}, op), { candidate_id: cand, operation_id: op, scope: "personal", initial_fetch: "none" });
  assert.deepEqual(M.confirmBody(wechat, "latest_one", {}, op),
    { candidate_id: cand, operation_id: op, scope: "personal", initial_fetch: "latest_one", storage_days: 30 });
  assert.equal(M.DEFAULT_STORAGE_DAYS, 30);
  assert.equal(M.confirmBody(wechat, "latest_one", { interval: 3600 }, op).interval_seconds, 3600);
  assert.equal("interval_seconds" in M.confirmBody({ candidate_id: cand, platform: "douyin" }, "latest_one", { interval: 3600 }, op), false);
  assert.equal("interval_seconds" in M.confirmBody(wechat, "none", { interval: 3600 }, op), false);
});

test("fetch choices follow candidate capability and always offer save-only", () => {
  const values = (c) => M.fetchChoices(c).map((choice) => choice.value);
  assert.deepEqual(values({ platform: "wechat", can_wait_for_refresh: true }), ["when_fresh", "none"]);
  assert.deepEqual(values({ platform: "douyin", can_request: true, work_url: "https://www.douyin.com/video/1" }), ["specified", "none"]);
  assert.deepEqual(values({ platform: "douyin", can_request: true }), ["latest_one", "none"]);
  assert.match(M.fetchChoices({ platform: "douyin", can_request: true })[0].title, /主页获取一次/);
  assert.match(M.fetchChoices({ platform: "wechat", can_request: true })[0].title, /最新一篇/);
  const blocked = M.fetchChoices({ platform: "x", can_request: false, reason_code: "platform_disabled" });
  assert.deepEqual(blocked.map((c) => c.value), ["none"]);
  assert.equal(blocked[0].note, M.REASONS.platform_disabled);
});

test("existing source prefers the member's own source over the organization one", () => {
  const org = { id: randomUUID(), scope: "organization", subscribed: false };
  const own = { id: randomUUID(), scope: "personal", subscribed: true };
  assert.equal(M.existingSource({ visible_sources: [org, own] }), own);
  assert.equal(M.existingSource({ visible_sources: [org] }), org);
  assert.equal(M.existingSource({}), null);
});

test("organization sources are follow/unfollow only; personal sources get the follows.js actions", () => {
  const on = (s) => Object.entries(M.manageActions(s)).filter(([, v]) => v).map(([k]) => k).sort();
  assert.deepEqual(on(personal({ scope: "organization" })), ["unsubscribe"]);
  assert.deepEqual(on(personal({ scope: "organization", subscribed: false })), ["subscribe"]);
  assert.deepEqual(on(personal()), ["fetch", "pause", "schedule", "unsubscribe"]);
  assert.deepEqual(on(personal({ job_status: "failed", job_collector_type: "weixinmp_v2", reason_code: "weixinmp_http_error" })),
    ["fetch", "pause", "retry", "schedule", "unsubscribe"]);
  assert.equal(M.manageActions(personal({ job_status: "failed", job_collector_type: "weixinmp_v2", reason_code: "cancelled" })).retry, false);
  assert.deepEqual(on(personal({ platform: "douyin" })), ["fetch", "pause", "unsubscribe", "works"]);
  assert.deepEqual(on(personal({ business_status: "paused" })), ["resume", "schedule", "unsubscribe"]);
  assert.deepEqual(on(personal({ job_status: "running" })), ["pause", "unsubscribe"]);
  assert.deepEqual(on(personal({ storage_pending: true })), ["fetch", "pause", "storage", "unsubscribe"]);
  assert.deepEqual(on(personal({ subscribed: false })), ["subscribe"]);
  assert.deepEqual(on(personal({ subscribed: false, business_status: "archived" })), []);
});

test("collection request bodies match the data platform schemas", () => {
  const op = randomUUID();
  assert.deepEqual(M.fetchBody(personal(), op), { operation_id: op, collector_type: "weixinmp_v2" });
  assert.deepEqual(M.fetchBody(personal({ platform: "x", storage_pending: true }), op, 30), { operation_id: op, storage_days: 30 });
  assert.deepEqual(M.worksBody(personal({ platform: "douyin" }), op, "https://v.douyin.com/x/"), { operation_id: op, input: "https://v.douyin.com/x/" });
  assert.deepEqual(M.scheduleBody(personal(), 0), { enabled: false, interval_seconds: 3600 });
  assert.deepEqual(M.scheduleBody(personal({ interval_seconds: 900 }), 0), { enabled: false, interval_seconds: 900 });
  assert.deepEqual(M.scheduleBody(personal(), 21600), { enabled: true, interval_seconds: 21600 });
});

test("profile checks reuse the server choice and reject a different author", () => {
  const desktop = { evidence_kind: "wechat_search", display_name: "示例号", issuer: "示例公司", wechat_choice_id: cand };
  assert.deepEqual(M.profileCheckBody(desktop, 0), { platform: "wechat", input: "示例号", wechat_choice_id: cand, poll_only: false });
  assert.equal(M.profileCheckBody(desktop, 3).poll_only, true);
  const x = { evidence_kind: "user_search", platform: "x", home_url: "https://x.com/demo", candidate_id: cand, external_account_id: "42" };
  assert.deepEqual(M.profileCheckBody(x, 0), { platform: "x", input: "https://x.com/demo", candidate_id: cand });
  assert.deepEqual(M.profileCheckBody({ ...x, platform: "xiaohongshu" }, 0), { platform: "xiaohongshu", input: "https://x.com/demo" });
  assert.deepEqual(M.verifyProfile(x, { external_status: "browser_lookup_pending" }), { pending: true });
  const profile = { evidence_kind: "profile", external_account_id: "42", candidate_id: randomUUID() };
  assert.equal(M.verifyProfile(x, { external_status: "ok", items: [profile] }).profile, profile);
  assert.throws(() => M.verifyProfile(x, { external_status: "ok", items: [{ ...profile, external_account_id: "43" }] }), { code: "author_mismatch" });
  assert.throws(() => M.verifyProfile(x, { external_status: "ok", items: [profile, profile] }), { code: "author_mismatch" });
  assert.throws(() => M.verifyProfile(x, { external_status: "rate_limited" }), { code: "rate_limited" });
  assert.equal(M.needsProfileCheck({ evidence_kind: "profile" }), false);
});

test("polling limits, error codes and reason text", () => {
  assert.equal(M.searchPollLimit("wechat_lookup_pending"), 16);
  assert.equal(M.searchPollLimit("browser_lookup_pending"), 36);
  assert.equal(M.searchPollLimit("wechat_desktop_pending"), 36);
  assert.deepEqual([0, 19, 20, 49, 50].map(M.statusDelay), [3000, 3000, 10000, 10000, null]);
  assert.deepEqual([0, 502, 503, 504, 500, 409].map(M.retryable), [true, true, true, true, false, false]);
  assert.equal(M.errorCode({ detail: "administrator_required" }, 403), "administrator_required");
  assert.equal(M.errorCode({ code: "not_found", detail: [] }, 404), "");
  assert.equal(M.errorCode({ code: "origin_denied" }, 403), "origin_denied");
  assert.equal(M.errorCode(null, 0), "network_error");
  assert.equal(M.errorText({ status: 403, code: "Administrator required" }), M.REASONS.administrator_required);
  assert.equal(M.errorText({ status: 404, code: "" }), "记录不存在或已失效");
  assert.match(M.reasonText("login_required", "douyin"), /抖音/);
  assert.match(M.reasonText("login_required", "x"), /无需提供密码/);
});

test("list rows only flag what needs attention", () => {
  const now = Date.parse("2026-12-15T04:00:00Z");
  assert.equal(M.followBadge(personal()), null);
  assert.deepEqual(M.followBadge(personal({ job_status: "failed", reason_code: "rate_limited" })), { tone: "warn", label: "需处理" });
  assert.equal(M.followBadge(personal({ job_status: "failed", reason_code: "cancelled" })), null);
  assert.equal(M.followBadge(personal({ job_status: "queued" })).label, "获取中");
  assert.equal(M.followBadge(personal({ business_status: "paused" })).label, "已暂停");
  assert.equal(M.followBadge(personal({ subscribed: false, job_status: "queued" })), null);
  // 企业来源的任务由管理员处理：列表不提示进度或失败，也不计入“需要处理”。
  const org = personal({ scope: "organization", job_status: "failed", reason_code: "x_http_429", last_success_at: "2026-12-15T03:00:00Z" });
  assert.equal(M.needsAttention(org), false);
  assert.equal(M.lastFailed(org), true);
  assert.equal(M.followBadge(org), null);
  assert.equal(M.followBadge({ ...org, job_status: "queued" }), null);
  assert.equal(M.followLine({ ...org, job_status: "queued" }, now).text, "企业统一采集 · 暂无新内容");
  assert.equal(M.followLine({ ...org, business_status: "paused" }, now).text, "企业已暂停采集");
  assert.deepEqual([0, 900, 3600, 14400, 172800, 5400].map(M.frequencyLabel), ["仅手动", "每 15 分钟", "每小时", "每 4 小时", "每 2 天", "每 90 分钟"]);
  assert.equal(M.followLine(personal({ scope: "organization", last_success_at: "2026-12-15T03:00:00Z" }), now).text, "企业统一采集 · 暂无新内容");
  assert.equal(M.followLine(personal({ schedule_enabled: true, interval_seconds: 3600, last_new_content_at: "2026-12-15T03:30:00Z" }), now).text, "每小时 · 30 分钟前有新内容");
  assert.equal(M.followLine(personal({ platform: "douyin" }), now).text, "仅手动获取 · 还没有获取过");
  const rows = [personal(), personal({ platform: "x" }), personal({ platform: "x", job_status: "failed", reason_code: "x_http_429" })];
  assert.deepEqual(M.summarize(rows, ["wechat", "x"]), { total: 3, attention: 1, platforms: [["wechat", 1], ["x", 2]] });
  assert.equal(M.stamp("2026-12-15T03:05:00Z", now), "今天 11:05");
  assert.equal(M.stamp("2026-12-14T03:05:00Z", now), "昨天 11:05");
});

test("first fetch progress reads the real job state", () => {
  const titles = (s) => M.progressSteps(s).map((step) => step.state + ":" + step.title);
  assert.deepEqual(titles({ platform: "wechat" }), ["done:已保存关注"]);
  assert.deepEqual(titles({ platform: "wechat", job_id: job, job_status: "queued" }), ["done:已保存关注", "done:采集任务已创建", "on:读取最新一篇", "todo:入库"]);
  assert.deepEqual(titles({ platform: "x", job_id: job, job_status: "succeeded", result: "stored", content_id: randomUUID() }),
    ["done:已保存关注", "done:采集任务已创建", "done:读取最新一条", "done:已入库"]);
  const failed = M.progressSteps({ platform: "x", job_id: job, job_status: "failed", failure_stage: "discovery", reason_code: "x_http_429" });
  assert.equal(failed.at(-1).state, "fail");
  assert.equal(failed.at(-1).note, "查找最新内容：" + M.REASONS.x_http_429);
  assert.equal(M.jobPhase({ job_id: job, job_status: "succeeded", result: "unchanged" }), "unchanged");
});

test("call resends the identical request on network loss and gateway errors only", async (t) => {
  const real = globalThis.fetch;
  t.after(() => { globalThis.fetch = real; });
  const seen = [];
  let plan = [];
  globalThis.fetch = async (path, init) => {
    seen.push([path, init]);
    const step = plan.shift();
    if (step === "drop") throw new TypeError("fetch failed");
    return new Response(step.body === undefined ? null : JSON.stringify(step.body), { status: step.status });
  };
  const body = { candidate_id: cand, operation_id: randomUUID(), initial_fetch: "none", scope: "personal" };
  plan = ["drop", { status: 503, body: { detail: "busy" } }, { status: 201, body: { source_id: sid } }];
  const result = await call("/v2/follows", { method: "POST", body });
  assert.deepEqual(result, { status: 201, data: { source_id: sid } });
  assert.equal(seen.length, 3);
  assert.ok(seen.every(([, init]) => init === seen[0][1]), "same init object, same operation id");
  assert.equal(seen[0][1].headers["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(seen[0][1].body), body);

  seen.length = 0;
  plan = [{ status: 409, body: { detail: "operation_conflict" } }];
  await assert.rejects(call("/v2/follows", { method: "POST", body }), (error) => error instanceof FollowError && error.status === 409 && error.code === "operation_conflict");
  assert.equal(seen.length, 1);

  seen.length = 0;
  plan = [{ status: 204 }];
  assert.deepEqual(await call(`/v1/sources/${sid}/collection-jobs/${job}/retry`, { method: "POST" }), { status: 204, data: {} });
  assert.equal(seen[0][1].headers["Content-Type"], "application/json");
  assert.equal("body" in seen[0][1], false);

  seen.length = 0;
  plan = [{ status: 200, body: { items: [] } }];
  await call("/v2/follows?state=following&limit=100");
  assert.equal(seen[0][1].method, "GET");
  assert.deepEqual(seen[0][1].headers, {});

  plan = ["drop", "drop", "drop"];
  await assert.rejects(call("/v2/follows"), (error) => error.status === 0 && error.code === "network_error");
});

test("member gateway forwards follow routes with the member session and rejects others", async (t) => {
  const seen = [];
  const upstream = createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    seen.push({ method: req.method, url: req.url, cookie: req.headers.cookie, csrf: req.headers["x-csrf-token"], required: req.headers["x-session-required"], body });
    res.setHeader("Content-Type", "application/json");
    res.end(req.url === "/v1/auth/session" ? JSON.stringify({ session_id: "s", csrf_token: "fake" }) : "{}");
  }).listen(0, "127.0.0.1");
  await once(upstream, "listening");
  t.after(() => { upstream.closeAllConnections(); upstream.close(); });
  const reserve = createServer().listen(0, "127.0.0.1");
  await once(reserve, "listening");
  const port = reserve.address().port;
  await new Promise((resolve) => reserve.close(resolve));
  const proc = spawn(process.execPath, ["scripts/serve-members.mjs"], {
    env: { SystemRoot: process.env.SystemRoot, MEMBER_LOCAL: "1", MEMBER_PORT: String(port), MEMBER_UPSTREAM: "http://127.0.0.1:" + upstream.address().port },
    windowsHide: true,
  });
  t.after(() => proc.kill());
  await Promise.race([once(proc.stdout, "data"), once(proc, "exit").then(() => { throw Error("gateway exited"); })]);
  const base = "http://localhost:" + port;
  const member = { Cookie: "other=skip; tang_session=fixture", "x-session-id": "test", "x-csrf-token": "fake" };
  const send = (method, path, body) => fetch(base + path, {
    method, headers: { ...member, ...(method === "GET" ? {} : { Origin: base, "Content-Type": "application/json" }) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });

  const allowed = [
    ["GET", "/v2/follows?state=following&limit=100"], ["GET", `/v2/follows/${sid}/status`], ["GET", `/v2/follows/${sid}/contents?limit=5`],
    ["GET", "/v2/account-capabilities?platform=x"], ["POST", "/v2/accounts/search", { platform: "x", query: "demo" }],
    ["POST", "/v2/accounts/resolve", { platform: "x", input: "https://x.com/demo" }], ["POST", `/v2/account-candidates/${cand}/validate`],
    ["POST", "/v2/follows", { candidate_id: cand }], ["POST", `/v2/follows/${sid}/subscribe`, {}], ["POST", `/v2/follows/${sid}/unsubscribe`, {}],
    ["POST", `/v2/follows/${sid}/works`, {}], ["GET", `/v1/sources/${sid}/collection-schedule`], ["PUT", `/v1/sources/${sid}/collection-schedule`, { enabled: false }],
    ["GET", `/v1/sources/${sid}/collection-jobs?limit=20`], ["GET", `/v1/sources/${sid}/collection-jobs/${job}`],
    ["POST", `/v1/sources/${sid}/collection-jobs`, {}], ["POST", `/v1/sources/${sid}/collection-jobs/${job}/retry`],
    ["POST", `/v1/sources/${sid}/actions/pause`], ["POST", `/v1/sources/${sid}/actions/resume`],
  ];
  for (const [method, path, body] of allowed) {
    seen.length = 0;
    const reply = await send(method, path, body);
    assert.equal(reply.status, 200, method + " " + path);
    assert.deepEqual(seen, [{ method, url: path, cookie: "tang_session=fixture", csrf: "fake", required: "1", body: body === undefined ? "" : JSON.stringify(body) }]);
  }

  seen.length = 0;
  for (const [method, path] of [
    ["DELETE", `/v2/follows/${sid}`], ["PUT", `/v2/follows/${sid}`], ["POST", "/v2/follows/not-a-source/subscribe"],
    ["POST", `/v2/follows/${sid}/archive`], ["GET", "/v2/accounts/search"], ["POST", `/v1/sources/${sid}/collection-jobs/${job}/cancel`],
    ["GET", "/v2/follows/../admin/members"], ["PUT", `/v1/sources/${sid}/collection-jobs`], ["GET", `/v2/follows/${sid}/status/extra`],
  ]) assert.ok([404, 405].includes((await send(method, path, method === "GET" ? undefined : {})).status), method + " " + path);
  assert.equal(seen.length, 0, "rejected routes never reach the data platform");

  const noOrigin = await fetch(base + "/v2/follows", { method: "POST", headers: { ...member, "Content-Type": "application/json" }, body: "{}" });
  assert.equal(noOrigin.status, 403);
  const crossSite = await fetch(base + "/v2/follows", { headers: { ...member, "Sec-Fetch-Site": "cross-site" } });
  assert.equal(crossSite.status, 403);
  assert.equal(seen.length, 0);

  const page = await (await fetch(base + "/", { headers: member })).text();
  assert.match(page, /src="\/mobile\/member-session\.mjs"/);
  assert.match(page, /企业广场/);
  assert.match(page, /class="demo-tag">企业内部/);
  assert.doesNotMatch(page, /观点广场/);
  for (const [file, type] of [["follows.mjs", "text/javascript"], ["follows-model.mjs", "text/javascript"], ["follows.css", "text/css"]]) {
    const asset = await fetch(base + "/mobile/" + file);
    assert.equal(asset.status, 200, file);
    assert.match(asset.headers.get("content-type"), new RegExp(type));
  }
});
