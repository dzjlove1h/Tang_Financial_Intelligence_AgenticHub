import { loadSamples } from "./demo-plaza.mjs";
import { createListenPlayback } from "./listen-playback.mjs";
import { element, errorMessage, sourceMeta } from "./view.mjs";

const demoVoices = [{ id: "huihui", label: "慧慧" }, { id: "kangkang", label: "康康" }];
const clock = (value) => {
  const seconds = Math.floor(Number.isFinite(value) ? value : 0);
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
};

export function mountListen(root, api) {
  const byId = (id) => root.querySelector(`#listen-${id}`);
  const audio = byId("audio");
  const icon = byId("play");
  const play = byId("toggle");
  const voice = byId("voice");
  const prev = byId("prev");
  const next = byId("next");
  const track = byId("track");
  const meta = byId("meta");
  const seek = byId("seek");
  const status = byId("status");
  const wave = byId("wave");
  const preparation = byId("preparation");
  const progress = preparation.firstElementChild;
  const modeButtons = root.querySelectorAll("[data-listen-mode]");
  const positions = new Map();
  let mode = "article";
  let platform = "";
  let visible = false;
  let articles = [];
  let demos = [];
  let cursor = null;
  let catalog;
  let musicVoice;
  let demoVoice = "huihui";
  let listRequest;
  let catalogRequest;
  let loaded = false;
  let selected;
  let listNote = "";
  let state = { phase: "idle" };
  let barTimer;
  let hideTimer;
  let audioTimer;
  let wasPreparing = false;
  let revision = 0;
  let startingRevision;

  wave.replaceChildren(...Array.from({ length: 52 }, (_, i) => {
    const line = element("i");
    line.style.height = `${12 + 63 * Math.abs(Math.sin(i * 1.95) * Math.cos(i * .31)) * Math.sin((i + 4) * Math.PI / 60)}%`;
    return line;
  }));

  function pool() {
    if (mode === "plaza") return demos;
    return mode === "summary" ? articles.filter((item) => item.summaryStatus === "succeeded") : articles;
  }

  function closeProgress() {
    clearTimeout(barTimer);
    clearTimeout(hideTimer);
    preparation.hidden = true;
    wave.hidden = false;
    progress.classList.remove("is-building", "is-ready");
  }

  function showProgress(nextState) {
    const preparing = nextState === "preparing";
    if (preparing && !wasPreparing) {
      closeProgress();
      barTimer = setTimeout(() => {
        if (state.phase !== "preparing") return;
        wave.hidden = true;
        preparation.hidden = false;
        progress.classList.add("is-building");
      }, 250);
    }
    if (!preparing && wasPreparing) {
      clearTimeout(barTimer);
      if (["ready", "notice"].includes(nextState) && !preparation.hidden) {
        progress.classList.replace("is-building", "is-ready");
        hideTimer = setTimeout(closeProgress, 150);
      } else closeProgress();
    }
    if (nextState === "idle") closeProgress();
    wasPreparing = preparing;
  }

  const playback = createListenPlayback({
    audio, api,
    changed(update) {
      state = update;
      showProgress(update.phase);
      if (update.phase === "playing" && playback.timing().live) audioTimer ??= setInterval(renderAudio, 160);
      else {
        clearInterval(audioTimer);
        audioTimer = undefined;
      }
      render();
    },
    ended() {
      void step(1, true);
    },
  });

  function renderAudio() {
    const timing = playback.timing();
    const duration = Number.isFinite(timing.duration) ? timing.duration : 0;
    const isTrack = ["ready", "playing", "paused", "finished"].includes(state.phase);
    seek.disabled = !duration || !isTrack;
    seek.max = duration || 1;
    seek.value = isTrack ? timing.currentTime || 0 : 0;
    byId("elapsed").textContent = clock(isTrack ? timing.currentTime : 0);
    byId("duration").textContent = duration && isTrack && (!timing.live || timing.complete) ? clock(duration) : "—";
  }

  function render() {
    const entries = pool();
    const index = entries.findIndex((item) => item.id === selected?.id);
    const loading = state.phase === "preparing" || state.phase === "notice";
    const playing = state.phase === "playing";
    const ready = state.phase === "ready" || state.phase === "paused";
    track.textContent = selected?.title || "选择要朗读的内容";
    meta.replaceChildren();
    if (selected) {
      if (mode === "plaza") meta.textContent = `${selected.author} · 演示数据`;
      else meta.append(sourceMeta(selected));
      if (state.effective === "summary" && !["idle", "notice"].includes(state.phase)) meta.append(" · AI 摘要");
    }
    status.classList.toggle("media-notice", state.phase === "notice");
    status.textContent = state.message || listNote;
    const label = loading ? "正在准备" : playing ? "暂停朗读" : ready ? "继续朗读"
      : state.phase === "failed" ? "重试朗读" : "开始朗读";
    play.textContent = label;
    icon.setAttribute("aria-label", loading || playing || ready ? label : "播放");
    icon.textContent = playing ? "Ⅱ" : "▶";
    play.disabled = icon.disabled = loading || (!selected && (!listNote || Boolean(listRequest)));
    prev.disabled = index <= 0 || Boolean(listRequest);
    next.disabled = Boolean(listRequest) || (index + 1 >= entries.length && (mode === "plaza" || !cursor));
    for (const button of modeButtons) button.setAttribute("aria-pressed", String(button.dataset.listenMode === mode));
    renderAudio();
  }

  function renderVoices() {
    const voices = mode === "plaza" ? demoVoices : catalog?.voices || [];
    voice.replaceChildren(...voices.map((option) =>
      new Option(option.label || option.id, option.id)));
    voice.value = (mode === "plaza" ? demoVoice : musicVoice) || "";
    voice.disabled = voices.length === 0;
  }

  async function getCatalog() {
    if (catalog) return catalog;
    if (catalogRequest) return catalogRequest.result;
    const pending = { controller: new AbortController() };
    catalogRequest = pending;
    pending.result = (async () => {
      const result = await api.catalog(pending.controller.signal);
      pending.controller.signal.throwIfAborted();
      catalog = result;
      musicVoice = result.voices?.find((entry) => entry.id === result.default_voice)?.id
        ?? result.voices?.[0]?.id;
      renderVoices();
      return catalog;
    })().finally(() => {
      if (catalogRequest === pending) catalogRequest = null;
    });
    return pending.result;
  }

  async function load({ more = false } = {}) {
    if (listRequest) return listRequest.result;
    const pending = { controller: new AbortController() };
    const startingMode = mode;
    listRequest = pending;
    listNote = "正在加载朗读内容…";
    render();
    pending.result = (async () => {
      try {
        if (startingMode === "plaza") {
          const samples = await loadSamples();
          pending.controller.signal.throwIfAborted();
          demos = samples.posts.map((post) => ({ id: post.id, title: post.body, author: post.name, version: 1 }));
        } else {
          const requestedCursor = more ? cursor : null;
          const page = await api.list({ platform, cursor: requestedCursor, signal: pending.controller.signal });
          pending.controller.signal.throwIfAborted();
          const merged = new Map((more ? articles : []).map((item) => [item.id, item]));
          for (const item of page.items) if (item.version) merged.set(item.id, item);
          if (selected && !merged.has(selected.id)) merged.set(selected.id, selected);
          articles = [...merged.values()];
          cursor = page.nextCursor === requestedCursor ? null : page.nextCursor;
          loaded = true;
        }
        selected ??= pool().find((item) => item.id === positions.get(mode)) || pool()[0];
        listNote = selected ? "" : mode === "summary" ? "当前列表暂无可朗读的 AI 摘要。" : "暂无可朗读内容。";
      } catch (error) {
        if (!pending.controller.signal.aborted) listNote = errorMessage(error);
      } finally {
        if (listRequest === pending) {
          listRequest = null;
          render();
        }
      }
    })();
    return pending.result;
  }

  function abortList() {
    listRequest?.controller.abort();
    listRequest = null;
  }

  function select(item) {
    playback.cancel();
    selected = item;
    if (item) positions.set(mode, item.id);
    listNote = "";
    render();
  }

  async function start(interruptJobId) {
    const token = revision;
    if (startingRevision === token) return;
    startingRevision = token;
    try {
      if (!selected) await load();
      if (revision !== token || !selected || !visible) return;
      const snapshot = { item: selected, mode };
      if (mode !== "plaza") await getCatalog();
      if (revision !== token || !visible) return;
      const selectedVoice = snapshot.mode === "plaza" ? demoVoice : musicVoice;
      if (!selectedVoice) {
        listNote = "暂无可用音色。";
        render();
        return;
      }
      await playback.start(snapshot.item, { mode: snapshot.mode, voice: selectedVoice, interruptJobId });
    } catch (error) {
      if (revision === token && visible) {
        listNote = errorMessage(error);
        render();
      }
    } finally {
      if (startingRevision === token) startingRevision = undefined;
    }
  }

  async function step(direction, keepPlaying = false) {
    const token = ++revision;
    playback.cancel();
    const currentId = selected?.id;
    const index = pool().findIndex((item) => item.id === currentId);
    let item = pool()[index + direction];
    while (!item && direction === 1 && cursor && mode !== "plaza") {
      const requestedCursor = cursor;
      await load({ more: true });
      if (token !== revision || !visible) return;
      item = pool()[pool().findIndex((entry) => entry.id === currentId) + 1];
      if (!item && cursor === requestedCursor) return;
    }
    if (!item) {
      if (keepPlaying && selected) listNote = "本组内容已播完";
      render();
      return;
    }
    select(item);
    if (keepPlaying) void start();
  }

  function changeMode(value) {
    if (mode === value) return;
    revision++;
    abortList();
    mode = value;
    select(pool().find((item) => item.id === positions.get(mode)) || pool()[0]);
    renderVoices();
    if (mode === "plaza" ? !demos.length : !loaded) void load();
    else if (mode === "summary" && !selected && cursor) void step(1);
  }

  function toggle() {
    if (["playing", "ready", "paused"].includes(state.phase)) playback.toggle();
    else if (!["preparing", "notice"].includes(state.phase)) {
      if (mode !== "plaza") playback.unlock();
      void start();
    }
  }

  for (const control of [play, icon]) control.addEventListener("click", toggle);
  const shouldContinue = () => ["playing", "preparing", "notice"].includes(state.phase);
  prev.addEventListener("click", () => void step(-1, shouldContinue()));
  next.addEventListener("click", () => void step(1, shouldContinue()));
  for (const button of modeButtons) button.addEventListener("click", () => changeMode(button.dataset.listenMode));
  voice.addEventListener("change", () => {
    if (mode === "plaza") demoVoice = voice.value;
    else musicVoice = voice.value;
    const keepPlaying = ["preparing", "notice", "playing", "ready"].includes(state.phase);
    revision++;
    const interruptJobId = playback.cancel();
    if (keepPlaying) void start(interruptJobId);
  });
  for (const event of ["loadedmetadata", "timeupdate", "durationchange"]) audio.addEventListener(event, renderAudio);
  seek.addEventListener("input", () => { if (!seek.disabled) playback.seek(Number(seek.value)); });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && visible && ["preparing", "notice"].includes(state.phase)) {
      revision++;
      playback.cancel();
    }
  });
  window.addEventListener("pagehide", () => playback.cancel());

  return {
    show(filter, initial) {
      visible = true;
      if (platform !== filter) {
        platform = filter;
        articles = [];
        cursor = null;
        loaded = false;
        if (mode !== "plaza") select(undefined);
      }
      if (initial) {
        if (initial.mode !== "plaza") playback.unlock();
        revision++;
        abortList();
        mode = initial.mode;
        const item = initial.item;
        articles = [item, ...articles.filter((entry) => entry.id !== item.id)];
        select(item);
        renderVoices();
        void start();
        if (!loaded) void load();
      } else if (mode !== "plaza" && !loaded || mode === "plaza" && !demos.length) {
        void load();
      }
      if (mode !== "plaza") void getCatalog().catch(() => {});
      render();
    },
    hide() {
      visible = false;
      revision++;
      abortList();
      catalogRequest?.controller.abort();
      catalogRequest = null;
      playback.cancel();
    },
    reset() {
      this.hide();
      articles = [];
      selected = undefined;
      catalog = null;
      musicVoice = undefined;
      loaded = false;
      cursor = null;
      positions.clear();
      listNote = "当前会话暂不可朗读，请重试。";
      visible = !root.hidden;
      renderVoices();
      render();
    },
  };
}
