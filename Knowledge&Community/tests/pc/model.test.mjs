import assert from "node:assert/strict";
import test from "node:test";
import {
  PLATFORMS, intervalText, reasonText, stagesOf, sourceOf, sourceState, failureByJob, issuesOf, reasonRanking,
  bandOf, platformSummary, leadSentence, dailyIngest, readability, successRate, when, duration, nameSp,
} from "../../web/pc/model.mjs";

const NOW = Date.parse("2026-12-14T06:30:00Z"); // 北京时间 14:30

test("统一登记七个平台，单独识别三个快讯来源", () => {
  assert.deepEqual(PLATFORMS.filter((p) => !p.planned).map((p) => p.id), ["wechat", "xiaohongshu", "douyin", "x", "cls", "jin10", "eqn"]);
  assert.ok(PLATFORMS.filter((p) => p.flash).every((p) => p.mark && p.tone));
  assert.equal(nameSp("X"), "X ");
  assert.equal(nameSp("公众号"), "公众号");
});

test("频率、原因、阶段与时长的文字", () => {
  assert.equal(intervalText(3600), "每 1 小时");
  assert.equal(intervalText(5400), "每 90 分钟");
  assert.equal(intervalText(null), "未设定");
  assert.equal(reasonText("x_profile_not_found"), "账号不存在或已改名");
  assert.equal(reasonText("http_503"), "对方服务出错（503）");
  assert.equal(reasonText("brand_new_code"), "brand_new_code");
  assert.deepEqual(stagesOf({ ingestion: 56, discovery: 817, archive: 5779 }).map((s) => s.label), ["发现作品", "归档媒体", "入库"]);
  assert.equal(duration(56), "0.1 秒");
  assert.equal(duration(8927), "8.9 秒");
  assert.equal(duration(185508), "3 分钟");
});

test("北京时间展示：今天、昨天、更早", () => {
  assert.equal(when("2026-12-14T00:31:50Z", NOW), "今天 08:31");
  assert.equal(when("2026-12-13T14:10:00Z", NOW), "昨天 22:10");
  assert.equal(when("2026-12-09T05:00:00Z", NOW), "12 月 9 日 13:00");
  assert.equal(when(null, NOW), "—");
});

const raw = (over = {}) => ({ id: "s1", platform: "x", display_name: "外汇交易员", handle: "fx", scope: "personal", business_status: "active", enabled: false, content_count: 3, ...over });

test("来源状态：失败优先，其次进行中、平台关闭、定时、未定时", () => {
  const s = sourceOf(raw());
  assert.equal(s.scopeText, "个人");
  assert.equal(sourceState(s, { job: { status: "failed" }, failure: { reason: "x_profile_protected" } }).text, "账号设为仅关注者可见");
  assert.equal(sourceState(s, { job: { status: "retrying" } }).tone, "busy");
  assert.equal(sourceState(s, { platformEnabled: false }).text, "平台开关关闭");
  assert.equal(sourceState({ ...sourceOf(raw({})), schedule: { enabled: true, interval: 3600 } }, {}).text, "定时采集");
  assert.equal(sourceState(sourceOf(raw({ enabled: true })), {}).text, "未设定时");
  assert.equal(sourceState(s, {}).text, "未设定时");
  assert.equal(sourceState(sourceOf(raw({ business_status: "paused" })), { job: { status: "failed" } }).text, "已暂停");
  assert.equal(sourceOf(raw({ home_url: "javascript:alert(1)" })).homeUrl, null);
});

const failure = (job, source, reason, attempt = 1, at = "2026-12-14T00:29:00Z", retryable = false) => ({
  job_id: job, source_id: source, attempt, platform: "x", display_name: source, finished_at: at,
  errors: [{ stage: "discovery", reason, retryable }], stage_durations_ms: { discovery: 500 },
});

test("同平台同原因的失败合并，每个任务只取最新一次尝试", () => {
  const list = [failure("j1", "a", "x_profile_not_found", 1), failure("j1", "a", "x_profile_not_found", 2),
    failure("j2", "b", "x_profile_not_found"), failure("j3", "c", "x_profile_protected")];
  assert.equal(failureByJob(list).get("j1").attempt, 2);
  const issues = issuesOf(list);
  assert.equal(issues.length, 2);
  assert.equal(issues[0].reason, "x_profile_not_found");
  assert.equal(issues[0].sources.length, 2);
  assert.equal(issues[0].text, "账号不存在或已改名");
  assert.deepEqual(reasonRanking(list).map((r) => [r.reason, r.count]), [["x_profile_not_found", 3], ["x_profile_protected", 1]]);
});

test("24 小时采集带：按小时分格，失败优先，平台关闭显示斜线", () => {
  const jobs = [
    { status: "succeeded", finished_at: "2026-12-14T05:10:00Z" },
    { status: "failed", finished_at: "2026-12-14T05:40:00Z" },
    { status: "queued", created_at: "2026-12-14T06:05:00Z" },
    { status: "succeeded", finished_at: "2026-12-12T05:10:00Z" },
  ];
  const b = bandOf(jobs, { now: NOW });
  assert.equal(b.cells.length, 24);
  assert.equal(b.cells[22], "f");
  assert.equal(b.cells[23], "q");
  assert.equal(b.failed, 1);
  assert.equal(b.startHour, 15);
  assert.ok(bandOf([], { now: NOW, paused: true }).cells.every((c) => c === "p"));
});

test("平台汇总与首屏一句话", () => {
  const sources = [sourceOf(raw({ id: "a" })), { ...sourceOf(raw({ id: "b", enabled: true })), schedule: { enabled: true, interval: 3600 } }, sourceOf(raw({ id: "w", platform: "wechat" }))];
  const issues = issuesOf([failure("j1", "a", "x_profile_not_found")]);
  const x = platformSummary(PLATFORMS.find((p) => p.id === "x"), { settings: { enabled: true }, sources, jobs: [], issues, now: NOW });
  assert.deepEqual([x.sources, x.scheduled, x.failing, x.enabled], [2, 1, 1, true]);
  const w = platformSummary(PLATFORMS[0], { settings: { enabled: false }, sources, jobs: [], issues, now: NOW });
  assert.deepEqual(leadSentence([w, x]).map((p) => p.text), ["X 有 1 个来源采集失败", "公众号的平台开关关着"]);
  assert.deepEqual(leadSentence([]).map((p) => p.text), ["还没有可采集的来源"]);
});

test("统计：每日入库按北京时间的采集日，可读性与成功率按平台", () => {
  const contents = [
    { platform: "x", collected_at: "2026-12-14T00:31:00Z", content_status: "ready" },
    { platform: "x", collected_at: "2026-12-13T15:59:00Z", content_status: "partial" }, // 北京时间 12-13 23:59
    { platform: "wechat", collected_at: "2026-12-13T16:01:00Z", content_status: "ready" }, // 北京时间 12-14 00:01
    { platform: "cls", collected_at: "2026-12-14T00:00:00Z", content_status: "ready" },
  ];
  const { keys, rows } = dailyIngest(contents, { days: 2, now: NOW });
  assert.deepEqual(keys, ["2026-12-13", "2026-12-14"]);
  assert.deepEqual(rows.get("x"), [1, 1]);
  assert.deepEqual(rows.get("wechat"), [0, 1]);
  assert.equal(rows.has("cls"), false);
  assert.deepEqual(readability(contents).get("x"), { ready: 1, partial: 1, unavailable: 0, missing: 0 });
  const rate = successRate([{ platform: "x", status: "succeeded" }, { platform: "x", status: "failed" }, { platform: "x", status: "queued" }]);
  assert.equal(rate.get("x").rate, 0.5);
  assert.equal(rate.get("wechat").rate, null);
});

test("统一定时：多数频率为平台统一频率，其余算单独设置", async () => {
  const m = await import("../../web/pc/model.mjs");
  const src = (id, status = "active") => ({ id, platform: "wechat", status });
  const sources = [src("a"), src("b"), src("c"), src("d"), src("e"), src("p", "paused")];
  const schedules = new Map([
    ["a", m.scheduleOf({ enabled: true, interval_seconds: 3600 })], ["b", m.scheduleOf({ enabled: true, interval_seconds: 3600 })],
    ["c", m.scheduleOf({ enabled: true, interval_seconds: 600 })], ["d", m.scheduleOf({ enabled: false, interval_seconds: null })],
    ["e", m.scheduleOf({ error: new Error("x") })], ["p", m.scheduleOf({ enabled: true, interval_seconds: 3600 })],
  ]);
  const sum = m.scheduleSummary(sources, schedules);
  assert.deepEqual(sum, { unified: 3600, same: 2, custom: 1, off: 1, unknown: 1, inactive: 1, unfollowed: 0, total: 5 });
  const gone = [...sources, { id: "u", platform: "wechat", status: "active", subscribed: false }];
  schedules.set("u", m.scheduleOf({ enabled: true, interval_seconds: 3600 }));
  assert.equal(m.scheduleSummary(gone, schedules).unfollowed, 1);
  assert.ok(!m.batchTargets(gone, schedules, { interval: 600, keepCustom: false }).some((s) => s.id === "u"));
  assert.equal(m.isScheduled({ ...gone.at(-1), schedule: { enabled: true, interval: 3600 } }), false);
  assert.equal(m.sourceState(m.sourceOf({ id: "u", platform: "x", business_status: "active", subscribed: false })).text, "已取消关注");
  const keep = m.batchTargets(sources, schedules, { interval: 1800, keepCustom: true, unified: 3600 }).map((s) => s.id);
  assert.deepEqual(keep, ["a", "b", "d"]);
  const all = m.batchTargets(sources, schedules, { interval: 3600, keepCustom: false, unified: 3600 }).map((s) => s.id);
  assert.deepEqual(all, ["c", "d"]);
  const off = m.batchTargets(sources, schedules, { enabled: false, keepCustom: false }).map((s) => s.id);
  assert.deepEqual(off, ["a", "b", "c"]);
});

test("抖音只支持手动：不计入定时", async () => {
  const m = await import("../../web/pc/model.mjs");
  const on = { enabled: true, interval: 3600 };
  assert.equal(m.isScheduled({ platform: "douyin", status: "active", schedule: on }), false);
  assert.equal(m.isScheduled({ platform: "x", status: "active", schedule: on }), true);
  assert.equal(m.sourceState({ platform: "douyin", status: "active", schedule: on }).text, "手动采集");
  const est = m.queueEstimate([{ platform: "x", status: "succeeded", execution_ms: 4000 }, { platform: "x", status: "failed", execution_ms: 9 }], "x", 10);
  assert.equal(est.totalMs, 40000);
  assert.equal(m.queueEstimate([], "x", 10), null);
});

test("一键采集：只提交关注中、启用中、没有任务在跑的来源", async () => {
  const m = await import("../../web/pc/model.mjs");
  const s = (id, over = {}) => ({ id, platform: "x", status: "active", subscribed: true, ...over });
  const list = [s("a"), s("b", { job: { status: "running" } }), s("c", { job: { status: "failed" } }), s("d", { subscribed: false }),
    s("e", { status: "paused" }), s("f", { platform: "wechat" })];
  const { targets, busy } = m.collectTargets(list, "x");
  assert.deepEqual(targets.map((x) => x.id), ["a", "c"]);
  assert.deepEqual(busy.map((x) => x.id), ["b"]);
});
