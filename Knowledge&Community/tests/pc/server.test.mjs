import assert from "node:assert/strict";
import test from "node:test";
import { request } from "node:http";
import { createPcServer, matchRoute } from "../../scripts/serve-pc.mjs";

const SID = "006fc7e1-c1b5-4698-8495-48349b5a2981";
const JID = "a4d7b67f-d84d-4826-baf1-175ad750a38e";

async function withServer(options, run) {
  const calls = [];
  const fetcher = async (url, init) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "content-type": "application/json", "x-request-id": "r1", "set-cookie": "a=b" } });
  };
  const server = createPcServer({ upstream: "http://127.0.0.1:18761", fetcher, ...options });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  try { await run(base, calls); } finally { await new Promise((resolve) => server.close(resolve)); }
}

test("只放行白名单里的方法、路径和查询参数", () => {
  const u = (path) => new URL(path, "http://127.0.0.1");
  assert.equal(matchRoute("GET", u("/v1/monitoring")), "ok");
  assert.equal(matchRoute("GET", u("/v1/sources?include_latest=true")), "ok");
  assert.equal(matchRoute("PUT", u(`/v1/sources/${SID}/collection-schedule`)), "ok");
  assert.equal(matchRoute("POST", u(`/v1/sources/${SID}/collection-jobs/${JID}/retry`)), "ok");
  assert.equal(matchRoute("POST", u(`/v1/sources/${SID}/actions/unsubscribe`)), "ok");
  assert.equal(matchRoute("POST", u(`/v1/sources/${SID}/actions/subscribe`)), "ok");
  assert.equal(matchRoute("POST", u(`/v1/sources/${SID}/actions/archive`)), null);
  assert.equal(matchRoute("POST", u(`/v1/sources/${SID}/actions/request-delete`)), null);
  assert.equal(matchRoute("GET", u("/v1/collectors/cls/settings")), "ok");
  assert.equal(matchRoute("POST", u("/v1/collectors/jin10/commands")), "ok");
  assert.equal(matchRoute("POST", u("/v1/collectors/x/commands")), null);
  // 方程式新闻是第三路快讯：设置读写与命令放行；批次、快讯列表、增量与订阅照样不转发。
  assert.equal(matchRoute("GET", u("/v1/collectors/eqn/settings")), "ok");
  assert.equal(matchRoute("PUT", u("/v1/collectors/eqn/settings")), "ok");
  assert.equal(matchRoute("POST", u("/v1/collectors/eqn/commands")), "ok");
  assert.equal(matchRoute("POST", u("/v1/collectors/eqn/batches")), null);
  assert.equal(matchRoute("GET", u("/v1/flash-news/stats?platform=eqn")), "ok");
  assert.equal(matchRoute("GET", u("/v1/collection-jobs?platform=eqn&limit=50")), "ok");
  assert.equal(matchRoute("GET", u("/v1/collection-failures?platform=eqn&unresolved_only=true&limit=50&offset=0")), "ok");
  assert.equal(matchRoute("GET", u("/v1/flash-news?platform=eqn")), null);
  assert.equal(matchRoute("GET", u("/v1/flash-news/stream?platform=eqn&after=1")), null);
  assert.equal(matchRoute("GET", u("/v1/flash-news/changes?platform=eqn&after=1")), null);
  assert.equal(matchRoute("POST", u("/v1/collectors/eqnx/commands")), null);
  assert.equal(matchRoute("GET", u("/v1/collectors/eqn2/settings")), null);
  // PC 只管快讯采集：放行统计，不转发快讯列表、增量、SSE 和详情（阅读在客户端底栏）。
  assert.equal(matchRoute("GET", u("/v1/flash-news/stats?platform=cls&start_time=2026-12-14T00:00:00Z&end_time=2026-12-14T08:00:00Z")), "ok");
  assert.equal(matchRoute("GET", u("/v1/flash-news/stats?keyword=x")), "query");
  assert.equal(matchRoute("GET", u("/v1/flash-news/stream?after=1")), null);
  assert.equal(matchRoute("GET", u("/v1/flash-news?platform=cls")), null);
  assert.equal(matchRoute("GET", u("/v1/flash-news/changes?after=1")), null);
  assert.equal(matchRoute("GET", u(`/v1/flash-news/${SID}`)), null);
  assert.equal(matchRoute("PUT", u("/v1/collectors/jin10/settings")), "ok");
  assert.equal(matchRoute("GET", u("/v1/collection-failures?platform=cls&unresolved_only=true&limit=50&offset=0")), "ok");
  assert.equal(matchRoute("DELETE", u(`/v1/sources/${SID}/collection-schedule`)), "method");
  assert.equal(matchRoute("GET", u("/v1/sources?owner=me")), "query");
  assert.equal(matchRoute("POST", u("/v1/deepseek/chat/completions")), null);
  assert.equal(matchRoute("POST", u("/v1/tools/search_contents")), null);
  assert.equal(matchRoute("GET", u(`/v2/contents/${SID}/versions/1/media/${JID}?variant=thumbnail`)), "ok");
  assert.equal(matchRoute("GET", u(`/v2/contents/${SID}/versions/1/media/${JID}?variant=original`)), "query");
  assert.equal(matchRoute("GET", u("/v1/sources/not-a-uuid/collection-schedule")), null);
});

test("未配置令牌时不带 Authorization，配置后由服务端加上；不转发浏览器凭据与 Set-Cookie", async () => {
  await withServer({}, async (base, calls) => {
    const res = await fetch(`${base}/v1/monitoring`, { headers: { Authorization: "Bearer from-browser", Cookie: "x=1" } });
    assert.equal(res.status, 200);
    assert.equal(res.headers.get("set-cookie"), null);
    assert.equal(res.headers.get("x-request-id"), "r1");
    assert.equal(calls[0].url, "http://127.0.0.1:18761/v1/monitoring");
    assert.equal(calls[0].init.headers.Authorization, undefined);
    assert.equal(calls[0].init.headers.Cookie, undefined);
  });
  await withServer({ token: "member-token" }, async (base, calls) => {
    await fetch(`${base}/v1/sources?include_latest=true`);
    assert.equal(calls[0].init.headers.Authorization, "Bearer member-token");
  });
});

test("写操作只接受同源 JSON", async () => {
  await withServer({}, async (base, calls) => {
    const path = `${base}/v1/sources/${SID}/collection-schedule`;
    const body = JSON.stringify({ enabled: true, interval_seconds: 3600 });
    assert.equal((await fetch(path, { method: "PUT", body, headers: { "content-type": "application/json" } })).status, 403);
    assert.equal((await fetch(path, { method: "PUT", body, headers: { "content-type": "application/json", origin: "http://evil.test" } })).status, 403);
    assert.equal((await fetch(path, { method: "PUT", body, headers: { "content-type": "text/plain", origin: base } })).status, 415);
    assert.equal((await fetch(path, { method: "PUT", body: "{bad", headers: { "content-type": "application/json", origin: base } })).status, 400);
    assert.equal(calls.length, 0);
    const ok = await fetch(path, { method: "PUT", body, headers: { "content-type": "application/json", origin: base } });
    assert.equal(ok.status, 200);
    assert.equal(calls[0].init.method, "PUT");
    assert.equal(calls[0].init.body.toString(), body);
  });
});

test("拒绝白名单外的接口和非本机 Host", async () => {
  await withServer({}, async (base, calls) => {
    assert.equal((await fetch(`${base}/v1/deepseek/models`)).status, 404);
    assert.equal((await fetch(`${base}/v1/sources?owner=1`)).status, 400);
    // fetch 会改写 Host，这里用 node:http 模拟 DNS 重绑定后的外部 Host。
    const status = await new Promise((resolve, reject) => {
      const req = request(`${base}/v1/monitoring`, { headers: { host: "evil.test" } }, (res) => { res.resume(); resolve(res.statusCode); });
      req.on("error", reject).end();
    });
    assert.equal(status, 403);
    assert.equal(calls.length, 0);
  });
});

test("只提供 PC 页面文件和手机端共用的无 DOM 模块", async () => {
  await withServer({}, async (base) => {
    const index = await fetch(`${base}/`);
    assert.equal(index.status, 200);
    assert.match(index.headers.get("content-security-policy"), /script-src 'self'/);
    assert.equal((await fetch(`${base}/app.mjs`)).status, 200);
    assert.equal((await fetch(`${base}/assets/platform-x.svg`)).status, 200);
    assert.equal((await fetch(`${base}/mobile/reader-model.mjs`)).status, 200);
    assert.equal((await fetch(`${base}/mobile/app.mjs`)).status, 404);
    assert.equal((await fetch(`${base}/../scripts/serve-pc.mjs`)).status, 404);
  });
});

test("本机采集程序：只能同源 POST 白名单平台，GET 只读状态", async () => {
  const calls = [];
  const workers = {
    available: () => true,
    status: async () => [{ platform: "wechat", status: "stopped" }],
    start: async (p) => { calls.push(["start", p]); return { platform: p, status: "running", weixin: "running" }; },
    stop: async (p) => { calls.push(["stop", p]); return { platform: p, status: "stopped" }; },
  };
  await withServer({ workers }, async (base) => {
    const origin = base;
    const list = await fetch(`${base}/pc/workers`).then((r) => r.json());
    assert.equal(list.items[0].platform, "wechat");
    const post = (path, headers = {}) => fetch(`${base}${path}`, { method: "POST", headers: { "Content-Type": "application/json", Origin: origin, ...headers }, body: "{}" });
    assert.equal((await post("/pc/workers/wechat/start")).status, 200);
    assert.equal((await post("/pc/workers/wechat/start", { Origin: "http://evil.test" })).status, 403);
    assert.equal((await post("/pc/workers/cls/start")).status, 404);
    assert.equal((await post("/pc/workers/wechat/restart")).status, 404);
    assert.equal((await fetch(`${base}/pc/workers/wechat/start`)).status, 405);
    assert.equal((await post("/pc/workers/x/stop")).status, 200);
    assert.deepEqual(calls, [["start", "wechat"], ["stop", "x"]]);
  });
});

test("采集程序守护：按平台启动固定命令，退出后自动重启，连续退出则停下", async () => {
  const { createWorkers } = await import("../../scripts/pc-workers.mjs");
  const { EventEmitter } = await import("node:events");
  const spawned = [];
  const timers = [];
  const spawn = (file, args, opts) => {
    const p = new EventEmitter(); p.pid = 1000 + spawned.length; p.stdout = new EventEmitter(); p.stderr = new EventEmitter(); p.unref = () => {};
    spawned.push({ file, args, cwd: opts.cwd, env: opts.env, p });
    return p;
  };
  const execCalls = [];
  const execFile = (file, args, opts, cb) => { execCalls.push([file, args]); cb(null, file === "tasklist.exe" ? '"Weixin.exe","1"' : ""); };
  // 临时目录里放一个空的 python.exe，只验证命令形态和守护逻辑，不真正启动。
  const { mkdtempSync, mkdirSync, writeFileSync, rmSync } = await import("node:fs");
  const { join } = await import("node:path");
  const { tmpdir } = await import("node:os");
  const dir = mkdtempSync(join(tmpdir(), "pc-workers-"));
  mkdirSync(join(dir, ".venv", "Scripts"), { recursive: true });
  writeFileSync(join(dir, ".venv", "Scripts", "python.exe"), "");
  try {
    const w = createWorkers({ dataPlatformDir: dir, spawn, execFile, setTimer: (fn) => timers.push(fn) });
    const res = await w.start("wechat");
    assert.equal(res.weixin, "running");
    assert.equal(res.status, "running");
    assert.deepEqual(spawned[0].args, ["-m", "scripts.run_collectors", "--platform", "wechat"]);
    assert.equal(spawned[0].cwd, dir);
    assert.equal(spawned[0].env.DP_WEIXINMP_INPUT, "mouse", "公众号用鼠标模式");
    spawned[0].p.stderr.emit("data", "INFO:scripts.run_collectors:Collection job 11111111-1111-1111-1111-111111111111 attempt 1: succeeded\n");
    assert.equal((await w.status())[0].counts.succeeded, 1);
    await assert.rejects(w.start("cls"), (e) => e.code === "unknown_platform");
    for (let i = 0; i < 5; i++) { spawned.at(-1).p.emit("exit", 1); timers.shift()?.(); }
    assert.equal((await w.status())[0].status, "crashed");
    assert.equal(spawned.length, 5);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
