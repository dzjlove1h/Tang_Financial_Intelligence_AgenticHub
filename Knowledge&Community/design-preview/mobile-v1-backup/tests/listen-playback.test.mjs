import assert from "node:assert/strict";
import test from "node:test";
import { createListenPlayback, mediaNotice } from "../../web/mobile/listen-playback.mjs";

const clip = new Blob(["example audio"], { type: "audio/flac" });

class TestAudio extends EventTarget {
  plays = 0;
  ended = false;
  async play() { this.plays++; this.ended = false; }
  pause() {}
  load() {}
  removeAttribute() { this.src = ""; }
  finish() { this.ended = true; this.dispatchEvent(new Event("ended")); }
}

test("media fallback loads both clips, waits three seconds and advances only after the summary", async () => {
  const audio = new TestAudio();
  const phases = [];
  const submissions = [];
  let continuations = 0;
  const item = { id: "video", listen: { mode: "summary_fallback", fallback_ready: true } };
  const playback = createListenPlayback({
    audio,
    changed: (state) => phases.push(state),
    ended: () => continuations++,
    delay: async (ms) => {
      assert.equal(ms, 3000);
      assert.equal(phases.at(-1).message, mediaNotice);
      audio.finish();
      assert.equal(continuations, 0);
    },
    api: {
      version: async () => item,
      submit: async (_item, options) => { submissions.push(options); return { playback_url: "/test" }; },
      asset: async () => clip,
      prompt: async (voice) => { assert.equal(voice, "Dylan"); return clip; },
    },
  });
  await playback.start(item, { mode: "article", voice: "Dylan" });
  assert.deepEqual(submissions, [{ source: "summary", format: "with_intro", voice: "Dylan" }]);
  assert.equal(audio.plays, 2);
  assert.equal(phases.at(-1).effective, "summary");
  audio.finish();
  assert.equal(continuations, 1);
  playback.cancel();
});

test("direct summary uses the ordinary audio and ignores late data when the track changes", async () => {
  const audio = new TestAudio();
  const phases = [];
  let deliver;
  const pending = new Promise((resolve) => { deliver = resolve; });
  const playback = createListenPlayback({
    audio, changed: (state) => phases.push(state), ended: () => {},
    api: {
      submit: async (item, options) => { assert.equal(options.format, "plain"); return { playback_url: item.id }; },
      asset: (_item, url) => url === "slow" ? pending : Promise.resolve(clip),
      prompt: () => assert.fail("Direct summary should play without the media notice"),
    },
  });
  const old = playback.start({ id: "slow" }, { mode: "summary", voice: "Serena" });
  await Promise.resolve();
  const recent = playback.start({ id: "fresh" }, { mode: "summary", voice: "Dylan" });
  await recent;
  deliver(clip);
  await old;
  assert.equal(audio.plays, 1);
  assert.equal(phases.at(-1).phase, "playing");
  playback.cancel();
});

test("direct media summary reuses the selected prepared voice without the notice", async () => {
  const audio = new TestAudio();
  const submitted = [];
  const playback = createListenPlayback({
    audio, changed: () => {}, ended: () => {},
    api: {
      version: async () => ({ listen: { mode: "summary_fallback", ready_voices: ["Vivian"] } }),
      submit: async (_item, options) => { submitted.push(options); return { playback_url: "/cached" }; },
      asset: async () => clip,
      prompt: () => assert.fail("Direct summary must not play the media notice"),
    },
  });
  const item = { id: "media", listen: { mode: "summary_fallback", ready_voices: [] } };
  await playback.start(item, { mode: "summary", voice: "Vivian" });
  assert.deepEqual(submitted[0], { source: "summary", format: "with_intro", voice: "Vivian" });
  assert.equal(audio.plays, 1);
  await playback.start(item, { mode: "summary", voice: "Serena" });
  assert.deepEqual(submitted[1], { source: "summary", format: "plain", voice: "Serena" });
  playback.cancel();
});

test("queued speech stays pending until the asset arrives and recovers from a blocked automatic play", async () => {
  const audio = new TestAudio();
  const originalPlay = audio.play.bind(audio);
  audio.play = async () => { throw new DOMException("Tap to play", "NotAllowedError"); };
  const phases = [];
  let request;
  const playback = createListenPlayback({
    audio, changed: (state) => phases.push(state), ended: () => {},
    delay: async () => {},
    api: {
      submit: async (_item, options) => { request = options; return { job_id: "job", status: "queued" }; },
      job: async () => ({ status: "succeeded", playback_url: "/cached" }),
      asset: async () => {
        assert.equal(phases.at(-1).message, "正在加载音频");
        return clip;
      },
    },
  });
  await playback.start({ id: "plain", listen: { mode: "article" } }, { mode: "article", voice: "Serena" });
  assert.deepEqual(request, { source: "article", format: "with_intro", voice: "Serena" });
  assert.equal(phases.at(-1).message, "已就绪，点按播放");
  audio.play = originalPlay;
  playback.toggle();
  await Promise.resolve();
  assert.equal(phases.at(-1).phase, "playing");
  playback.cancel();
});

test("long background synthesis can finish after a five-minute wait", async () => {
  const audio = new TestAudio();
  let elapsed = 0;
  let polls = 0;
  const playback = createListenPlayback({
    audio, changed: () => {}, ended: () => {},
    now: () => elapsed,
    delay: async () => { elapsed += 6 * 60 * 1000; },
    api: {
      submit: async () => ({ job_id: "long", status: "queued" }),
      job: async () => ++polls === 1
        ? { status: "running" }
        : { status: "succeeded", playback_url: "/audio" },
      asset: async () => clip,
    },
  });
  await playback.start({ id: "plain", listen: { mode: "article" } }, { mode: "article", voice: "Vivian" });
  assert.equal(audio.plays, 1);
  playback.cancel();
});
