// 流式播放引擎：边收 PCM 边播，支持暂停、拖动和倍速。
// 倍速用 WSOLA 时域拉伸实现，保持音调不变（直接改播放速率会把人声变尖）。
// 只保留原始 PCM；倍速、拖动时从当前位置重新拉伸，按需预排约 6 秒，避免一次性占用主线程。

const FRAME = 960;           // 40ms @ 24kHz
const HOP = FRAME / 2;       // 合成步长
const SEEK = 160;            // 相位对齐搜索范围（样本）
const AHEAD = 6;             // 预排秒数
const FEED = 12000;          // 每次送入拉伸器的样本数（0.5s @ 24kHz）

const hann = new Float32Array(FRAME).map((_, index) => 0.5 - 0.5 * Math.cos((2 * Math.PI * index) / (FRAME - 1)));

// 流式 WSOLA：push() 持续输入，返回已可输出的样本；flush() 输出剩余尾巴。
class Stretcher {
  constructor(rate) {
    this.rate = rate;
    this.input = new Float32Array(0);
    this.offset = 0;      // input[0] 对应的绝对输入位置
    this.frame = 0;       // 已输出帧数
    this.prev = -1;       // 上一帧采用的绝对输入位置
    this.tail = new Float32Array(HOP); // 上一帧后半段（待与下一帧叠加）
  }

  push(samples, final = false) {
    if (this.rate === 1) return samples;
    const merged = new Float32Array(this.input.length + samples.length);
    merged.set(this.input);
    merged.set(samples, this.input.length);
    this.input = merged;
    const out = [];
    const end = this.offset + this.input.length;
    for (;;) {
      const ideal = Math.round(this.frame * HOP * this.rate);
      if (ideal + FRAME + SEEK + HOP >= end) break;
      let best = ideal;
      if (this.prev >= 0) {
        const natural = this.prev + HOP;
        let score = -Infinity;
        for (let delta = -SEEK; delta <= SEEK; delta += 2) {
          const candidate = ideal + delta;
          if (candidate < this.offset) continue;
          let sum = 0;
          for (let index = 0; index < HOP; index += 2) {
            sum += this.input[natural - this.offset + index] * this.input[candidate - this.offset + index];
          }
          if (sum > score) { score = sum; best = candidate; }
        }
      }
      const base = best - this.offset;
      const chunk = new Float32Array(HOP);
      for (let index = 0; index < HOP; index++) {
        // 50% 重叠的 Hann 窗之和恒为 1，无需归一化。
        chunk[index] = this.tail[index] + this.input[base + index] * hann[index];
        this.tail[index] = this.input[base + HOP + index] * hann[HOP + index];
      }
      out.push(chunk);
      this.prev = best;
      this.frame++;
      // 丢弃不再需要的输入
      const keep = Math.max(0, Math.min(this.prev, Math.round(this.frame * HOP * this.rate) - SEEK) - this.offset);
      if (keep > FEED) { this.input = this.input.slice(keep); this.offset += keep; }
    }
    // 结束时输出最后一帧的淡出尾巴；不足一帧的残余（约 0.1 秒）通常是静音，直接舍弃。
    if (final) out.push(this.tail.slice());
    const total = out.reduce((sum, part) => sum + part.length, 0);
    const result = new Float32Array(total);
    let at = 0;
    for (const part of out) { result.set(part, at); at += part.length; }
    return result;
  }
}

// iPhone 打开静音键时，WebAudio 默认按“环境音”处理：外放被静音，耳机不受影响。
// 把页面音频会话设为媒体播放。Safari 17 起用 Audio Session API；
// 更早的 iOS 循环播放一段静音 <audio>，让 WebAudio 跟随媒体播放类别输出到扬声器。
function isAppleTouch() {
  const nav = globalThis.navigator;
  if (!nav) return false;
  return /iP(hone|ad|od)/.test(nav.userAgent || "") || (nav.platform === "MacIntel" && nav.maxTouchPoints > 1);
}

function silentWavUrl() {
  const samples = 2000; // 0.25 秒，8 kHz、8 位单声道
  const bytes = new Uint8Array(44 + samples);
  const view = new DataView(bytes.buffer);
  const text = (at, value) => { for (let index = 0; index < value.length; index++) bytes[at + index] = value.charCodeAt(index); };
  text(0, "RIFF"); view.setUint32(4, 36 + samples, true); text(8, "WAVE");
  text(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, 8000, true); view.setUint32(28, 8000, true); view.setUint16(32, 1, true); view.setUint16(34, 8, true);
  text(36, "data"); view.setUint32(40, samples, true);
  bytes.fill(128, 44);
  return URL.createObjectURL(new Blob([bytes], { type: "audio/wav" }));
}

export function createPlaybackSession() {
  let keeper = null;
  return {
    start() {
      const session = globalThis.navigator?.audioSession;
      if (session) {
        try { if (session.type !== "playback") session.type = "playback"; } catch { /* 不支持时忽略 */ }
        return;
      }
      if (!isAppleTouch() || !globalThis.document) return;
      if (!keeper) {
        keeper = document.createElement("audio");
        keeper.loop = true;
        keeper.preload = "auto";
        keeper.setAttribute("playsinline", "");
        keeper.setAttribute("x-webkit-airplay", "deny");
        keeper.src = silentWavUrl();
      }
      if (keeper.paused) void keeper.play()?.catch?.(() => {});
    },
    stop() { if (keeper && !keeper.paused) keeper.pause(); },
  };
}

export function createAudioEngine({ onEnded, onUnderrun } = {}) {
  const AudioContextClass = globalThis.AudioContext || globalThis.webkitAudioContext;
  let context = null;
  let rate = 1;
  let sampleRate = 24000;
  let chunks = [];          // Float32Array[]，原始 PCM
  let total = 0;            // 原始样本总数
  let complete = false;
  let playing = false;
  let position = 0;         // 暂停时的原始位置（秒）
  let stretcher = null;
  let fedUpTo = 0;          // 已送入拉伸器的原始样本位置
  let nextTime = 0;         // 下一段音频排到的 AudioContext 时间
  let outSource = 0;        // 已排出的原始样本位置（按输出长度 × 倍速推算）
  let nodes = [];           // {node, when, duration, srcStart, srcEnd}
  let timer = null;
  let ended = false;
  const output = createPlaybackSession();

  function ensureContext() {
    if (!context && AudioContextClass) context = new AudioContextClass();
    if (context?.state === "suspended") void context.resume().catch(() => {});
    return context;
  }

  function slice(start, end) {
    const out = new Float32Array(Math.max(0, end - start));
    let at = 0;
    let offset = 0;
    for (const chunk of chunks) {
      const chunkEnd = offset + chunk.length;
      if (chunkEnd > start && offset < end) {
        const from = Math.max(start, offset) - offset;
        const to = Math.min(end, chunkEnd) - offset;
        out.set(chunk.subarray(from, to), at);
        at += to - from;
      }
      offset = chunkEnd;
      if (offset >= end) break;
    }
    return out;
  }

  function stopNodes() {
    for (const { node } of nodes) { node.onended = null; try { node.stop(); } catch { /* 已停止 */ } node.disconnect(); }
    nodes = [];
  }

  function schedule(samples, srcStart, srcEnd) {
    if (!samples.length) return;
    const buffer = context.createBuffer(1, samples.length, sampleRate);
    buffer.copyToChannel(samples, 0);
    const node = context.createBufferSource();
    node.buffer = buffer;
    node.connect(context.destination);
    const when = Math.max(nextTime, context.currentTime + 0.03);
    node.start(when);
    const entry = { node, when, duration: buffer.duration, srcStart, srcEnd };
    nodes.push(entry);
    nextTime = when + buffer.duration;
    node.onended = () => {
      nodes = nodes.filter((other) => other !== entry);
      if (playing && complete && !nodes.length && fedUpTo >= total) finish();
    };
  }

  function pump() {
    if (!playing || !context) return;
    while (nextTime - context.currentTime < AHEAD && fedUpTo < total) {
      const end = Math.min(total, fedUpTo + FEED);
      const input = slice(fedUpTo, end);
      const last = complete && end >= total;
      const out = stretcher.push(input, last);
      const srcStart = outSource;
      outSource = last ? total : Math.min(end, outSource + Math.round(out.length * rate));
      fedUpTo = end;
      schedule(out, srcStart, outSource);
    }
    if (complete && fedUpTo >= total && !nodes.length) finish();
    else if (!complete && fedUpTo >= total && nextTime < context.currentTime + 0.05) onUnderrun?.(true);
    else onUnderrun?.(false);
  }

  function finish() {
    if (ended) return;
    ended = true;
    playing = false;
    position = total / sampleRate;
    clearInterval(timer);
    output.stop();
    onEnded?.();
  }

  function restart(fromSeconds) {
    stopNodes();
    const start = Math.max(0, Math.min(total, Math.round(fromSeconds * sampleRate)));
    stretcher = new Stretcher(rate);
    fedUpTo = start;
    outSource = start;
    nextTime = context.currentTime + 0.04;
    pump();
  }

  function now() {
    if (!playing || !context) return position;
    const time = context.currentTime;
    for (const entry of nodes) {
      if (time >= entry.when && time < entry.when + entry.duration) {
        const ratio = (time - entry.when) / entry.duration;
        return (entry.srcStart + ratio * (entry.srcEnd - entry.srcStart)) / sampleRate;
      }
    }
    const lastEntry = nodes.at(-1);
    return (lastEntry && time < lastEntry.when ? lastEntry.srcStart : outSource) / sampleRate;
  }

  return {
    // 需在点按等用户手势中调用，iOS 才允许出声
    unlock() { output.start(); ensureContext(); },
    reset() {
      playing = false;
      clearInterval(timer);
      if (context) stopNodes();
      chunks = []; total = 0; complete = false; position = 0; ended = false; fedUpTo = 0; outSource = 0;
    },
    // 追加一段 16 位 PCM（base64）
    appendPcm(base64, rateHz) {
      const raw = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
      const view = new DataView(raw.buffer);
      const samples = new Float32Array(raw.length >> 1);
      for (let index = 0; index < samples.length; index++) samples[index] = view.getInt16(index * 2, true) / 32768;
      this.appendFloat(samples, rateHz);
    },
    appendFloat(samples, rateHz) {
      if (rateHz && !total) sampleRate = rateHz;
      chunks.push(samples);
      total += samples.length;
      if (playing) pump();
    },
    // 整段已归档音频（WAV/MP3）解码后放入
    async appendEncoded(arrayBuffer) {
      const decoded = await ensureContext().decodeAudioData(arrayBuffer);
      sampleRate = decoded.sampleRate;
      this.appendFloat(decoded.getChannelData(0).slice(), decoded.sampleRate);
    },
    complete() { complete = true; if (playing) pump(); },
    play() {
      output.start();
      if (!ensureContext()) return false;
      if (playing) return true;
      ended = false;
      playing = true;
      restart(position);
      clearInterval(timer);
      timer = setInterval(pump, 250);
      return context.state === "running";
    },
    pause() {
      if (!playing) return;
      position = now();
      playing = false;
      clearInterval(timer);
      stopNodes();
      output.stop();
    },
    seek(seconds) {
      position = Math.max(0, Math.min(seconds, total / sampleRate));
      if (playing) restart(position);
    },
    setRate(value) {
      if (value === rate) return;
      const at = now();
      rate = value;
      position = at;
      if (playing) restart(at);
    },
    get rate() { return rate; },
    get playing() { return playing; },
    timing() { return { currentTime: now(), duration: total / sampleRate, complete }; },
  };
}
export { Stretcher };
