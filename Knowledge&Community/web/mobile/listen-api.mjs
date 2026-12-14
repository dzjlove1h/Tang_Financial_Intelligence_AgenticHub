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
    submit(item, { source, format, voice, interruptJobId, summaryHash }, signal) {
      return client.request(`${versionPath(item)}/speech`, {
        method: "POST", signal, endpoint: "speech-submit",
        body: { text_source: source, format, voice, language: "zh-CN",
          ...(summaryHash && { expected_summary_sha256: summaryHash }),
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

// A preview is intentionally isolated from official speech assets and the shared player queue.
export async function previewAudio(item,revision,voice,signal) {
  if(!uuid.test(revision.revision_id)||!["Vivian","Dylan","Uncle_Fu","Serena"].includes(voice)||
      !["simulation","manual"].includes(revision.origin))throw new Error("invalid_revision");
  const base=versionPath(item).replace("/v1/","/v2/")+"/analysis/"+(revision.origin==="manual"?"manual/":"")+"revisions/"+revision.revision_id+"/speech";
  const sha=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(revision.summary));
  const digest=Array.from(new Uint8Array(sha),n=>n.toString(16).padStart(2,"0")).join("");
  async function request(path,options){
    const reply=await fetch(path,{cache:"no-store",redirect:"error",signal,...options});
    if(!reply.ok)throw Object.assign(new Error("speech_unavailable"),{status:reply.status});
    return reply;
  }
  const result=await (await request(base,{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({voice,expected_revision_id:revision.revision_id,expected_summary_sha256:digest})})).json();
  if(!uuid.test(result.job_id)||result.origin!==revision.origin||result.revision_id!==revision.revision_id)throw Error("stale");
  for(;;){
    const res=await request(base+"/"+result.job_id);
    if(res.status===202){
      await res.body?.cancel();
      await new Promise(resolve=>setTimeout(resolve,2000));signal.throwIfAborted();continue;
    }
    if(res.status!==200||!/^audio\/wav\b/i.test(res.headers.get("content-type")||""))throw Error("invalid_audio");
    return {blob:await res.blob(),cached:result.cached===true};
  }
}
