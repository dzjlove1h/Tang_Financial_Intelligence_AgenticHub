import { ApiError, wait } from "./contents-api.mjs";

export const mediaNotice = "该文章将使用AI摘要来解读";
const waitLimit = 60 * 60 * 1000;

function nextDelay(index, readyAt) {
  const retryAt = Date.parse(readyAt);
  const interval = index >= 12 ? 15000 : [1200, 2000, 3000, 5000][Math.min(index, 3)];
  return Math.max(interval,
    Number.isFinite(retryAt) ? Math.min(15000, retryAt - Date.now()) : 0);
}

function waitForAudio(player, signal) {
  if (player.readyState >= 3) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => fail("timeout"), 60000);
    const complete = () => { clean(); resolve(); };
    const fail = (kind = "invalid_audio") => { clean(); reject(new ApiError(0, { kind })); };
    const onError = () => fail();
    const abort = () => { clean(); reject(signal.reason); };
    function clean() {
      clearTimeout(timeout);
      player.removeEventListener("canplay", complete);
      player.removeEventListener("error", onError);
      signal.removeEventListener("abort", abort);
    }
    player.addEventListener("canplay", complete, { once: true });
    player.addEventListener("error", onError, { once: true });
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) abort();
    else if (player.error) onError();
  });
}

export function createListenPlayback({ audio, api, changed, ended, delay = wait, now = Date.now,
  createPromptAudio = () => new Audio() }) {
  let session;
  let objectUrl;
  let promptAudio;
  let phase = "idle";
  let effective = "article";

  function publish(next, message = "", error = null) {
    phase = next;
    changed({ phase, message, effective, error });
  }

  function release() {
    releasePrompt();
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = null;
  }

  function releasePrompt() {
    if (!promptAudio) return;
    promptAudio.pause();
    promptAudio.removeAttribute("src");
    promptAudio.load();
    promptAudio = null;
  }

  function cancel() {
    session?.abort();
    session = undefined;
    phase = "idle";
    release();
    publish("idle");
  }

  async function attach(blob, signal) {
    if (typeof blob === "string") {
      release();
      audio.preload = "auto";
      audio.src = blob;
      await waitForAudio(audio, signal);
      return;
    }
    if (!(blob instanceof Blob) || !blob.size || !blob.type.startsWith("audio/")) {
      throw new ApiError(502, { kind: "invalid_audio" });
    }
    release();
    objectUrl = URL.createObjectURL(blob);
    audio.src = objectUrl;
  }

  async function play(signal) {
    try {
      await audio.play();
      if (!signal.aborted) publish("playing");
    } catch (error) {
      if (signal.aborted) return;
      if (error.name === "NotAllowedError") publish("ready", "已就绪，点按播放");
      else publish("failed", "音频无法播放，请重试。", error);
    }
  }

  async function versionReady(item, signal) {
    if (item.listen?.mode === "article") return false;
    let info = (await api.version(item, signal)).listen;
    if (info?.preview_prepare) info = (await api.prepare(item, signal)).listen;
    const deadline = now() + waitLimit;
    for (let index = 0; ; index++) {
      signal.throwIfAborted();
      if (info?.mode === "article") return false;
      if (info?.mode === "unavailable") throw new ApiError(404, { kind: "speech_unavailable" });
      if (info?.mode === "summary_fallback" && info.fallback_ready) return true;
      if (now() >= deadline) throw new ApiError(0, { kind: "still_waiting" });
      if (info?.mode === "summary_fallback") {
        publish("preparing", "正在准备 AI 摘要");
        await delay(nextDelay(index), signal);
      }
      info = (await api.version(item, signal)).listen;
      if (!info?.mode) throw new ApiError(404, { kind: "speech_unavailable" });
    }
  }

  async function resolveSpeech(item, options, signal) {
    const submitted = await api.submit(item, options, signal);
    signal.throwIfAborted();
    let result = submitted;
    if (submitted.job_id) {
      publish("preparing", "正在生成语音");
      const deadline = now() + waitLimit;
      for (let index = 0; !result.playback_url; index++) {
        if (result.status === "failed") throw new ApiError(503, { kind: "speech_failed" });
        if (result.status === "revoked") throw new ApiError(404, { kind: "speech_unavailable" });
        if (!["queued", "running"].includes(result.status)) throw new ApiError(502, { kind: "invalid_voice_job" });
        if (now() >= deadline) throw new ApiError(0, { kind: "still_waiting" });
        await delay(nextDelay(index, result.ready_at), signal);
        result = await api.job(item, submitted.job_id, signal);
        signal.throwIfAborted();
      }
    }
    publish("preparing", "正在加载音频");
    return api.asset(item, result.playback_url, signal);
  }

  async function start(item, { mode, voice }) {
    cancel();
    const current = new AbortController();
    session = current;
    const { signal } = current;
    effective = mode;
    publish("preparing", "正在准备语音");
    try {
      let clip;
      if (mode === "plaza") {
        const url = `/demo-audio/${voice}-post-${item.id}.mp3`;
        if (api.directMedia) clip = url;
        else {
          const response = await fetch(url, { signal });
          if (!response.ok) throw new ApiError(response.status);
          clip = await response.blob();
        }
      } else {
        const fallback = mode === "article" && await versionReady(item, signal);
        const source = fallback || mode === "summary" ? "summary" : "article";
        let format = mode === "article" ? "with_intro" : "plain";
        if (mode === "summary" && item.listen?.mode === "summary_fallback") {
          const info = (await api.version(item, signal)).listen;
          signal.throwIfAborted();
          if (info?.ready_voices?.includes(voice)) format = "with_intro";
        }
        if (fallback) {
          const [notice, summary] = await Promise.all([
            api.prompt(voice, signal),
            resolveSpeech(item, { source, format, voice }, signal),
          ]);
          signal.throwIfAborted();
          if (api.directMedia) {
            await attach(summary, signal);
            promptAudio = createPromptAudio();
            promptAudio.preload = "auto";
            promptAudio.src = notice;
            await waitForAudio(promptAudio, signal);
          } else {
            await attach(notice, signal);
          }
          signal.throwIfAborted();
          publish("notice", mediaNotice);
          void (promptAudio || audio).play().catch(() => {});
          await delay(3000, signal);
          signal.throwIfAborted();
          effective = "summary";
          if (api.directMedia) releasePrompt();
          else clip = summary;
        } else {
          clip = await resolveSpeech(item, { source, format, voice }, signal);
        }
      }
      signal.throwIfAborted();
      if (clip) await attach(clip, signal);
      publish("ready");
      await play(signal);
    } catch (error) {
      if (signal.aborted) return;
      const message = error.kind === "still_waiting" ? "仍在准备语音，可稍后重试或跳过。"
        : [403, 404, 409].includes(error.status) ? "当前内容暂不可朗读。"
          : "语音准备失败，请重试。";
      publish("failed", message, error);
      release();
      current.abort();
    }
  }

  audio.addEventListener("ended", () => {
    if (!session?.signal.aborted && phase === "playing" && audio.ended) {
      publish("finished");
      ended();
    }
  });
  audio.addEventListener("error", () => {
    if (session && ["ready", "playing", "paused"].includes(phase)) {
      publish("failed", "音频无法播放，请重试。");
    }
  });

  return {
    start,
    cancel,
    toggle() {
      if (phase === "playing") {
        audio.pause();
        publish("paused");
      } else if (session && ["ready", "paused"].includes(phase)) {
        void play(session.signal);
      }
    },
  };
}
