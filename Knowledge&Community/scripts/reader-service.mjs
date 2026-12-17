// Windows 用户登录后守护本机阅读入口。探活绝不读取文章、触发推理或生成音频。
import { execFile, fork, spawn } from "node:child_process";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { connect } from "node:net";
import { resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { promisify } from "node:util";
import { unifiedReader } from "../web/mobile/reader-route.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const platform = resolve(root, "../Data_Platform");
const tts = resolve(root, "../models/qwen3-tts");
const local = "127.0.0.1";
const api = port => "http://" + local + ":" + port;
const [docker = "docker.exe", pwsh = "pwsh.exe"] = process.argv.slice(2).filter(arg => arg !== "--check");
const inspect = '{{.State.Running}} {{.HostConfig.ReadonlyRootfs}} ' +
  '{{json (index .NetworkSettings.Ports "8000/tcp")}}{{println}}' +
  '{{range .Config.Env}}{{$k := index (split . "=") 0}}' +
  '{{if or (eq $k "DP_LIVE_SUMMARY") (eq $k "DP_LIVE_READER_KEY")}}{{println .}}{{end}}{{end}}';

export function readerKey(raw, health) {
  const [first, ...lines] = raw.trim().split(/\r?\n/);
  const keys = lines.filter(line => /^DP_LIVE_READER_KEY=[0-9a-f]{64}$/i.test(line));
  if (first !== 'true true [{"HostIp":"127.0.0.1","HostPort":"18771"}]' ||
      !lines.includes("DP_LIVE_SUMMARY=manual") || keys.length !== 1 ||
      health.status !== "ready" || health.manual !== true || health.persistent !== false) {
    throw new Error("Unexpected live reader configuration");
  }
  return keys[0].split("=")[1];
}

async function credentials() {
  const { stdout } = await promisify(execFile)(docker,
    ["inspect","--type","container","--format",inspect,"tang-020-live-reader-3"],
    { windowsHide:true, timeout:8000, maxBuffer:8192 });
  const response = await fetch(api(18771)+"/health", {redirect:"error",signal:AbortSignal.timeout(3000)});
  if (!response.ok) throw new Error("Reader unavailable");
  return readerKey(stdout, await response.json());
}

export function gatewayEnv(role, key, feedKey, base = process.env) {
  // No provider keys, preview identity, or inherited routing options.
  const common = Object.fromEntries(Object.entries(base).filter(([name]) =>
    /^(Path|SystemRoot|TEMP|TMP|WINDIR|USERPROFILE)$/i.test(name)));
  Object.assign(common, { READER_SUMMARY:"live", DP_LIVE_READER_URL:api(18771),
    DP_LIVE_READER_KEY:key, MOBILE_TTS_URL:api(8008) });
  if (role === "members") return { ...common, MEMBER_LOCAL:"1", MEMBER_PORT:"4187",
    MEMBER_UPSTREAM:api(18761), KNOWLEDGE_UPSTREAM:api(18765) };
  if (role !== "mobile" || !/^[a-f0-9]{64}$/i.test(feedKey)) throw new Error("Invalid local feed configuration");
  return { ...common, MOBILE_HOST:local, MOBILE_PORT:"4186", MOBILE_LIVE_RELOAD:"0",
    MOBILE_LOCAL_FEED_URL:api(18762), MOBILE_LOCAL_LISTEN_URL:api(18763), DP_MOBILE_FEED_KEY:feedKey };
}

function occupied(port) {
  return new Promise(resolve => {
    const socket = connect({host:local, port});
    const done = value => { socket.destroy(); resolve(value); };
    socket.once("connect", () => done(true)).once("error", e => done(e.code !== "ECONNREFUSED"));
    socket.setTimeout(1200, () => done(true));
  });
}

export async function gateway(role) {
  const key = await credentials();
  const feed = role === "mobile" ? (await readFile(resolve(platform,".local/mobile-feed-dev.key"),"utf8")).trim() : "";
  return fork("scripts/serve-"+role+".mjs", [], { cwd:root, windowsHide:true, execArgv:[],
    stdio:["ignore","ignore","ignore","ipc"], env:gatewayEnv(role,key,feed) });
}

export async function supervise(port, start, { busy=occupied, sleep=delay, running=()=>true } = {}) {
  let retry = 1500;
  while (running()) {
    try {
      if (await busy(port)) {
        await sleep(15000);
        continue; // An existing process owns the port. Never replace or terminate it.
      }
      const since = Date.now();
      const child = await start();
      await new Promise(done => child.once("exit",done).once("error",done));
      if (Date.now() - since > 60000) retry = 1500;
    } catch {
      // Docker may be starting. Never log command output or credentials.
    }
    await sleep(retry);
    retry = Math.min(30000,retry * 2);
  }
}

// Keep only the two already active historical bookmarks after their old servers exit.
// No API, sessions or proxy on these aliases. The fragment never reaches the server.
function bookmark(port) {
  const server = createServer((req,res) => {
    if (req.headers.host !== local+":"+port || req.method !== "GET" || !/^\/(?:\?|$)/.test(req.url)) {
      res.writeHead(404).end();
      return;
    }
    res.writeHead(200, { "Content-Type":"text/html; charset=utf-8", "Cache-Control":"no-store",
      "Referrer-Policy":"no-referrer", "Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; frame-ancestors 'none'" });
    res.end('<!doctype html><meta charset="utf-8"><script>const next=(' + unifiedReader.toString() +
      ')(location.origin,location.hash,true);if(next) location.replace(next)</script>');
  });
  async function listen() {
    if (await occupied(port)) setTimeout(listen,30000);
    else server.listen(port,local);
  }
  server.on("error", () => setTimeout(listen,30000));
  void listen();
}

function run() {
  for (const port of [4173,4183]) bookmark(port);
  void supervise(4186, () => gateway("mobile"));
  void supervise(4187, () => gateway("members"));
  // Existing local dependencies. Never take over a live process or start a queue.
  const hidden = {windowsHide:true,stdio:"ignore"};
  void supervise(18761, async () => {
    await credentials();
    return spawn(pwsh, ["-NoProfile","-NonInteractive","-File","scripts/start-local-api.ps1"], {cwd:platform,...hidden});
  });
  void supervise(8008, () => spawn(resolve(tts,".venv-stream/Scripts/python.exe"),
    ["-m","uvicorn","service:app","--host",local,"--port","8008","--workers","1"], {cwd:tts,...hidden}));
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  if (process.argv.includes("--check")) {
    try {
      gatewayEnv("mobile",await credentials(),(await readFile(resolve(platform,".local/mobile-feed-dev.key"),"utf8")).trim());
      console.log("Reader ready, manual, non-persistent, loopback only");
    } catch {
      console.error("Check Docker, 18771 and local feed credentials");
      process.exitCode = 1;
    }
  } else run();
}
