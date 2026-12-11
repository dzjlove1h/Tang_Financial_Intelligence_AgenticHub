export async function* speechEvents(body) {
  const reader = body.getReader();
  const decode = new TextDecoder();
  let partial = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (partial + decode.decode(value, { stream: true })).split("\n");
      partial = lines.pop();
      if (partial.length > 8 * 1024 * 1024) throw new Error("Speech event too large");
      for (const line of lines) if (line) yield JSON.parse(line);
    }
    if (partial) throw new Error("Incomplete speech event");
  } finally {
    void reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export function createStreamAudio(context, ended) {
  const chunks = [];
  let scheduled = [];
  let duration = 0;
  let position = 0;
  let playing = false;
  let complete = false;

  function currentTime() {
    const now = context.currentTime;
    for (let index = scheduled.length - 1; index >= 0; index--) {
      const node = scheduled[index];
      if (node.when <= now) return Math.min(node.end, node.start + now - node.when);
    }
    return position;
  }

  function finish() {
    if (complete && playing && currentTime() >= duration - 0.015) {
      playing = false;
      ended();
    }
  }

  function schedule(chunk, start) {
    if (start >= chunk.end) return;
    const player = context.createBufferSource();
    player.buffer = chunk.buffer;
    player.connect(context.destination);
    const prior = scheduled.at(-1);
    const when = Math.max(context.currentTime + 0.025, prior ? prior.when + prior.end - prior.start : 0);
    const node = { player, start, end: chunk.end, when };
    scheduled.push(node);
    player.onended = () => {
      player.disconnect();
      if (node === scheduled.at(-1)) finish();
    };
    player.start(when, start - chunk.start);
  }

  function pause() {
    position = currentTime();
    playing = false;
    for (const { player } of scheduled) {
      player.onended = null;
      player.stop();
      player.disconnect();
    }
    scheduled = [];
  }

  function play() {
    if (playing) return;
    playing = true;
    for (const chunk of chunks) schedule(chunk, Math.max(position, chunk.start));
    finish();
  }

  return {
    append(event) {
      const { sample_rate: rate, channels, encoding, audio_base64: encoded, sequence } = event;
      if (channels !== 1 || encoding !== "pcm_s16le" || !Number.isInteger(rate) || rate < 8000 || rate > 48000
        || sequence !== chunks.length || typeof encoded !== "string") throw new Error("Invalid speech chunk");
      const raw = Uint8Array.from(atob(encoded), (byte) => byte.charCodeAt(0));
      if (!raw.length || raw.length % 2) throw new Error("Invalid PCM samples");
      const samples = new DataView(raw.buffer);
      const buffer = context.createBuffer(1, raw.length / 2, rate);
      const data = buffer.getChannelData(0);
      for (let index = 0; index < data.length; index++) data[index] = samples.getInt16(index * 2, true) / 32768;
      const chunk = { buffer, start: duration, end: duration + buffer.duration };
      duration = chunk.end;
      chunks.push(chunk);
      if (playing) schedule(chunk, chunk.start);
    },
    complete() {
      complete = true;
      finish();
    },
    timing() {
      return { currentTime: currentTime(), duration, complete };
    },
    pause,
    play,
    seek(value) {
      const resume = playing;
      pause();
      position = Math.max(0, Math.min(value, duration));
      if (resume) play();
    },
  };
}
