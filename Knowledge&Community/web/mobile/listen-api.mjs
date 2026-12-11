import { ApiError } from "./contents-api.mjs";

const uuid = /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i;
const validVoice = /^[a-z][a-z_]{0,31}$/i;

function versionPath(item) {
  if (!uuid.test(item?.id ?? "") || !Number.isSafeInteger(item?.version) || item.version < 1) {
    throw new ApiError(404, { kind: "content_version_missing" });
  }
  return `/v1/contents/${item.id}/versions/${item.version}`;
}

export function createListenApi(client) {
  const agent = globalThis.navigator?.userAgent || "";
  const directMedia = /AppleWebKit\//.test(agent) && !/(?:Chrome|Chromium|Edg)\//.test(agent);
  return {
    directMedia,
    list: (options) => client.list({ ...options, listen: true }),
    catalog(signal) {
      return client.request("/v1/speech/models/qwen3-tts", { signal });
    },
    version(item, signal) {
      return client.request(versionPath(item), { signal, endpoint: "listen-version" });
    },
    prepare(item, signal) {
      return client.request(`${versionPath(item)}/listen/prepare`, {
        method: "POST", body: {}, signal, endpoint: "listen-prepare",
      });
    },
    summary(item, signal) {
      return client.request(`${versionPath(item)}/processing`, { signal, endpoint: "listen-summary" });
    },
    submit(item, { source, format, voice, interruptJobId }, signal) {
      return client.request(`${versionPath(item)}/speech`, {
        method: "POST", signal, endpoint: "speech-submit",
        body: { text_source: source, format, voice, language: "zh-CN",
          ...(interruptJobId && { interrupt_job_id: interruptJobId }) },
      });
    },
    job(item, id, signal) {
      if (!uuid.test(id ?? "")) throw new ApiError(400, { kind: "invalid_voice_job" });
      return client.request(`${versionPath(item)}/speech/jobs/${id}`, { signal, endpoint: "speech-job" });
    },
    stream(item, id, signal, fromChunk = 0) {
      if (!uuid.test(id ?? "")) throw new ApiError(400, { kind: "invalid_voice_job" });
      const offset = fromChunk ? `?from_chunk=${fromChunk}` : "";
      return client.request(`${versionPath(item)}/speech/jobs/${id}/stream${offset}`, {
        signal, stream: true, retry: false, endpoint: "speech-stream",
      });
    },
    asset(item, url, signal) {
      const prefix = `${versionPath(item)}/speech/`;
      if (typeof url !== "string" || !url.startsWith(prefix) || !uuid.test(url.slice(prefix.length))) {
        throw new ApiError(400, { kind: "invalid_voice_asset" });
      }
      return directMedia ? `${url}?encoding=wav`
        : client.request(url, { audio: true, signal, endpoint: "speech-asset" });
    },
    prompt(voice, signal) {
      if (!validVoice.test(voice)) throw new ApiError(400, { kind: "invalid_voice" });
      const url = `/v1/speech/prompts/media-summary/${voice}`;
      return directMedia ? `${url}?encoding=wav` : client.request(url, {
        audio: true, signal, endpoint: "speech-prompt",
      });
    },
  };
}
