// 听：从文章里点「听」触发。完整播放器是底部抽屉，收起后变成常驻迷你播放条。
// 原文：中台语音接口（text_source=article）流式朗读。
// 实时摘要用本次已核验文本在内存朗读，正式摘要仍走版本朗读。
// 两种来源都走 audio-engine.mjs，支持保持音调的倍速。
import { createAudioEngine } from "./audio-engine.mjs";
import { listenApi } from "./data.mjs";
import { liveEnabled, speakLive, summaryRun } from "./summary-live.mjs";
import { failedView, materialLine, renderSections, waitingView } from "./summary-view.mjs";
import { button, contentItem, displayTitle, el, errorText, icon, platformBadge, platforms, sheet, toast } from "./ui.mjs";

const clock = (value) => {
  const seconds = Math.max(0, Math.floor(Number.isFinite(value) ? value : 0));
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
};
const BARS = 46;
const RATES = [0.75, 1, 1.25, 1.5, 2];
const rateKey = "lingkuan.mobile.listen-rate.v2";

async function* ndjson(body) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let partial = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (partial + decoder.decode(value, { stream: true })).split("\n");
      partial = lines.pop();
      for (const line of lines) if (line.trim()) yield JSON.parse(line);
    }
  } finally {
    void reader.cancel().catch(() => {});
  }
}

export function createPlayer({ dialog, mini, queue, onChange, onOpenArticle, onBackToSummary }) {
  let item = null;
  let mode = "article";
  let origin = "article";
  let phase = "idle";        // idle | summarizing | preparing | playing | paused | buffering | finished | failed
  let message = "";
  let catalog = null;
  let voice = null;
  let session = null;        // 当前一次朗读的 AbortController
  let jobId = null;
  let unsubscribe = null;
  let summaryState = null;   // 播放器内摘要面板对应的生成
  let ticker;
  let closingTo = null;
  let rate = Number(localStorage.getItem(rateKey)) || 1;
  if (!RATES.includes(rate)) rate = 1;

  const engine = createAudioEngine({
    onEnded: () => { phase = "finished"; render(); if (!liveSummary()) void step(1, true); },
    onUnderrun: (waiting) => {
      if (waiting && phase === "playing") { phase = "buffering"; render(); }
      else if (!waiting && phase === "buffering") { phase = "playing"; render(); }
    },
  });
  engine.setRate(rate);

  // ── 完整播放器 ──
  const collapse = button("icon-btn", icon("chevronDown"), () => close(), { "aria-label": "收起播放器" });
  const heading = el("h2", null, "正在听");
  const toArticle = button("btn small ghost", "看原文", () => { close("article"); if (item) onOpenArticle(item); });
  toArticle.style.cssText = "border-color:#ffffff30;color:inherit";
  const head = el("div", "sheet-head", collapse, heading, toArticle);
  const src = el("div", "p-src");
  const title = el("h3", "p-title");
  const modeArticle = button(null, [icon("text"), "原文"], () => switchMode("article"), { "aria-pressed": "true" });
  const modeSummary = button(null, [icon("spark"), "AI 摘要"], () => switchMode("summary"), { "aria-pressed": "false" });
  const modes = el("div", "p-mode", modeArticle, modeSummary);
  modes.setAttribute("role", "group");
  modes.setAttribute("aria-label", "朗读内容");
  const wave = el("div", "wave");
  for (let index = 0; index < BARS; index++) {
    const bar = el("i");
    bar.style.height = `${18 + 74 * Math.abs(Math.sin(index * 1.7) * Math.cos(index * .37))}%`;
    bar.style.animationDelay = `${-(index % 7) * .18}s`;
    wave.append(bar);
  }
  const status = el("div", "p-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const stage = el("div", "p-stage", wave, status);
  const panel = el("div", "p-summary");     // 摘要模式：先给用户看摘要
  const seek = el("input", "seekbar");
  Object.assign(seek, { type: "range", min: "0", max: "1", step: "0.1", value: "0" });
  seek.setAttribute("aria-label", "播放进度");
  const elapsed = el("span", null, "00:00");
  const duration = el("span", null, "--:--");
  const prev = button(null, icon("prev"), () => void step(-1, keepGoing()), { "aria-label": "上一篇" });
  const back = button("skip", [icon("back15"), el("em", null, "15")], () => nudge(-15), { "aria-label": "后退 15 秒" });
  const play = button("play", null, toggle, { "aria-label": "播放" });
  const fwd = button("skip", [icon("fwd15"), el("em", null, "15")], () => nudge(15), { "aria-label": "前进 15 秒" });
  const next = button(null, icon("next"), () => void step(1, keepGoing()), { "aria-label": "下一篇" });
  const rates = el("div", "rates");
  rates.setAttribute("role", "group");
  rates.setAttribute("aria-label", "倍速");
  for (const value of RATES) rates.append(button("rate", `${value}×`, () => setRate(value), { "aria-pressed": String(value === rate) }));
  const voices = el("div", "voices");
  voices.setAttribute("role", "group");
  voices.setAttribute("aria-label", "音色");
  const upNext = el("div", "queue");
  const body = el("div", "sheet-body", src, title, modes, stage, panel, seek, el("div", "clock", elapsed, duration),
    el("div", "controls", prev, back, play, fwd, next),
    el("div", "p-h", el("span", null, "倍速"), el("small", null, "变速不变调")), rates,
    el("div", "p-h", el("span", null, "音色"), el("small", null, "切换后从头重新合成")), voices,
    el("div", "p-h", el("span", null, "接下来")), upNext);
  dialog.append(el("div", "grabber"), head, body);
  const drawer = sheet(dialog, {
    onClose: () => {
      const target = closingTo;
      closingTo = null;
      render();
      // 从摘要卡片进来的，收起后回到摘要卡片，而不是直接落回原文。
      if (!target && origin === "summary" && item) onBackToSummary?.(item, summaryState);
    },
  });
  seek.addEventListener("input", () => { engine.seek(Number(seek.value)); renderTime(); });

  function close(target = null) {
    closingTo = target;
    drawer.close();
  }

  // ── 迷你播放条 ──
  const miniBar = el("i", "bar");
  const miniCover = el("span", "cover");
  const miniTitle = el("b");
  const miniStatus = el("small");
  const miniOpen = button("mini-open", [miniCover, el("span", null, miniTitle, miniStatus)], () => { drawer.open(); render(); }, { "aria-label": "展开播放器" });
  const miniPlay = button("ctl main", null, toggle, { "aria-label": "播放" });
  const miniNext = button("ctl", icon("next"), () => void step(1, keepGoing()), { "aria-label": "下一篇" });
  const miniClose = button("ctl", icon("close"), stop, { "aria-label": "停止并关闭" });
  mini.append(miniBar, miniOpen, miniPlay, miniNext, miniClose);

  const liveSummary = () => mode === "summary" && liveEnabled() && summaryState?.live !== false;
  const keepGoing = () => ["playing", "buffering", "preparing", "summarizing"].includes(phase);
  const pool = () => {
    const list = queue().filter((entry) => entry.version);
    return item && !list.some((entry) => entry.id === item.id) ? [item, ...list] : list;
  };

  async function loadCatalog() {
    if (catalog) return catalog;
    catalog = await listenApi.catalog();
    voice ??= catalog.voices?.find((entry) => entry.id === catalog.default_voice)?.id ?? catalog.voices?.[0]?.id;
    renderVoices();
    return catalog;
  }

  function renderVoices() {
    voices.replaceChildren(...(catalog?.voices || []).map((entry) => {
      const [name, gender] = (entry.label || entry.id).match(/^(.+?)(女声|男声)?$/).slice(1);
      return button("voice", [el("b", null, entry.id.replace("_", " ")), el("small", null, `${name}${gender || ""}`)],
        () => changeVoice(entry.id), { "aria-pressed": String(entry.id === voice) });
    }));
  }

  function setRate(value) {
    rate = value;
    engine.setRate(value);
    localStorage.setItem(rateKey, String(value));
    for (const node of rates.children) node.setAttribute("aria-pressed", String(node.textContent === `${value}×`));
    render();
  }

  // ── 朗读流程 ──
  function cancelSpeech() {
    session?.abort();
    session = null;
    engine.reset();
    const interrupted = jobId;
    jobId = null;
    return interrupted;
  }

  function fail(text) {
    phase = "failed";
    message = text;
    render();
  }

  function startPlayback() {
    if (phase !== "preparing") return;
    const running = engine.play();
    phase = running ? "playing" : "paused";
    message = running ? "" : "已就绪，点按播放";
    render();
  }

  async function streamInto(response, signal) {
    let first = true;
    for await (const event of ndjson(response)) {
      if (signal.aborted) return "aborted";
      if (event.type === "audio") {
        engine.appendPcm(event.audio_base64, event.sample_rate);
        if (first) { first = false; startPlayback(); }
      } else if (event.type === "completed") {
        engine.complete();
        return "completed";
      } else if (event.type === "asset") {
        return { asset: event.playback_url };
      } else if (event.type === "fallback") {
        return "fallback";
      } else if (event.type === "error") {
        throw Object.assign(new Error(event.code || event.error), { code: event.code, status: event.status === "cancelled" ? 499 : 503 });
      }
    }
    return first ? "empty" : "partial";
  }

  async function loadAsset(target, url, signal) {
    const asset = await listenApi.asset(target, url, signal);
    const data = typeof asset === "string" ? await (await fetch(asset, { signal })).arrayBuffer() : await asset.arrayBuffer();
    signal.throwIfAborted();
    await engine.appendEncoded(data);
    engine.complete();
    startPlayback();
  }

  async function speakVersion(target, signal, interruptJobId, summaryHash) {
    let submitted = await listenApi.submit(target, { source: summaryHash ? "summary" : "article", format: "with_intro", voice, interruptJobId, summaryHash }, signal);
    if (submitted.playback_url) return loadAsset(target, submitted.playback_url, signal);
    jobId = submitted.job_id;
    const result = await streamInto(await listenApi.stream(target, jobId, signal), signal);
    if (result?.asset) {
      // 流已结束且已归档：已经在播就不重复加载。
      if (engine.timing().duration) { engine.complete(); return; }
      return loadAsset(target, result.asset, signal);
    }
    if (result === "fallback" || result === "empty") {
      for (let index = 0; !submitted.playback_url; index++) {
        if (["failed", "revoked"].includes(submitted.status)) throw Object.assign(new Error("speech failed"), { status: 503 });
        await new Promise((resolve) => setTimeout(resolve, index < 4 ? 1500 : 4000));
        signal.throwIfAborted();
        submitted = await listenApi.job(target, jobId, signal);
      }
      return loadAsset(target, submitted.playback_url, signal);
    }
    if (result === "partial") engine.complete();
  }

  async function speakSummary(target, signal, interruptJobId, explicit = false) {
    phase = "summarizing";
    message = "";
    unsubscribe?.();
    const run = summaryRun(target, { explicit, previous: summaryState,
      live: summaryState?.live ?? liveEnabled() });
    summaryState = run;
    unsubscribe = run.subscribe(() => { if (!signal.aborted) renderPanel(); });
    signal.addEventListener("abort", () => run.cancel(), { once: true });
    render();
    await run.done;
    signal.throwIfAborted();
    unsubscribe?.();
    unsubscribe = null;
    if (run.status !== "done") return fail(run.error || "暂无可读摘要");
    phase = "preparing";
    message = "正在准备摘要语音";
    render();
    if (run.live) {
      const response = await speakLive(run, voice, signal);
      const state = await streamInto(response.body, signal);
      if (!signal.aborted && (state !== "completed" || !engine.timing().duration)) {
        throw Object.assign(new Error("incomplete speech"), { status: 503 });
      }
    } else await speakVersion(target, signal, interruptJobId, run.meta.summary_sha256);
  }

  async function begin({ interruptJobId, explicit = false } = {}) {
    const target = item;
    const controller = new AbortController();
    session = controller;
    const { signal } = controller;
    try {
      await loadCatalog();
      if (signal.aborted || target !== item) return;
      if (!voice) return fail("暂无可用音色");
      if (mode === "summary") return await speakSummary(target, signal, interruptJobId, explicit);
      // 没有可读正文（只有视频或图片）时，原文朗读改为朗读已有摘要。
      if (typeof target.bodyText === "string" && !target.bodyText.trim()) {
        if (liveEnabled()) return fail("暂无可朗读的正文，请点 AI 摘要后再听");
        toast("这篇没有可朗读的正文，改为读取已发布的 AI 摘要");
        mode = "summary";
        return await speakSummary(target, signal, interruptJobId);
      }
      phase = "preparing";
      message = "正在生成语音";
      render();
      await speakVersion(target, signal, interruptJobId);
    } catch (error) {
      if (signal.aborted || target !== item) return;
      if ([404, 409].includes(error.status) && mode === "article") {
        if (liveEnabled()) return fail("原文暂不可朗读，请手动选择 AI 摘要");
        toast("这篇没有可朗读的正文，改为读取已发布的 AI 摘要");
        mode = "summary";
        cancelSpeech();
        return void begin();
      }
      if (liveSummary() && error.status === 403) return fail("此版本未获朗读授权");
      if (liveSummary() && error.status === 503) return fail("实时朗读暂不可用，已保留本次摘要");
      if (mode === "summary" && error.status === 409) return fail("摘要已更新，请重新读取");
      if (mode === "summary" && error.status === 404) return fail("此版本暂不可朗读");
      fail(error.status === 499 ? "语音生成已打断，可重新朗读" : error.kind === "timeout" ? "网络超时，请重试" : "语音准备失败，请重试");
    }
  }

  function restartSpeech({ interrupt = false, explicit = false } = {}) {
    unsubscribe?.();
    unsubscribe = null;
    const interruptJobId = cancelSpeech();
    void begin({ explicit, interruptJobId: interrupt ? interruptJobId : undefined });
  }

  function changeVoice(id) {
    if (id === voice) return;
    voice = id;
    renderVoices();
    toast(`已切换为 ${id.replace("_", " ")}`);
    if (liveSummary() && phase === "summarizing") return;
    if (item && phase !== "idle") restartSpeech({ interrupt: true });
  }

  function switchMode(nextMode) {
    if (nextMode === mode || !item) return;
    mode = nextMode;
    engine.unlock();
    restartSpeech({ interrupt: true, explicit: nextMode === "summary" });
  }

  function toggle() {
    if (!item) return;
    if (phase === "playing" || phase === "buffering") { engine.pause(); phase = "paused"; message = ""; render(); }
    else if (phase === "paused") {
      engine.unlock();
      if (engine.timing().duration) { engine.play(); phase = "playing"; message = ""; render(); }
    } else if (["failed", "idle", "finished"].includes(phase)) { engine.unlock(); restartSpeech({ explicit: liveSummary() }); }
  }

  function nudge(seconds) {
    const timing = engine.timing();
    if (!timing.duration) return;
    engine.seek(Math.max(0, Math.min(timing.duration - .2, timing.currentTime + seconds)));
    renderTime();
  }

  async function step(direction, keepPlaying) {
    const list = pool();
    const index = list.findIndex((entry) => entry.id === item?.id);
    const target = list[index + direction];
    if (!target) {
      toast(direction > 0 ? (keepPlaying ? "这一组已经听完了" : "已经是最后一篇") : "已经是第一篇");
      return;
    }
    unsubscribe?.();
    cancelSpeech();
    item = target;
    summaryState = null;
    phase = "idle";
    render();
    if (keepPlaying && !liveSummary()) void begin();
  }

  function stop() {
    unsubscribe?.();
    cancelSpeech();
    item = null;
    phase = "idle";
    close("stop");
    render();
  }

  // ── 渲染 ──
  function statusInfo() {
    if (phase === "summarizing" && liveSummary()) return { text: "正在准备实时摘要", sub: "生成完成后朗读", busy: true };
    if (phase === "summarizing") return { text: "正在读取 AI 摘要", sub: "读取完成后朗读", busy: true };
    if (phase === "preparing") return { text: message || "正在准备语音", sub: "首段语音到了就开始播放", busy: true };
    if (phase === "buffering") return { text: "正在继续合成", sub: "马上接着播放", busy: true };
    if (phase === "failed") return { text: message || "语音准备失败", sub: "点播放键重试", error: true };
    if (phase === "paused" && message) return { text: message, sub: "" };
    if (phase === "finished") return { text: "这篇已经听完", sub: liveSummary() ? "再次播放复用本次摘要" : "自动切到下一篇" };
    return null;
  }

  function renderPanel() {
    panel.hidden = mode !== "summary";
    if (mode !== "summary") return;
    const run = summaryState;
    if (!run && liveSummary()) { panel.replaceChildren(el("p", "sum-note", "点击播放，实时生成本篇摘要并朗读")); return; }
    if (!run || (!run.text && run.status === "running")) { panel.replaceChildren(waitingView(run?.stage)); return; }
    if (!run.text && run.status === "failed") { panel.replaceChildren(failedView(run.error, null, run)); return; }
    const follow = panel.scrollHeight - panel.scrollTop - panel.clientHeight < 60;
    panel.replaceChildren(...renderSections(run.text, run.status === "running"));
    if (run.material?.legacy || run.live && run.material) panel.append(materialLine(run.material));
    if (follow && run.status === "running") panel.scrollTop = panel.scrollHeight;
  }

  function renderTime() {
    const timing = engine.timing();
    const active = ["playing", "paused", "buffering", "finished"].includes(phase);
    const now = active ? timing.currentTime : 0;
    seek.disabled = !timing.duration || !active;
    seek.max = String(timing.duration || 1);
    seek.value = String(now);
    elapsed.textContent = clock(now);
    duration.textContent = !active || !timing.duration ? "--:--" : timing.complete ? clock(timing.duration) : "合成中";
    const ratio = timing.duration ? now / timing.duration : 0;
    [...wave.children].forEach((bar, index) => bar.classList.toggle("past", index / BARS < ratio));
    miniBar.style.width = `${ratio * 100}%`;
    back.disabled = fwd.disabled = seek.disabled;
  }

  function icons(target, info, small) {
    const loading = info?.busy && phase !== "buffering";
    const playing = phase === "playing" || phase === "buffering";
    target.replaceChildren(loading ? el("span", "spinner") : icon(playing ? "pause" : phase === "failed" ? "refresh" : "play"));
    if (loading && small) target.firstChild.style.cssText = "width:20px;height:20px;border-color:#ffffff40;border-top-color:#fff";
    if (phase === "failed") target.firstChild.style.cssText = `fill:none;stroke:currentColor;stroke-width:2.2${small ? ";width:21px;height:21px" : ""}`;
    target.setAttribute("aria-label", loading ? "正在准备" : playing ? "暂停" : phase === "failed" ? "重试" : "播放");
  }

  function render() {
    mini.hidden = !item || drawer.isOpen;
    document.documentElement.style.setProperty("--mini", item && !drawer.isOpen ? "66px" : "0px");
    onChange?.({ item, phase, mode });
    if (!item) return;
    const list = pool();
    const index = list.findIndex((entry) => entry.id === item.id);
    const label = mode === "summary" ? "AI 摘要" : "原文";
    src.replaceChildren(platformBadge(item.platform), `${item.author || platforms.get(item.platform) || ""} · ${label}`);
    title.textContent = displayTitle(item);
    modeArticle.setAttribute("aria-pressed", String(mode === "article"));
    modeSummary.setAttribute("aria-pressed", String(mode === "summary"));
    dialog.classList.toggle("p-sheet-playing", phase === "playing");
    const info = statusInfo();
    stage.hidden = mode === "summary";
    status.hidden = !info;
    status.className = info?.error ? "p-status err" : "p-status";
    status.replaceChildren(...(info ? [info.busy ? el("span", "spinner") : info.error ? icon("alert") : "", el("span", null, info.text), el("small", null, info.sub)] : []));
    renderPanel();
    // 摘要模式下，语音状态以一行提示显示在摘要上方（摘要本身失败时，失败卡片已经说明原因）。
    const summaryFailed = summaryState?.status === "failed" && !summaryState.text;
    if (mode === "summary" && info && phase !== "summarizing" && !summaryFailed) {
      panel.prepend(el("p", info.error ? "p-inline err" : "p-inline", info.busy ? el("span", "spinner") : info.error ? icon("alert") : "", info.text));
    }
    icons(play, info, false);
    icons(miniPlay, info, true);
    prev.disabled = index <= 0;
    next.disabled = miniNext.disabled = index < 0 || index >= list.length - 1;

    upNext.replaceChildren(...list.slice(index + 1, index + 5).map((entry) => contentItem(entry, () => {
      unsubscribe?.();
      cancelSpeech();
      item = entry;
      summaryState = null;
      phase = "idle";
      render();
      if (!liveSummary()) void begin();
    }, { compact: true })));
    if (!upNext.childElementCount) upNext.append(el("p", "p-src", "列表里没有更多文章"));

    miniCover.replaceChildren(platformBadge(item.platform, true));
    miniTitle.textContent = displayTitle(item);
    miniStatus.className = phase === "failed" ? "err" : "";
    miniStatus.textContent = info ? info.text : phase === "playing" ? `正在播放 · ${label} · ${rate}×` : "已暂停 · 点按继续";
    miniBar.classList.toggle("indeterminate", Boolean(info?.busy));

    clearInterval(ticker);
    if (phase === "playing" || phase === "buffering") ticker = setInterval(renderTime, 250);
    renderTime();
  }

  window.addEventListener("pagehide", () => cancelSpeech());

  return {
    listen(target, nextMode = "article", options = {}) {
      origin = options.origin || "article";
      engine.unlock();
      if (item?.id === target.id && item.version === target.version && mode === nextMode &&
          (!options.previous?.live || options.previous.meta?.receipt === summaryState?.meta?.receipt) &&
          !["failed", "idle"].includes(phase)) {
        drawer.open();
        render();
        return;
      }
      unsubscribe?.();
      cancelSpeech();
      item = target;
      mode = nextMode;
      summaryState = options.previous || null;
      phase = "idle";
      drawer.open();
      render();
      void begin({ explicit: nextMode === "summary" && !options.previous });
    },
    current: () => item,
  };
}
