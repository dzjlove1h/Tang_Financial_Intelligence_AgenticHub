// 现场 AI 摘要：每次点击即时生成，不读取、不保存中台的版本摘要。
// 同一篇文章在本次打开页面期间只生成一次（只存在内存里），摘要卡片和播放器共用同一次生成；
// 用户点「重新生成」才会再请求一次。数据入口是 POST /bridge/summary/stream（NDJSON），
// 预览服务再调用中台的 /v1/deepseek/chat/completions。
const runs = new Map();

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
  deepseek_not_configured: "AI 摘要服务未配置（中台需设置 DEEPSEEK_API_KEY）",
  platform_auth_required: "中台 DeepSeek 接口仍要求登录（API 容器重建后生效）",
  platform_unavailable: "连不上数据中台，请确认 API 已启动",
  model_timeout: "生成超时，请重试",
  rate_limited: "请求太频繁，请稍后再试",
  insufficient_balance: "AI 服务额度不足",
  content_unavailable: "这篇内容暂不可访问",
  model_failed: "模型暂时没有返回结果，请稍后重试",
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
        body: JSON.stringify({ content_id: item.id }),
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
      run.status = run.text.trim() ? "done" : "failed";
      if (!run.text.trim()) run.error = "模型没有返回内容，请重试";
    } catch (error) {
      if (controller.signal.aborted) { run.status = "stopped"; }
      else { run.status = "failed"; run.error = errorText[error.code] || "网络中断，请重试"; }
    }
    emit();
    return run;
  })();
  return run;
}

const key = (item) => `${item.id}:${item.version ?? ""}`;

export function summaryRun(item, { fresh = false } = {}) {
  const existing = runs.get(key(item));
  if (existing && !fresh && !["failed", "stopped"].includes(existing.status)) return existing;
  existing?.cancel();
  const run = createRun(item);
  runs.set(key(item), run);
  return run;
}

export function peekRun(item) {
  return runs.get(key(item)) || null;
}

// ── 解析：按「## 小节」切分（见 summary-prompt.mjs 的输出格式）─────────────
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

// 朗读稿：把小节转成适合听的句子，不读关键词和分类。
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
