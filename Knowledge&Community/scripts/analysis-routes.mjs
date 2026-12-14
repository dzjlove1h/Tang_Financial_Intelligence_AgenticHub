// 仅接收版本化的摘要请求。代理不提供通用 AI、媒体加工或任意外链入口。
const uuid = "[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}";
const root = new RegExp("^/v2/contents/" + uuid + "/versions/([1-9]\\d{0,9})/analysis(.*)$", "i");
const jobs = new RegExp("^/jobs/" + uuid + "$", "i");
const cancel = new RegExp("^/jobs/" + uuid + "/cancel$", "i");
const speech=new RegExp("^/revisions/"+uuid+"/speech$","i");
const clip=new RegExp("^/revisions/"+uuid+"/speech/"+uuid+"$","i");
const citation = new RegExp("^/revisions/" + uuid + "/evidence$", "i");

export function fusionAllowed(enabled, upstream) {
  return enabled && new URL(upstream).hostname === "127.0.0.1";
}

export function analysisRoute(url, method, manual=false) {
  const match = root.exec(url.pathname);
  if (!match || Number(match[1]) > 2147483647) return 404;
  const suffix = match[2], q = url.searchParams;
  if (q.size !== new Set(q.keys()).size) return 400;
  const only = (...allowed) => [...q.keys()].every(key => allowed.includes(key));
  const valid = (key, pattern) => !q.has(key) || pattern.test(q.get(key));
  if (manual) {
    if (!/^\/manual(?:\/|$)/.test(suffix)) return 404;
    const part=suffix.slice(7);
    if (["/estimate","/jobs"].includes(part)||cancel.test(part)||speech.test(part)) return method!=="POST"?405:q.size?400:200;
    if (method!=="GET") return 405;
    if (!part||jobs.test(part)||clip.test(part)) return q.size?400:200;
    if (citation.test(part)) return only("number") && /^(?:[1-9]|10)$/.test(q.get("number"))?200:400;
    return 404;
  }
  if (suffix === "/jobs" || cancel.test(suffix) || speech.test(suffix)) return method !== "POST" ? 405 : q.size ? 400 : 200;
  if (method !== "GET") return 405;
  if (jobs.test(suffix)||clip.test(suffix)) return q.size ? 400 : 200;
  if (citation.test(suffix)) return only("claim_id", "after", "limit") && /^[a-f0-9]{64}$/.test(q.get("claim_id"))
    && valid("after", /^(0|[1-9]\d{0,7})$/) && valid("limit", /^([1-9]\d?|100)$/) ? 200 : 400;
  if (suffix === "") return only("target") && q.get("target") === "summary" ? 200 : 400;
  if (suffix === "/estimate") return only("target","action","allow_partial","profile") &&
    q.get("target") === "summary" && valid("profile", /^balanced$/) &&
    valid("action", /^(generate|refresh_summary|retry_failed)$/) && valid("allow_partial", /^(true|false)$/) ? 200 : 400;
  return 404;
}

export function analysisBody(path, body) {
  if (body.length > 4096) return false;
  try {
    const data = JSON.parse(body.toString("utf8"));
    let suffix=root.exec(path)?.[2];
    if (!data || typeof data!=="object" || Array.isArray(data)) return false;
    if (suffix?.startsWith("/manual/")) {
      suffix=suffix.slice(7);
      if (suffix==="/estimate") return validOptions(data);
      if (suffix==="/jobs") return Object.keys(data).length===5 && data.confirm_paid===true &&
        new RegExp("^"+uuid+"$","i").test(data.operation_id) && /^[a-f0-9]{64}$/.test(data.expected_plan_hash) &&
        typeof data.max_cost_cny==="string" && /^(?:0|[1-9]\d{0,4})(?:\.\d{1,6})?$/.test(data.max_cost_cny) && validOptions(data.options);
      if (cancel.test(suffix)) return Object.keys(data).length===0;
      if (!speech.test(suffix)) return false;
    }
    if(speech.test(suffix)) return Object.keys(data).length===3 && data.expected_revision_id===suffix.split("/")[2]
      && ["Vivian","Dylan","Serena","Uncle_Fu"].includes(data.voice) && /^[a-f0-9]{64}$/.test(data.expected_summary_sha256);
    if (!new RegExp("^" + uuid + "$", "i").test(data.operation_id)) return false;
    if (cancel.test(root.exec(path)?.[2])) return Object.keys(data).length === 1;
    return data.target === "summary" && data.execution === "local_only" && data.max_cost_cny === "0.00"
      && ["generate","refresh_summary","retry_failed"].includes(data.action)
      && typeof data.allow_partial === "boolean" && /^[a-f0-9]{64}$/.test(data.expected_plan_hash)
      && Object.keys(data).every(key => ["target","action","operation_id","allow_partial","execution","expected_plan_hash","max_cost_cny"].includes(key));
  } catch { return false; }
}

function validOptions(o) {
  const object=v=>v && typeof v==="object" && !Array.isArray(v);
  const only=(v,keys)=>object(v) && Object.keys(v).every(k=>keys.includes(k));
  return only(o,["action","pages","clips","allow_partial"]) &&
    (o.action===undefined || ["generate","refresh_summary","retry_failed"].includes(o.action)) &&
    (o.allow_partial===undefined || typeof o.allow_partial==="boolean") &&
    (o.pages==null || (Array.isArray(o.pages) && o.pages.length<=40 && o.pages.every(n=>Number.isSafeInteger(n)&&n>0&&n<=10000))) &&
    (o.clips===undefined || (Array.isArray(o.clips) && o.clips.length<=2 && o.clips.every(c=>
      only(c,["type","sha256","object_id","start_ms","end_ms"]) && c.type==="video" &&
      /^[a-f0-9]{64}$/.test(c.sha256) && new RegExp("^"+uuid+"$","i").test(c.object_id) &&
      Number.isSafeInteger(c.start_ms) && Number.isSafeInteger(c.end_ms) && c.start_ms>=0 &&
      c.end_ms>c.start_ms && c.end_ms-c.start_ms<=18000)));
}

export function markAnalysis(html, manual=false) {
  return html.replace("<head>", '<head><meta name="reader-fusion" content="'+(manual?"manual":"simulation")+'">');
}
