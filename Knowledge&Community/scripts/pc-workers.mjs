// 本机采集程序管理：替运营台启动、守护、停止数据中台自带的采集程序（Data_Platform/scripts/run_collectors.py）。
// 中台只负责排队；真正去平台取内容的是这个程序，它必须在这台电脑上运行。
// 每个平台一个进程（--platform），这样不同平台能同时跑；同一平台一次只跑一个任务由中台保证。
// 只执行固定命令，平台名来自白名单；不接受页面传来的路径或参数。
import { spawn as nodeSpawn, execFile as nodeExecFile } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";

export const WORKER_PLATFORMS = ["wechat", "xiaohongshu", "douyin", "x"];
const LINES = 30;
const CRASH_WINDOW = 180000;
const CRASH_LIMIT = 5;
const SCAN_TTL = 15000;
const JOB_LINE = /Collection job ([0-9a-f-]{36}) attempt (\d+): (\w[\w ]*)/;

function run(execFile, file, args, timeout = 10000) {
  return new Promise((resolve) => {
    execFile(file, args, { windowsHide: true, timeout, maxBuffer: 4 << 20 }, (error, stdout) => resolve(error ? "" : String(stdout)));
  });
}

export function createWorkers({ dataPlatformDir, spawn = nodeSpawn, execFile = nodeExecFile, now = Date.now, setTimer = setTimeout } = {}) {
  const python = join(dataPlatformDir, ".venv", "Scripts", "python.exe");
  const state = new Map(WORKER_PLATFORMS.map((p) => [p, { platform: p, wanted: false, proc: null, startedAt: null, exits: [], lastExit: null, crashed: false, lines: [], counts: { succeeded: 0, failed: 0, retrying: 0 } }]));
  let scan = { at: 0, list: [] };

  // 其他终端里手动启动的采集程序：避免重复开、也让页面如实显示。
  async function external(force = false) {
    if (!force && now() - scan.at < SCAN_TTL) return scan.list;
    const out = await run(execFile, "powershell.exe", ["-NoProfile", "-Command",
      "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -match 'scripts\\.run_collectors' } | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"]);
    let rows = [];
    try { rows = [JSON.parse(out || "[]")].flat().filter(Boolean); } catch { rows = []; }
    const mine = new Set([...state.values()].map((s) => s.proc?.pid).filter(Boolean));
    scan = { at: now(), list: rows.filter((r) => !mine.has(r.ProcessId)).map((r) => ({ pid: r.ProcessId, platforms: [...String(r.CommandLine).matchAll(/--platform\s+(\w+)/g)].map((m) => m[1]) })) };
    return scan.list;
  }
  const externalFor = (list, platform) => list.find((r) => !r.platforms.length || r.platforms.includes(platform));

  // 公众号采集要读电脑微信：没开就按注册表里的安装位置打开。登录需要你在手机上确认，这里不代劳。
  async function ensureWeixin() {
    const running = (await run(execFile, "tasklist.exe", ["/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"])).includes("Weixin.exe");
    if (running) return "running";
    const reg = await run(execFile, "reg.exe", ["query", "HKCU\\Software\\Tencent\\Weixin", "/v", "InstallPath"]);
    const dir = /InstallPath\s+REG_SZ\s+(.+)/.exec(reg)?.[1]?.trim();
    const exe = dir && join(dir, "Weixin.exe");
    if (!exe || !existsSync(exe)) return "missing";
    spawn(exe, [], { detached: true, stdio: "ignore", windowsHide: false }).unref();
    return "started";
  }

  // 公众号用原版采集器的鼠标模式：把微信切到前台、用真实鼠标点。它的不抢鼠标模式在当前微信版本上
  // 点不动「公众号」分类和主页「文章」标签（后台页面不排版，控件没有坐标）。采集期间会占用鼠标。
  const WECHAT_ENV = { DP_WEIXINMP_INPUT: "mouse" };

  function remember(s, chunk) {
    for (const raw of String(chunk).split(/\r?\n/)) {
      const line = raw.trim().slice(0, 300);
      if (!line) continue;
      const job = JOB_LINE.exec(line);
      if (job && s.counts[job[3]] != null) s.counts[job[3]] += 1;
      s.lines.push({ at: now(), text: line });
      if (s.lines.length > LINES) s.lines.shift();
    }
  }

  function launch(platform) {
    const s = state.get(platform);
    s.crashed = false;
    s.startedAt = now();
    const proc = spawn(python, ["-m", "scripts.run_collectors", "--platform", platform], { cwd: dataPlatformDir, windowsHide: true, stdio: ["ignore", "pipe", "pipe"], env: { ...process.env, PYTHONUNBUFFERED: "1", PYTHONIOENCODING: "utf-8", ...(platform === "wechat" ? WECHAT_ENV : {}) } });
    s.proc = proc;
    proc.stdout?.on("data", (c) => remember(s, c));
    proc.stderr?.on("data", (c) => remember(s, c));
    proc.on("error", (error) => remember(s, `采集程序启动失败：${error.code || error.message}`));
    proc.on("exit", (code) => {
      if (s.proc !== proc) return;
      s.proc = null;
      s.lastExit = { at: now(), code };
      if (!s.wanted) return;
      s.exits = [...s.exits.filter((t) => now() - t < CRASH_WINDOW), now()];
      if (s.exits.length >= CRASH_LIMIT) { s.wanted = false; s.crashed = true; return; }
      setTimer(() => { if (s.wanted && !s.proc) launch(platform); }, Math.min(60000, 5000 * 2 ** (s.exits.length - 1)));
    });
  }

  function view(platform, list) {
    const s = state.get(platform);
    const ext = externalFor(list, platform);
    const status = s.proc ? "running" : s.wanted ? "starting" : ext ? "external" : s.crashed ? "crashed" : "stopped";
    return { platform, status, pid: s.proc?.pid ?? ext?.pid ?? null, allPlatforms: !s.proc && ext ? !ext.platforms.length : false, startedAt: s.proc ? s.startedAt : null,
      restarts: s.exits.length, lastExit: s.lastExit, counts: s.counts, lines: s.lines.slice(-8) };
  }

  return {
    available: () => existsSync(python),
    async status() {
      const list = await external();
      return WORKER_PLATFORMS.map((p) => view(p, list));
    },
    async start(platform) {
      if (!WORKER_PLATFORMS.includes(platform)) throw Object.assign(new Error("platform"), { status: 404, code: "unknown_platform" });
      if (!existsSync(python)) throw Object.assign(new Error("python"), { status: 409, code: "collector_runtime_missing" });
      const weixin = platform === "wechat" ? await ensureWeixin() : null;
      const s = state.get(platform);
      const list = await external(true);
      if (!s.proc && !externalFor(list, platform)) {
        s.wanted = true;
        s.exits = [];
        s.counts = { succeeded: 0, failed: 0, retrying: 0 };
        launch(platform);
      }
      return { ...view(platform, list), weixin };
    },
    async stop(platform) {
      if (!WORKER_PLATFORMS.includes(platform)) throw Object.assign(new Error("platform"), { status: 404, code: "unknown_platform" });
      const s = state.get(platform);
      s.wanted = false;
      // 没有自己启动的进程时，只停「只跑这个平台」的外部进程；跑全部平台的外部进程要回原终端处理。
      const ext = (await external(true)).find((r) => r.platforms.length === 1 && r.platforms[0] === platform);
      const pid = s.proc?.pid ?? ext?.pid;
      // /T 连同它正在跑的单个采集子进程一起结束；中断的任务由中台按租约过期自动重试。
      if (pid) await run(execFile, "taskkill.exe", ["/PID", String(pid), "/T", "/F"]);
      return view(platform, await external(true));
    },
    stopAll() {
      for (const s of state.values()) {
        s.wanted = false;
        if (s.proc?.pid) try { nodeExecFile("taskkill.exe", ["/PID", String(s.proc.pid), "/T", "/F"], { windowsHide: true }); } catch { /* 退出时尽力而为 */ }
      }
    },
  };
}
