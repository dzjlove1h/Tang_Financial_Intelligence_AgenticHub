// 实时结果只保留在当前标签页的内存中。每次复用、朗读均由中台重新核权。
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
    if (partial.trim()) yield JSON.parse(partial);
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

const errorText = {
  platform_auth_required: "请登录后查看摘要",
  platform_unavailable: "暂时无法连接数据中台",
  rate_limited: "请求太频繁，请稍后再试",
  content_unavailable: "这篇内容暂不可访问",
  version_mismatch: "文章版本不一致，请重新打开原文",
  summary_missing: "当前入口只显示已发布的摘要，刷新不会发起生成。",
  summary_pending: "摘要仍在处理中，请稍后刷新",
  live_disabled: "此入口暂未开启实时摘要",
  model_unavailable: "当前模型暂不可用",
  insufficient_balance: "模型账户余额不足，请联系管理员",
  insufficient_material: "暂时没有可供摘要的正文、图片或视频证据",
  retention_not_allowed: "该来源未授权摘要用途",
  summary_export_denied: "该来源未授权云端摘要",
  material_changed: "本次摘要已过期，或材料与权限已变化",
  live_busy: "已有摘要正在生成，请稍后再试",
  request_replayed: "本次请求已受理，请勿重复提交",
  incomplete_summary: "生成中断，未收到完整摘要",
  summary_timeout: "模型响应超时，请稍后重试",
  summary_failed: "暂时无法完成摘要",
  model_failed: "模型暂时无法完成摘要",
  summary_blocked: "此版本暂无可用摘要，未获准生成",
};

export function liveEnabled() {
  return globalThis.document?.querySelector('meta[name="reader-summary"]')?.content === "live";
}

let memory = null;
function owner(item) {
  const member = globalThis.tangMember;
  return [member?.org_id, member?.user_id, item.id, item.version].join("/");
}
globalThis.window?.addEventListener("pagehide", () => {
  memory?.cancel();
  memory = null;
});

async function liveRequest(item, payload, signal) {
  const response = await fetch("/bridge/summary/live", {
    method: "POST", cache: "no-store", redirect: "error", signal,
    headers: { "Content-Type": "application/json", "X-Summary-Intent": "reader" },
    body: JSON.stringify({ content_id: item.id, version: item.version, ...payload }),
  });
  if (!response.ok || !response.body) {
    const code = await response.json().then(body => body.code, () => "");
    throw Object.assign(new Error(code), { code, status: response.status });
  }
  return response;
}

export function speakLive(run, voice, signal) {
  if (!run.live || run.status !== "done" || !run.meta?.speech || run.owner !== owner(run.item)) {
    throw Object.assign(new Error("no live speech"), { status: 403 });
  }
  return liveRequest(run.item, { action: "speak", receipt: run.meta.receipt, summary: run.text, voice }, signal);
}

async function sha256(text) {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2, "0")).join("");
}

function createRun(item, live, previous, explicit, approval) {
  const listeners = new Set();
  const controller = new AbortController();
  const run = {
    item, live, owner: owner(item), text: "", stage: live ? "collecting" : "reading", status: "running", error: null, errorCode: null, material: null, meta: null,
    subscribe(listener) { listeners.add(listener); listener(run); return () => listeners.delete(listener); },
    cancel() { controller.abort(); },
  };
  const emit = () => { for (const listener of listeners) listener(run); };

  run.done = (async () => {
    try {
      if (previous) {
        const check = await liveRequest(item, { action: "verify", receipt: previous.meta.receipt }, controller.signal);
        const { version, summary_sha256, speech } = await check.json();
        if (version !== item.version || summary_sha256 !== previous.meta.summary_sha256 || owner(item) !== previous.owner) {
          throw Object.assign(new Error(), { code: "material_changed" });
        }
        Object.assign(run, { status: "done", text: previous.text, meta: { ...previous.meta, speech }, material: previous.material });
        emit();
        return run;
      }
      if (live && !explicit) throw Object.assign(new Error(), { code: "material_changed" });
      const intent = live && (approval || { action: "generate", request_id: crypto.randomUUID() });
      const response = live ? await liveRequest(item, intent, controller.signal)
        : await fetch("/bridge/summary/stream", {
        method: "POST", signal: controller.signal,
        headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" },
        body: JSON.stringify({ content_id: item.id, version: item.version }),
      });
      if (!response.ok || !response.body) {
        const code = await response.json().then((body) => body.code, () => "");
        throw Object.assign(new Error(code), { code });
      }
      let consent;
      for await (const event of ndjson(response.body)) {
        if (live && (run.meta || consent)) throw Object.assign(new Error(), { code: "incomplete_summary" });
        if (live && event.type === "consent") {
          // A whole original includes audio and metadata. Never upgrade an old clip approval.
          const original = event.video_mode === "original_mp4" && event.visual_ms === null;
          const withoutVideo = item.platform === "x" && event.video_mode == null && event.visual_ms === 0;
          if (approval || !(original || withoutVideo) || run.material || run.text || event.version !== item.version ||
              !Number.isSafeInteger(event.images) || event.images < 0 || event.images > 20 ||
              !Number.isSafeInteger(event.reused_videos) || event.reused_videos < 0 ||
              !/^[a-f0-9]{8}-[a-f0-9]{4}-8[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(event.confirm_id || "")) {
            throw Object.assign(new Error(), { code: "material_changed" });
          }
          consent = { request_id: event.confirm_id, images: event.images,
            reuse: event.reused_videos > 0, original };
          continue;
        }
        if (event.type === "stage") run.stage = event.stage;
        else if (event.type === "material") run.material = event;
        else if (event.type === "delta" && typeof event.text === "string") { run.stage = "writing"; run.text += event.text; }
        else if (event.type === "done") run.meta = event;
        else if (event.type === "error") throw Object.assign(new Error(event.code), { code: event.code });
        emit();
      }
      if (consent) {
        controller.signal.throwIfAborted();
        if (owner(item) !== run.owner) throw Object.assign(new Error(), { code: "material_changed" });
        Object.assign(run, { status: "consent", consent, error: "请在原文的 AI 摘要中确认本次使用范围" });
        emit();
        return run;
      }
      if (!run.text.trim() || run.meta?.version !== item.version || !/^[a-f0-9]{64}$/.test(run.meta?.summary_sha256 ?? "")) {
        throw Object.assign(new Error("incomplete"), { code: "version_mismatch" });
      }
      if (live && (run.meta.origin !== "realtime" || !run.material?.realtime || run.material.version !== item.version ||
          !/^\d{10}\.[0-9a-f]{64}\.[0-9a-f]{64}$/.test(run.meta.receipt || "") || run.meta.receipt.split(".")[1] !== run.meta.summary_sha256 ||
          run.meta.summary_sha256 !== await sha256(run.text) || owner(item) !== run.owner)) {
        throw Object.assign(new Error(), { code: "incomplete_summary" });
      }
      controller.signal.throwIfAborted();
      run.status = "done";
    } catch (error) {
      run.errorCode = error.code;
      if (!live || !controller.signal.aborted) run.text = "";
      run.meta = null;
      if (controller.signal.aborted) { run.status = "stopped"; }
      else { run.status = "failed"; run.error = errorText[error.code] || "网络中断，请重试"; }
    }
    emit();
    return run;
  })();
  return run;
}

export function summaryRun(item, { live = liveEnabled(), explicit = false, renew = false, previous, confirm } = {}) {
  if (!live) return createRun(item, false);
  const existing = previous?.live && previous.owner === owner(item) ? previous : memory;
  const same = !renew && existing?.owner === owner(item);
  if (same && existing.status === "running") return existing;
  if (confirm) {
    if (!same || !explicit || existing !== confirm || confirm.status !== "consent" || !confirm.consent) {
      return createRun(item, true, null, false);
    }
    const { request_id } = confirm.consent;
    confirm.consent = null;
    memory = createRun(item, true, null, true, { action: "generate", request_id });
    return memory;
  }
  const cached = same && existing.status === "done" ? existing : null;
  memory = createRun(item, true, cached, explicit);
  return memory;
}

export function parseSummary(textIn) {
  const sections = [];
  let current = null;
  for (const raw of textIn.split("\n")) {
    const line = raw.trimEnd();
    const head = /^##\s*(.+)$/.exec(line);
    if (head) { current = { name: head[1].trim(), lines: [] }; sections.push(current); continue; }
    if (!line.trim() || /^#+\s*$/.test(line)) continue;
    if (!current) { current = { name: "一句话", lines: [] }; sections.push(current); }
    current.lines.push(line.replace(/\*\*/g, ""));
  }
  return sections;
}

// 实时朗读仅在网关核验摘要签名和朗读权限后使用。
export function spokenSummary(item, textIn) {
  const sections = parseSummary(textIn);
  const get = (name) => sections.find((section) => section.name === name)?.lines.map((line) => line.replace(/^\s*(?:[-*•·]\s*)?(?:[(（]?\d{1,2}[)）.、．](?!\d)\s*)?/, "")) || [];
  // 每条以句号收尾，朗读时条与条之间有停顿。
  const sentence = (line) => (/[。！？；…]$/.test(line) ? line : `${line.replace(/[，,、；;：:\s]+$/, "")}。`);
  const parts = [];
  const who = item.author ? `${item.author}的` : "";
  parts.push(`以下是${who}《${(item.title || "这篇内容").slice(0, 60)}》的 AI 摘要。`);
  const lead = get("一句话").join("");
  if (lead) parts.push(lead);
  const facts = get("关键信息");
  if (facts.length) parts.push(`关键信息。${facts.map((fact, index) => `第${"一二三四五六"[index] || index + 1}，${sentence(fact)}`).join("")}`);
  const views = get("观点");
  if (views.length) parts.push(`主要观点。${views.map(sentence).join("")}`);
  const note = get("说明").join("");
  if (note) parts.push(`说明：${note}`);
  return parts.join("\n").replace(/([^。！？\n])\n/g, "$1。\n");
}
