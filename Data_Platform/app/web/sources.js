"use strict";
const $ = id => document.getElementById(id);
const platforms = { xiaohongshu:"小红书", wechat:"微信公众号", x:"X", douyin:"抖音" };
const states = { active:"正常使用", paused:"暂停", archived:"归档", unverified:"身份待核实",
  identity_verified:"身份已核验", validated:"Provider 已验证", sync_ready:"可同步", restricted:"访问受限", unavailable:"不可用", failed:"同步异常" };
let token = "", sources = [], pending = null;
let memberSession = null;
for (const select of [document.querySelector("#add [name=platform]"),$("platform")]) {
  for (const [value,name] of Object.entries(platforms)) select.add(new Option(name,value));
}
function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
async function api(path, method="GET", body, base="/v1/") {
  const response = await fetch(base + path,{method,headers:{...(token ? {Authorization:"Bearer "+token} : {}),
    ...(memberSession ? {"X-CSRF-Token":memberSession.csrf_token,"X-Session-ID":memberSession.session_id,"X-Session-Required":"1"} : {}),
    "Content-Type":"application/json"},body:body === undefined ? undefined : JSON.stringify(body)});
  if (response.status===401 && memberSession) location.replace("/ui/account.html");
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "请检查输入字段");
  return result;
}
function handle(fn) {
  return async event => {
    event.preventDefault();
    try { await fn(event); } catch (error) { $("notice").textContent = error.message; }
  };
}
async function refresh() {
  sources = await api("sources?include_latest=true");
  $("summary").textContent = "共 " + sources.length + " 个来源 · 企业公共 " +
    sources.filter(s=>s.scope==="organization").length + " · 个人 " + sources.filter(s=>s.scope==="personal").length +
    " · 暂停 " + sources.filter(s=>s.business_status==="paused").length +
    " · 受限 " + sources.filter(s=>s.access_status==="restricted").length +
    " · 异常 " + sources.filter(s=>["failed","unavailable"].includes(s.access_status)).length;
  render();
}
function latestArticle(latest) {
  const line = element("p", "最新内容 · ", "meta latest");
  const title = latest.title?.trim();
  let url;
  try { url = new URL(latest.source_url); } catch { url = null; }
  if (!url || !["https:", "http:"].includes(url.protocol) || url.username || url.password) {
    line.append(title || "暂无原文链接");
    return line;
  }
  if (url.hostname === "mp.weixin.qq.com" && !url.port) url.protocol = "https:";
  const link = element("a", (title || "查看原文") + " ↗");
  link.href = url.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  line.append(link);
  return line;
}
function render() {
  const list = $("list");
  list.replaceChildren();
  const query = $("search").value.toLowerCase();
  for (const row of sources) {
    if ($("platform").value && row.platform !== $("platform").value) continue;
    if ($("state").value && ![row.business_status,row.access_status].includes($("state").value)) continue;
    if ($("category").value && !row.category.includes($("category").value)) continue;
    if (![row.display_name,row.handle,...row.tags].join(" ").toLowerCase().includes(query)) continue;
    const article = element("article"), box = element("input"), content = element("div"), actions = element("div",undefined,"actions");
    box.type = "checkbox"; box.value = row.id; box.setAttribute("aria-label","选择 "+row.display_name);
    content.append(element("h3",row.display_name),element("p",[platforms[row.platform],row.scope==="personal"?"个人":"企业公共",
      row.category,states[row.business_status],states[row.access_status] || row.access_status].join(" · "),"meta"));
    content.append(element("p","创建人 "+row.created_by+" · "+row.provider_id+" · "+(row.enabled?"调度开启":"调度关闭"),"meta"));
    content.append(element("p","内容 "+row.content_count+" 篇 · 最近成功同步 "+(row.last_success_at || "尚无记录")+" · 最近任务 "+(row.last_run_status || "尚无记录"),"meta"));
    if (row.latest_content) content.append(latestArticle(row.latest_content));
    const action = (title, fn) => {
      const b = element("button",title,"secondary");
      b.onclick = handle(async()=>{await fn(); await refresh();});
      actions.append(b);
    };
    const call = verb => api("sources/"+row.id+"/actions/"+verb,"POST");
    action("任务历史",async()=>{
      const runs = await api("sources/"+row.id+"/runs");
      const area = $("runs"); area.replaceChildren();
      for (const run of runs) {
        const group = element("details");
        group.append(element("summary",run.started_at+" · "+run.status));
        group.ontoggle = async()=>{
          if (!group.open || group.children.length>1) return;
          try {
            const report = await api("sources/"+row.id+"/runs/"+run.id);
            group.append(element("p","任务 "+run.id+" · 详情 "+report.detail_count+" · 尝试 "+report.attempt),
              element("p","错误 "+(report.error_reason || "无")+" · 请求记录 "+report.requests.length));
          } catch(error) { group.append(element("p",error.message)); }
        };
        area.append(group);
      }
      if (!runs.length) area.append(element("p","尚无同步任务"));
      $("history").showModal();
    });
    action(row.subscribed?"取消关注":"关注",()=>call(row.subscribed?"unsubscribe":"subscribe"));
    if (row.business_status === "active") action("本地同步",async()=>{
      const run = await api("sources/"+row.id+"/sync","POST",{operation_id:crypto.randomUUID()});
      $("notice").textContent="本地任务 "+run.id+" · 入库详情 "+run.detail_count;
    });
    if (row.business_status !== "archived") {
      action(row.business_status==="paused"?"恢复":"暂停",()=>call(row.business_status==="paused"?"resume":"pause"));
      action("归档",()=>call("archive"));
    }
    action("编辑",async()=>{
      const display_name = prompt("显示名称", row.display_name);
      if (!display_name) return;
      const tags = prompt("标签（用竖线分隔）",row.tags.join("|"));
      if (tags!==null) await api("sources/"+row.id,"PATCH",{display_name,tags:tags.split("|").filter(Boolean)});
    });
    if (row.scope==="personal") action("申请转公共",async()=>{
      const r = await api("sources/"+row.id+"/promotions","POST");
      $("notice").textContent = "已登记申请 "+r.id;
    });
    article.append(box,content,actions); list.append(article);
  }
  if (!list.children.length) list.append(element("p","没有符合条件的来源。可以更改筛选条件、添加来源或导入清单。"));
}
$("login").onsubmit = handle(async()=>{
  token=$("key").value.trim(); await refresh(); $("workspace").hidden=false; $("login").hidden=true; $("key").value="";
  $("notice").textContent="";
});
$("logout").onclick = handle(async()=>{
  if (!memberSession) return location.reload();
  await api("auth/logout","POST");
  if (typeof BroadcastChannel==="function") new BroadcastChannel("tang-auth").postMessage("changed");
  location.replace("/ui/account.html");
});
if (typeof BroadcastChannel==="function") {
  const authChannel = new BroadcastChannel("tang-auth");
  authChannel.onmessage=()=>location.replace("/ui/account.html");
}
window.addEventListener("pageshow",event=>{ if (event.persisted) location.reload(); });
$("monitor").ontoggle = async()=>{
  if (!$("monitor").open) return;
  const area = $("metrics");
  try {
    const data = await api("monitoring");
    area.replaceChildren(element("p","已存内容 "+data.quality.content_count+" · 待取详情 "+data.quality.pending));
    const percent = x=>x===null?"暂无样本":Math.round(Number(x)*100)+"%";
    area.append(element("p","详情成功率 "+percent(data.quality.detail_success_ratio)+" · 正文完整率 "+percent(data.quality.full_text_ratio)));
    area.append(element("p","重复无变化详情占比 "+percent(data.quality.unchanged_detail_ratio)+" · 最近入库 "+(data.quality.freshest_collected_at || "暂无记录")));
    area.append(element("p","AI 加工成功率 "+percent(data.quality.ai_success_ratio)));
    for (const row of data.runs) area.append(element("p",row.status+" · "+row.runs+" 个任务 · 发现 "+row.discovered+" 条"));
    for (const row of data.costs) area.append(element("p",row.platform+" / "+row.provider_id+" / "+row.endpoint+" · "+row.calls+" 次 · 确认 "+row.confirmed_cost+" "+row.currency+" · 待确认预留 "+row.reserved_cost+" "+row.currency));
    for (const row of data.recent_errors) area.append(element("p","运行 "+row.id+" · "+row.status+" · "+row.error_reason));
  } catch (error) { area.textContent=error.message; }
};
$("add").onsubmit = handle(async event=>{
  const data = Object.fromEntries(new FormData(event.target));
  for (const k of ["handle","home_url"]) if (!data[k]) delete data[k];
  await api("sources","POST",data); event.target.reset(); await refresh(); $("notice").textContent="已保存来源";
});
function previewRows(result) {
  const labels = {new:"待导入",imported:"已导入",existing:"已有来源",duplicate:"重复标识",invalid:"字段需核对"};
  const box = $("preview"); box.replaceChildren();
  for (const r of result.rows) box.append(element("div",r.row+" · "+(r.name || "空名称")+" · "+labels[r.action]+(r.reason?" · "+r.reason:""),"preview-row"));
}
$("batch").onchange = ()=>{pending=null; $("confirm").hidden=true; $("preview").replaceChildren();};
$("batch").onsubmit = handle(async event=>{
  const data = new FormData(event.target), file = data.get("file");
  if (file.size>2200000) throw new Error("请选择小于 2.2 MB 的文件");
  const bytes = new Uint8Array(await file.arrayBuffer());
  const base64_data = btoa(Array.from(bytes, b=>String.fromCharCode(b)).join(""));
  const payload = {filename:file.name,scope:data.get("scope"),base64_data};
  const result = await api("source-imports/preview","POST",payload);
  previewRows(result); pending=payload; $("confirm").hidden=false;
});
$("confirm").onclick = handle(async()=>{
  if (!pending) return;
  previewRows(await api("source-imports/confirm","POST",pending));
  pending=null; $("confirm").hidden=true; await refresh(); $("notice").textContent="已处理导入文件";
});
$("categorize").onclick = handle(async()=>{
  const ids = Array.from(document.querySelectorAll("#list input:checked"),b=>b.value);
  if (!ids.length) throw new Error("请先选择要修改的来源");
  const category = prompt("新分类"); if (!category) return;
  await api("source-categories/batch","POST",{ids,category}); await refresh();
});
for (const id of ["platform","search","category","state"]) $(id).oninput=render;
async function initialSession() {
  const result=await fetch("/v1/auth/session",{cache:"no-store"});
  if (result.ok) memberSession=await result.json();
  else if (result.headers.get("X-Reader-Gateway")==="1") return location.replace("/ui/account.html");
  if (token) return;
  await refresh();
  if (token) return;
  $("login").hidden=true;
  $("workspace").hidden=false;
  $("logout").hidden=!memberSession;
  $("account").textContent=memberSession ? "成员中心" : "成员登录";
  $("notice").textContent=memberSession ? memberSession.nickname : "本机开发模式";
}
initialSession().catch(()=>{ /* The standard server also accepts legacy member keys. */ });
