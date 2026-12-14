// 每次打开都向中台复核版本与可见性，不跨成员或阅读会话复用页面缓存。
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
    reader.releaseLock();
  }
}

const errorText = {
  platform_auth_required: "请登录后查看摘要",
  platform_unavailable: "暂时无法连接数据中台",
  rate_limited: "请求太频繁，请稍后再试",
  content_unavailable: "这篇内容暂不可访问",
  version_mismatch: "文章版本不一致，请重新打开原文",
  summary_missing: "此版本暂无已发布摘要",
  summary_pending: "摘要仍在处理中，请稍后刷新",
  summary_blocked: "此版本暂无可用摘要，未获准生成",
};

function createRun(item) {
  const listeners = new Set();
  const controller = new AbortController();
  const run = {
    item, text: "", stage: "reading", status: "running", error: null, material: null, meta: null,
    subscribe(listener) { listeners.add(listener); listener(run); return () => listeners.delete(listener); },
    cancel() { controller.abort(); },
  };
  const emit = () => { for (const listener of listeners) listener(run); };

  run.done = (async () => {
    try {
      const response = await fetch("/bridge/summary/stream", {
        method: "POST", signal: controller.signal,
        headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" },
        body: JSON.stringify({ content_id: item.id, version: item.version }),
      });
      if (!response.ok || !response.body) {
        const code = await response.json().then((body) => body.code, () => "");
        throw Object.assign(new Error(code), { code });
      }
      for await (const event of ndjson(response.body)) {
        if (event.type === "stage") run.stage = event.stage;
        else if (event.type === "material") run.material = event;
        else if (event.type === "delta") { run.stage = "writing"; run.text += event.text; }
        else if (event.type === "done") run.meta = event;
        else if (event.type === "error") throw Object.assign(new Error(event.code), { code: event.code });
        emit();
      }
      if (!run.text.trim() || run.meta?.version !== item.version || !/^[a-f0-9]{64}$/.test(run.meta?.summary_sha256 ?? "")) {
        throw Object.assign(new Error("incomplete"), { code: "version_mismatch" });
      }
      run.status = "done";
    } catch (error) {
      run.text = "";
      if (controller.signal.aborted) { run.status = "stopped"; }
      else { run.status = "failed"; run.error = errorText[error.code] || "网络中断，请重试"; }
    }
    emit();
    return run;
  })();
  return run;
}

export function summaryRun(item) {
  return createRun(item);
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
