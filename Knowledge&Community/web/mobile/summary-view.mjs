// 摘要视图（摘要卡片与播放器共用）：边收边渲染，数字高亮，生成中末尾显示光标。
import { parseSummary } from "./summary-live.mjs";
import { el, icon } from "./ui.mjs";

function numbers(textIn) {
  const parts = [];
  let last = 0;
  for (const match of textIn.matchAll(/(?<![+\d])-?\d[\d,.]*(?:\^\d+)?\s*(?:%|倍|亿|万|千|个季度|季度|年|个月|次|bp)?/g)) {
    if (match.index > last) parts.push(textIn.slice(last, match.index));
    parts.push(el("b", "num", match[0]));
    last = match.index + match[0].length;
  }
  if (last < textIn.length) parts.push(textIn.slice(last));
  return parts;
}

// 模型偶尔会自带序号（1. / 1、/ (1)），统一去掉，序号由样式给出。
const bullet = (line) => line.replace(/^\s*(?:[-*•·]\s*)?(?:[(（]?\d{1,2}[)）.、．](?!\d)\s*)?/, "");

export function renderSections(textIn, streaming) {
  const sections = parseSummary(textIn);
  const nodes = [];
  const caret = () => el("span", "caret");
  sections.forEach((section, index) => {
    const last = streaming && index === sections.length - 1;
    const { name, lines } = section;
    if (name === "一句话") {
      const lead = el("p", "sum-lead", ...numbers(lines.join("")));
      if (last) lead.append(caret());
      nodes.push(lead);
    } else if (name === "关键信息" || name === "观点") {
      const ordered = name === "观点";
      const list = el(ordered ? "ol" : "ul", ordered ? "points" : "facts");
      lines.forEach((line, at) => {
        const textLine = bullet(line);
        const match = ordered ? /^(.{1,12}?)[：:](.*)$/.exec(textLine) : null;
        const entry = el("li", null, el("span", null, ...(match ? [el("b", null, `${match[1]}：`), ...numbers(match[2])] : numbers(textLine))));
        if (last && at === lines.length - 1) entry.firstChild.append(caret());
        list.append(entry);
      });
      nodes.push(el("section", "sum-sec", el("h3", null, ordered ? "核心观点" : name), list));
    } else if (name === "关键词") {
      const words = lines.join("").split(/[、,，\s]+/).filter(Boolean);
      nodes.push(el("section", "sum-sec", el("h3", null, "关键词"), el("div", "chips", ...words.map((word) => el("span", "tag", word)), last ? caret() : null)));
    } else if (name === "分类") {
      nodes.push(el("div", "sum-meta", el("span", "tag cat", lines.join("")), last ? caret() : null));
    } else if (name === "说明") {
      nodes.push(el("p", "sum-note", icon("alert"), el("span", null, lines.join(""))));
    } else {
      nodes.push(el("section", "sum-sec", el("h3", null, name), el("p", null, lines.join(""))));
    }
  });
  if (streaming && !sections.length) nodes.push(el("p", "sum-lead", caret()));
  return nodes;
}

const stageText = {
  reading: ["正在读取已发布摘要", "核对文章版本和访问权限"],
  collecting: ["正在核对原文与材料", "只处理当前文章版本"],
  visual: ["正在分析完整视频", "GLM 正在提取关键画面、字幕和可用语音，长视频可能需要几分钟"],
  transcribing: ["正在把视频转成文字", "视频内容会稍久一些"],
  waiting_media: ["正在等待视频素材", "视频归档后自动继续"],
  writing: ["正在提炼要点", ""],
};

export function waitingView(stage) {
  const [title, sub] = stageText[stage] || stageText.reading;
  return el("div", "gen", el("div", "orb", icon("spark")), el("strong", null, title), sub ? el("p", null, sub) : null);
}

export function failedView(message, onRetry, run) {
  const state = { summary_missing: "本版尚未发布摘要", summary_pending: "摘要正在处理", summary_blocked: "摘要未获授权" }[run?.errorCode];
  const header = state || (run?.live ? "实时摘要未完成" : "暂无可读摘要");
  const box = el("div", "gen", el("div", state ? "fail-icon neutral" : "fail-icon", icon(state ? "spark" : "alert")),
    el("strong", null, header), el("p", null, message));
  box.setAttribute("role", "status");
  if (onRetry) {
    const retry = el("button", "btn primary small", icon("refresh"), run?.live ? "重新生成" : state ? "刷新状态" : "重新读取");
    retry.type = "button";
    retry.addEventListener("click", onRetry);
    box.append(retry);
  }
  return box;
}

// 材料覆盖提示：让用户知道这次摘要基于哪些内容。
export function materialLine(material) {
  if (!material) return null;
  if (material.realtime) {
    const facts = ["第 " + material.version + " 版"];
    if (material.paragraphs) facts.push("正文 " + material.paragraphs + " 段");
    if (material.image_total) facts.push("图 " + material.images + "/" + material.image_total);
    if (material.reused_videos) facts.push("复用 " + material.reused_videos + " 段视频记录");
    if (material.video_total) facts.push("视频 " + material.videos + "/" + material.video_total);
    if (material.video_input?.mode === "original_mp4") {
      const v = material.video_input;
      const parts = [v.visual && "画面", v.captions && "字幕", v.speech && "语音"].filter(Boolean);
      facts.push(parts.length ? "GLM 原片分析 · " + parts.join("、") : "GLM 未提取到可用信息");
    } else if (material.visual_model) facts.push("GLM 视频分析");
    const line = el("p", "sum-material", facts.join(" · "));
    if (material.coverage !== "完整") line.append(el("span", null, " · " + material.coverage));
    return line;
  }
  if (material.legacy) {
    const state = { complete: "旧版标记完整", partial: "部分覆盖", body_only: "仅正文" }[material.coverage] || "覆盖范围未知";
    const hint = material.generation_status === "failed" ? " · 更新失败，保留上次结果" : "";
    return el("p", "sum-material", `版本 ${material.version} · ${state} · 暂无逐条出处，图片和画面覆盖未经复核${hint}`);
  }
  const parts = [];
  if (material.paragraphs) parts.push("正文");
  if (material.images) parts.push(`${material.images} 张图片`);
  if (material.videos) parts.push(`${material.videos} 段视频`);
  const line = el("p", "sum-material", `本次材料：${parts.join(" · ") || "仅标题"}`);
  if (material.coverage && material.coverage !== "完整") line.append(el("span", null, ` · ${material.coverage}`));
  return line;
}
