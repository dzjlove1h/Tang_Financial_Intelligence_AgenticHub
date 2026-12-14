import { ApiError, wait } from "./contents-api.mjs";
import { createStreamAudio, speechEvents } from "./listen-stream.mjs";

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
  let promptUrl;
  let phase = "idle";
  let effective = "article";
  let context;
  let live;
  let jobId;

  function unlock() {
    const AudioContext = globalThis.AudioContext || globalThis.webkitAudioContext;
    if (!api.stream || !AudioContext) return;
    try {
      context ??= new AudioContext();
      if (context.state !== "running") void context.resume().catch(() => {});
    } catch {
      context = undefined;
    }
  }

  function publish(next, message = "", error = null) {
    phase = next;
    changed({ phase, message, effective, error });
  }

  function release() {
    live?.pause();
    live = undefined;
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
    if (promptUrl) URL.revokeObjectURL(promptUrl);
    promptUrl = undefined;
  }

  function cancel() {
    const previousJobId = jobId;
    jobId = undefined;
    session?.abort();
    session = undefined;
    phase = "idle";
    release();
    publish("idle");
    return previousJobId;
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
      if (live) {
        if (context.state !== "running") {
          publish("ready", "已就绪，点按播放");
          return;
        }
        publish("playing");
        live.play();
        return;
      }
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
    let record = await api.version(item, signal);
    if (record.listen?.preview_prepare) record = await api.prepare(item, signal);
    const deadline = now() + waitLimit;
    for (let index = 0; ; index++) {
      signal.throwIfAborted();
      const info = record.listen;
      if (info?.mode === "article") return false;
      if (info?.mode === "unavailable") throw new ApiError(404, { kind: "speech_unavailable" });
      if (info?.mode === "summary_fallback" && (info.fallback_ready
        || context && (record.summary_status === "succeeded" || record.summary_preview))) return true;
      if (now() >= deadline) throw new ApiError(0, { kind: "still_waiting" });
      if (!info?.mode) throw new ApiError(404, { kind: "speech_unavailable" });
      publish("preparing", "正在准备 AI 摘要");
      await delay(nextDelay(index), signal);
      record = await api.version(item, signal);
    }
  }

  async function resolveSpeech(item, submitted, signal) {
    let result = submitted;
    if (submitted.job_id) {
      const deadline = now() + waitLimit;
      for (let index = 0; !result.playback_url; index++) {
        if (result.status === "failed") {
          throw new ApiError(503, { kind: result.error_code === "speech_interrupted" ? "speech_interrupted" : "speech_failed" });
        }
        if (result.status === "revoked") throw new ApiError(404, { kind: "speech_unavailable" });
        if (!["queued", "running"].includes(result.status)) throw new ApiError(502, { kind: "invalid_voice_job" });
        if (now() >= deadline) throw new ApiError(0, { kind: "still_waiting" });
        await delay(nextDelay(index, result.ready_at), signal);
        result = await api.job(item, submitted.job_id, signal);
        signal.throwIfAborted();
      }
    }
    if (!live) publish("preparing", "正在加载音频");
    return api.asset(item, result.playback_url, signal);
  }

  async function notice(voice, signal, separate) {
    const clip = await api.prompt(voice, signal);
    signal.throwIfAborted();
    if (separate) {
      promptAudio = createPromptAudio();
      promptAudio.preload = "auto";
      promptAudio.src = typeof clip === "string" ? clip : (promptUrl = URL.createObjectURL(clip));
      await waitForAudio(promptAudio, signal);
    } else {
      await attach(clip, signal);
    }
    signal.throwIfAborted();
    publish("notice", mediaNotice);
    void (promptAudio || audio).play().catch(() => {});
    await delay(3000, signal);
    signal.throwIfAborted();
    effective = "summary";
    releasePrompt();
  }

  async function consume(item, job, signal, onFirstAudio) {
    const deadline = now() + waitLimit;
    let nextChunk = 0;
    for (let attempt = 0; attempt < 3 && now() < deadline; attempt++) {
      const request = new AbortController();
      const cancel = () => request.abort(signal.reason);
      const timeout = setTimeout(() => request.abort(), deadline - now());
      signal.addEventListener("abort", cancel, { once: true });
      try {
        signal.throwIfAborted();
        const stream = await api.stream(item, job.job_id, request.signal, nextChunk);
        for await (const event of speechEvents(stream)) {
          signal.throwIfAborted();
          if (event.type === "audio") {
            const first = nextChunk === 0;
            if (event.sequence !== nextChunk) throw new Error("Unexpected speech sequence");
            live ??= createStreamAudio(context, finish);
            live.append(event);
            nextChunk++;
            attempt = 0;
            if (!first) continue;
            await onFirstAudio().catch((error) => {
              throw new ApiError(error.status || 502, { kind: "speech_prompt_failed" });
            });
            signal.throwIfAborted();
            publish("ready");
            await play(signal);
          } else if (event.type === "completed" && live && event.next_sequence === nextChunk) {
            live.complete();
            return { done: true };
          } else if (event.type === "asset") {
            return { playback_url: event.playback_url };
          } else if (event.type === "error") {
            return { error: new ApiError(event.code === "speech_unavailable" ? 404 : 503, { kind: event.code }) };
          } else if (event.type === "fallback") {
            return job;
          }
        }
      } catch (error) {
        if (signal.aborted || error.kind === "speech_prompt_failed" || [401, 403].includes(error.status)) throw error;
        if ([404, 405].includes(error.status)) return job;
      } finally {
        clearTimeout(timeout);
        signal.removeEventListener("abort", cancel);
        request.abort();
      }
      if (attempt < 2 && now() < deadline) await delay(450, signal);
    }
    return job;
  }

  function finish() {
    publish("finished");
    ended();
  }

  async function start(item, { mode, voice, interruptJobId }) {
    cancel();
    if (mode !== "plaza") unlock();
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
        let notified = false;
        const announce = async (separate) => {
          if (!fallback || notified) return;
          await notice(voice, signal, separate);
          notified = true;
        };
        let result = await api.submit(item, { source, format, voice, ...(interruptJobId && { interruptJobId }) }, signal);
        signal.throwIfAborted();
        if (result.job_id) {
          jobId = result.job_id;
          publish("preparing", "正在生成语音");
          if (context) {
            result = await consume(item, result, signal, () => announce(true));
            if (result.done) {
              if (!signal.aborted) jobId = undefined;
              return;
            }
            if (result.error) throw result.error;
          }
        }
        clip = await resolveSpeech(item, result, signal);
        signal.throwIfAborted();
        jobId = undefined;
        if (live) {
          const position = live.timing().currentTime;
          const paused = phase === "paused" || phase === "ready";
          await attach(clip, signal);
          if (position) {
            await waitForAudio(audio, signal);
            audio.currentTime = Math.min(position, audio.duration || position);
          }
          publish(paused ? "paused" : "ready");
          if (!paused) await play(signal);
          return;
        }
        if (fallback && api.directMedia) {
          await attach(clip, signal);
          clip = undefined;
        }
        await announce(api.directMedia);
      }
      signal.throwIfAborted();
      if (clip) await attach(clip, signal);
      publish("ready");
      await play(signal);
    } catch (error) {
      if (signal.aborted) return;
      jobId = undefined;
      const message = error.kind === "still_waiting" ? "仍在准备语音，可稍后重试或跳过。"
        : error.kind === "speech_interrupted" ? "语音生成已打断，可重新朗读。"
          : [403, 404, 409].includes(error.status) ? "当前内容暂不可朗读。"
            : "语音准备失败，请重试。";
      publish("failed", message, error);
      release();
      current.abort();
    }
  }

  audio.addEventListener("ended", () => {
    if (!live && !session?.signal.aborted && phase === "playing" && audio.ended) finish();
  });
  audio.addEventListener("error", () => {
    if (session && ["ready", "playing", "paused"].includes(phase)) {
      publish("failed", "音频无法播放，请重试。");
    }
  });

  return {
    start,
    cancel,
    unlock,
    timing: () => live ? { ...live.timing(), live: true } : { currentTime: audio.currentTime, duration: audio.duration },
    seek(value) {
      if (live) live.seek(value);
      else audio.currentTime = value;
    },
    toggle() {
      if (phase === "playing") {
        if (live) live.pause();
        else audio.pause();
        publish("paused");
      } else if (session && ["ready", "paused"].includes(phase)) {
        if (!live || context.state === "running") void play(session.signal);
        else {
          const { signal } = session;
          void context.resume().then(() => { if (!signal.aborted) void play(signal); }).catch(() => {});
        }
      }
    },
  };
}
