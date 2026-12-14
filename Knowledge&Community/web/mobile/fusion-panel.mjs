// Shared mobile drawer and desktop margin. No model transport, markdown or persistent article cache.
const id = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const sections = {reported_fact:"原文陈述",author_view:"作者观点",key_metric:"核心数据",
  investment_logic:"投资逻辑",risk:"风险",uncertainty:"待核实"};
const reasons={not_prepared:"证据未准备",missing:"缺失",video_partial:"视频仅部分解析",invalid_time:"时间超出范围",
  no_text_evidence:"未提取到文字",unverified_values:"数字待核",reference_only:"仅有外链",deferred:"尚未解析",
  unavailable:"不可用",pending:"归档中",restricted:"未获授权",denied:"未获授权"};
const phases={queued:"等待处理",running:"正在综合",retry_wait:"等待重试",failed:"更新失败",cancelled:"已取消",succeeded:"处理完成"};
export function enabled() {
  return !!document.querySelector('meta[name="reader-fusion"][content="simulation"]');
}
function node(tag,text="",cls="") {
  const n=document.createElement(tag);
  n.className=cls;
  n.textContent=text;
  return n;
}
function btn(text,fn) {
  const b=node("button",text);
  b.type="button";
  b.addEventListener("click",fn);
  return b;
}
function clock(ms) {
  if (!Number.isFinite(ms)||ms<0) return "未知";
  const whole=Math.floor(ms/1000);
  return [Math.floor(whole/60),whole%60].map(v=>String(v).padStart(2,"0")).join(":");
}
function format(time) {
  const date=new Date(time);
  return Number.isFinite(date.getTime())?date.toLocaleString("zh-CN",{hour12:false,timeZone:"Asia/Shanghai"}):"未知";
}
function stats(c) {
  const images=c.images||[], videos=c.videos||[], missing=c.gaps||[];
  const useful=rows=>rows.filter(r=>r.availability!=="excluded");
  const line=node("div","","fx-stats");
  const count=(label,n,d)=>line.append(node("span",label+" "+n+"/"+d));
  if(c.text?.declared) count("段落",c.text.included,c.text.declared);
  for(const [label,rows] of [["图片",useful(images)],["视频",useful(videos)]]) {
    if(rows.length) count(label,rows.filter(r=>r.included).length,rows.length);
  }
  const info=node("details");
  info.append(node("summary","覆盖与处理详情"));
  for(const g of missing) {
    const image=images.find(i=>i.ordinal===g.ordinal);
    info.append(node("p",(image?.page_no?"图 "+image.page_no:"位置 "+g.ordinal)+" · "+(reasons[g.reason]||"未覆盖")));
  }
  const excluded=[...images,...videos].filter(r=>r.availability==="excluded");
  if(excluded.length) info.append(node("p","封面或装饰等已排除 "+excluded.length+" 项"));
  for(const video of videos) {
    const v=video.coverage;
    if(!v) continue;
    info.append(node("p","视频 "+clock(v.duration_ms)+" · 音轨已解码 "+clock(v.audio?.decoded_ms)+" · 字幕 "+(v.subtitle_cues||0)+" 条"));
    info.append(node("p","画面抽样 "+(v.frames?.frames||0)+" 帧 · 最后采样 "+clock(v.frames?.last_frame_ms)+" · 复用 "+(v.reused_units||0)+" 个处理单元"));
    for(const [a,b] of v.frames?.gaps_ms||[]) info.append(node("p",clock(a)+" – "+clock(b)+" 未采样"));
  }
  if(images.length||videos.length) info.append(node("p","使用已有本地文字证据，未进行图表语义解读。"));
  if(c.dropped_claims) info.append(node("p","未通过核验 "+c.dropped_claims+" 条，已剔除。"));
  return [line,info];
}
function claims(rev,open) {
  const result=[];
  const map=new Map(rev.claims.map(c=>[c.claim_id,c]));
  for(const [kind,title] of Object.entries(sections)){
    const list=(rev.sections?.[kind]||[]).map(key=>map.get(key)).filter(Boolean);
    if(!list.length) continue;
    const section=node("section");
    section.append(node("h4",title+" · "+list.length));
    let index=0;
    const more=btn("展开更多",draw);
    function draw(){
      more.remove();
      for(const claim of list.slice(index,index+8)) {
        const card=node("div","","fx-claim");
        if(claim.speaker) card.append(node("small",claim.speaker));
        card.append(node("p",claim.text));
        if(claim.uncertainty) card.append(node("strong","待核 · "+claim.uncertainty,"fx-alert"));
        if(open && claim.evidence_ids?.length) card.append(btn("出处 "+claim.evidence_ids.length,e=>open(claim,e.currentTarget)));
        section.append(card);
      }
      index+=8;
      if(index<list.length) section.append(more);
    }
    draw();result.push(section);
  }
  return result;
}

export function mountFusion(root,item,{legacy,article=document}={}) {
  const controller=new AbortController();
  const signal=controller.signal;
  if(!enabled()||!id.test(item.id)||!Number.isSafeInteger(item.version)||item.version<1) {
    legacy?.();return ()=>{};
  }
  if(!document.querySelector("link[data-fusion]")) {
    const css=node("link");css.rel="stylesheet";css.href="/mobile/fusion.css";css.dataset.fusion="";
    document.head.append(css);
  }
  const base="/v2/contents/"+item.id+"/versions/"+item.version+"/analysis";
  const panel=node("section","","fx-panel");
  const note=node("p","正在核对第 "+item.version+" 版摘要…","fx-status");
  note.setAttribute("role","status");
  const main=node("div"), actions=node("div","","fx-actions");
  panel.append(note,main,actions);
  root.replaceChildren(panel);
  const active=()=>!signal.aborted && panel.isConnected;
  let state=null,sequence=0;
  async function request(suffix,body) {
    const res=await fetch(base+suffix,{signal:AbortSignal.any([signal,AbortSignal.timeout(15000)]),redirect:"error",cache:"no-store",
      ...(body&&{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})});
    const data=await res.json();
    if(!res.ok) throw Object.assign(new Error("analysis"),{status:res.status,code:data.detail});
    return data;
  }
  function paint() {
    const r=state.published, job=state.generation, c=state.coverage_detail;
    const partial=c.state==="partial";
    note.textContent="模拟预览 · 第 "+item.version+" 版"+(job?" · "+(phases[job.state]||"状态未知"):"");
    const [line,info]=stats(c);
    const title=node("h3",r?(partial?"部分覆盖":"已覆盖可用证据"):"暂无模拟摘要");
    if(r) info.append(node("p","生成于 "+format(r.published_at)+" · "+r.model_revision+" · "+r.prompt_version));
    info.append(node("p","仅本地模拟 · 云端调用 0 次"));
    main.replaceChildren(title,line);
    if(r?.upgrade_available) main.append(node("p","新证据已就绪，可手动更新。","fx-alert"));
    if(job?.state==="failed"&&r) main.append(node("p","本次更新失败，仍显示上次可用的修订。","fx-alert"));
    if(partial) main.append(node("p","有未覆盖或待核实的内容，请结合原文查看。","fx-alert"));
    main.append(info);
    if(r) {
      main.append(node("p",r.summary,"fx-lead"),...claims(r));
      main.append(node("p","原文陈述和数据仅代表来源所述，未独立核实。","fx-disclaimer"));
    }
    actions.replaceChildren(btn("重新读取",load));
    if(legacy) actions.append(btn("查看正式摘要",legacy));
  }
  async function load() {
    const current=++sequence;
    try {
      const next=await request("?target=summary");
      if(!active()||current!==sequence) return;
      if(next.version!==item.version||next.origin!=="simulation"||next.target!=="summary"||
          (next.published&&(!id.test(next.published.revision_id)||next.published.origin!=="simulation"))) throw Error("scope");
      state=next;
      paint();
    } catch(error) {
      if(!active()||current!==sequence) return;
      state=null; main.replaceChildren();
      note.textContent=[401,403,404].includes(error.status)?"当前版本的预览不可访问":"模拟预览暂不可用";
      actions.replaceChildren(btn("重新读取",load));
      if(legacy) actions.append(btn("查看正式摘要",legacy));
    }
  }
  const recheck=()=>{if(!document.hidden&&active()) void load()};
  document.addEventListener("visibilitychange",recheck,{signal});
  const observer=new MutationObserver(()=>{if(!panel.isConnected) stop()});
  observer.observe(document.body,{childList:true,subtree:true});
  function stop(){controller.abort();observer.disconnect();panel.remove()}
  void load();
  return stop;
}
