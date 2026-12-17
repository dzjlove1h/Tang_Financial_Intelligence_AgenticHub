// Shared mobile drawer and desktop margin. No model transport, markdown or persistent article cache.
import { mountManual, pageLabel } from "./manual-panel.mjs";
import {previewAudio} from "./listen-api.mjs";
const id = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const sections = {reported_fact:"原文陈述",author_view:"作者观点",key_metric:"核心数据",
  investment_logic:"投资逻辑",risk:"风险",uncertainty:"待核实"};
const reasons={not_prepared:"证据未准备",missing:"缺失",video_partial:"视频仅部分解析",invalid_time:"时间超出范围",
  no_text_evidence:"未提取到文字",unverified_values:"数字待核",reference_only:"仅有外链",deferred:"尚未解析",
  unavailable:"不可用",pending:"归档中",restricted:"未获授权",denied:"未获授权"};
const phases={queued:"等待处理",running:"正在综合",retry_wait:"等待重试",failed:"更新失败",cancelled:"已取消",succeeded:"处理完成"};
export function enabled() {
  return ["simulation","manual"].includes(document.querySelector('meta[name="reader-fusion"]')?.content);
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
  const manual=document.querySelector('meta[name="reader-fusion"]')?.content==="manual";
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
  let stopVoice;
  function speechTools(rev){
    const area=node("div","","fx-voice"), voice=node("select"),msg=node("small");
    const voiceLabel=manual?"听预览":"听模拟摘要";
    voice.setAttribute("aria-label",manual?"预览朗读音色":"模拟摘要音色");
    for(const [code,label] of [["Serena","温柔女声"],["Vivian","明亮女声"],["Dylan","青年男声"],["Uncle_Fu","成熟男声"]]){
      const option=node("option",label);option.value=code;voice.append(option);
    }
    msg.setAttribute("role","status");
    let run,player,url;
    stopVoice=()=>{
      run?.abort();run=null;
      if(player){player.pause();player.removeAttribute("src");player.load();player=null}
      if(url) URL.revokeObjectURL(url);
      url=null;play.textContent=voiceLabel;msg.textContent="";
    };
    const play=btn(voiceLabel,async()=>{
      if(run){stopVoice();return}
      run=new AbortController();
      const current=run;
      play.textContent="停止";
      msg.textContent="正在核对修订和语音权限…";
      try {
        const {blob,cached}=await previewAudio(item,rev,voice.value,AbortSignal.any([signal,current.signal,AbortSignal.timeout(300000)]));
        if(run!==current||!active())return;
        url=URL.createObjectURL(blob);
        player=new Audio(url);
        player.onended=()=>{if(run===current)stopVoice()};
        await player.play();
        if(run===current) msg.textContent=cached?"正在播放 · 已复用同版音频":manual?"正在播放 · 手动分析预览":"正在播放 · 本地模拟预览";
      }catch(error){
        if(run!==current||!active())return;
        stopVoice();
        if([401,403,404,409].includes(error.status)){
          main.replaceChildren();actions.replaceChildren(btn("重新读取",manual?manualReload:load));
          note.textContent="修订或权限已变化，请重新读取。";
        }else msg.textContent=error.status===429?"语音服务忙，请稍后重试。":"朗读暂不可用，请重新尝试。";
      }
    });
    voice.onchange=()=>stopVoice();
    area.append(voice,play,msg);
    return area;
  }
  let timer, quote, operation, releaseMedia;
  const message = {
    plan_changed:"证据或配置已变化，请重新估算。", unknown_charge:"用量待核对，已停止重发。",
    partial_not_allowed:"存在未覆盖内容，完整模式无法生成。", insufficient_material:"没有足够的本地证据。",
    generation_active:"该版本已有处理中的任务。", nothing_to_retry:"当前没有可以重试的步骤。",
    simulation_budget_article:"本篇模拟额度不足。",simulation_budget_org:"组织模拟额度不足。",
    simulation_budget_source:"来源模拟额度不足。"
  };
  function report(error) {
    if (!active() || signal.aborted) return;
    if ([401,403,404].includes(error.status)) {
      stopVoice?.();releaseMedia?.();
      main.replaceChildren(); actions.replaceChildren(btn("重新读取",load));
      note.textContent="当前修订或证据已不可访问，请重新读取。";
      return;
    }
    note.textContent=message[error.code]||"操作未完成，请重新读取任务状态。";
  }
  function controls(r,job) {
    const cap=state.capabilities||{};
    clearTimeout(timer);
    if (cap.unknown_charge) {
      main.append(node("p",message.unknown_charge,"fx-alert"));return;
    }
    if (["queued","running","retry_wait"].includes(job?.state)) {
      const progress=job.checkpoint?.completed_calls;
      if (progress) main.append(node("p","已完成 "+progress+" 步"));
      if(job.retry_at) main.append(node("p","下次重试 "+format(job.retry_at)));
      const op=cap.cancel_operation_id||operation?.[job.job_id];
      if(id.test(op)&&id.test(job.job_id)) actions.prepend(btn("取消本次请求",async e=>{
        e.currentTarget.disabled=true;
        try {
          await request("/jobs/"+job.job_id+"/cancel",{operation_id:op});
          operation=null; await load();
        } catch(error){report(error)}
      }));
      if(!document.hidden) timer=setTimeout(load,Math.max(3000,Math.min(60000,(Date.parse(job.retry_at)-Date.now())||0)));
      return;
    }
    if (!cap.generate||cap.cloud!==false) return;
    const offer=(text,action)=>{
      const trigger=btn(text,()=>estimate(action,action==="retry_failed"?cap.retry_allow_partial!==false:true));
      trigger.className="fx-primary"; actions.prepend(trigger);
    };
    if(!r||r.upgrade_available) offer(r?"使用新证据":"生成模拟摘要","generate");
    else if(cap.refresh_summary) offer("刷新模拟摘要","refresh_summary");
    if(cap.retry_failed) offer("重试未完成步骤","retry_failed");
  }
  async function estimate(action,partial) {
    const token=++sequence;
    actions.replaceChildren(node("span","正在核对可用证据…"));
    try{
      const plan=await request("/estimate?target=summary&action="+action+"&allow_partial="+partial);
      if(!active()||token!==sequence)return;
      if(plan.origin!=="simulation"||plan.external_calls!==0||plan.cost_ceiling_cny!=="0.00"||
          plan.action!==action||plan.allow_partial!==partial||!/^[0-9a-f]{64}$/.test(plan.plan_hash)) throw Error("plan");
      const detail=node("div","","fx-quote");
      const back=btn("返回",paint);
      actions.replaceChildren(detail,back);
      if(plan.blocked?.length){
        detail.append(node("p",message[plan.blocked[0]]||"当前版本无法执行此操作。"));
        return;
      }
      detail.append(node("strong",plan.cached?"将复用现有修订":plan.shared?"将共享现有任务":"预计 "+plan.calls_estimate+" 次本地模拟 · 云端费用 0 元"));
      if(plan.expected?.gaps?.length)detail.append(node("p","有 "+plan.expected.gaps.length+" 项缺口，仅使用现有证据。","fx-alert"));
      if(action!=="retry_failed") {
        const strict=node("input");strict.type="checkbox";strict.checked=!partial;
        strict.onchange=()=>estimate(action,!strict.checked);
        const label=node("label");label.append(strict," 仅接受完整覆盖");detail.append(label);
      }
      const payload={target:"summary",execution:"local_only",max_cost_cny:"0.00",action,allow_partial:partial,
        operation_id:crypto.randomUUID(),expected_plan_hash:plan.plan_hash};
      quote=payload;
      const send=btn("确认提交",async()=>{
        if(quote!==payload || token!==sequence)return;
        send.disabled=true;back.disabled=true;
        detail.querySelectorAll("input").forEach(n=>n.disabled=true);
        try {
          const row=await request("/jobs",payload);
          if(!active()||token!==sequence)return;
          operation={[row.job_id]:payload.operation_id}; quote=null; await load();
        } catch(error) {
          if(!active()||token!==sequence)return;
          report(error);
          if(!error.status) {send.disabled=false;send.textContent="重查同一请求"}
          back.disabled=false;
        }
      });
      send.className="fx-primary";actions.insertBefore(send,back);send.focus({preventScroll:true});
    }catch(error){
      if(active()&&token===sequence){actions.replaceChildren(btn("返回摘要",paint));report(error)}
    }
  }
  function sourceNode(unit) {
    const loc=unit.location||{}, part=node("section","","fx-source");
    const fallback=manual&&id.test(loc.object_id)?{type:unit.kind==="image"?"image":"video",url:base.slice(0,-9)+"/media/"+loc.object_id}:null;
    const block=item.blocks?.find(b=>b.mediaId===loc.object_id&&b.availability==="ready")||fallback;
    const isText=unit.kind==="paragraph";
    const timed=Number.isSafeInteger(loc.start_ms)&&loc.start_ms>=0&&loc.end_ms>=loc.start_ms;
    const label=isText?"段落 "+String(loc.paragraph_id).replace(/^p/,""):
      unit.kind==="image"?(manual?pageLabel(item,loc):(item.layout==="grouped"?"图库 ":"图 ")+(loc.page_no||"—")):
      ({speech:"语音",subtitle:"字幕",screen_text:"画面文字",scene:"画面",burned_caption_candidate:"画面字幕",transcript:"已有转录"}[unit.kind]||"视频")+" "+(timed?clock(loc.start_ms)+" – "+clock(loc.end_ms):"无时间定位");
    part.append(node("strong",label),node("p",unit.text));
    if(unit.quality!=="source")part.append(node("small",["uncertain","conflict"].includes(unit.quality)?"需核对原始材料":"自动识别 · 未人工核实"));
    if(isText) {
      const target=[...(article?.querySelectorAll("[data-pid]")||[])].find(p=>p.dataset.pid===loc.paragraph_id&&p.textContent.includes(unit.text.trim()));
      if(target) part.append(btn("定位原段",()=>{
        if(!target.isConnected)return;
        panel.closest("dialog")?.close();
        target.tabIndex=-1;
        target.classList.add("fx-anchor");
        target.focus({preventScroll:true});target.scrollIntoView({block:"center"});
        setTimeout(()=>target.classList.remove("fx-anchor"),3600);
      }));
    } else if(block && id.test(loc.object_id) && block.url===base.slice(0,-9)+"/media/"+loc.object_id) {
      if(unit.kind==="image" && block.type==="image"){
        part.append(btn("查看原图",e=>{
          e.currentTarget.remove();
          const wrap=node("div","","fx-image"),image=node("img");
          image.alt=label;image.onerror=()=>wrap.replaceChildren(node("p","原图已不可用"));
          image.src=block.url;wrap.append(image);
          const b=loc.bbox;
          if(Array.isArray(b)&&b.length===4&&b.every(x=>Number.isFinite(x)&&x>=0&&x<=1)&&b[2]>b[0]&&b[3]>b[1]){
            const mark=node("span");
            Object.assign(mark.style,{left:b[0]*100+"%",top:b[1]*100+"%",width:(b[2]-b[0])*100+"%",height:(b[3]-b[1])*100+"%"});
            wrap.append(mark);
          }
          part.append(wrap);
        }));
      }else if(timed&&block.type==="video") {
        part.append(btn("跳到 "+clock(loc.start_ms),e=>{
          e.currentTarget.remove();
          const player=node("video");
          player.controls=true;player.playsInline=true;player.preload="metadata";
          player.onloadedmetadata=()=>{
            if(loc.start_ms/1000>=player.duration)return player.replaceWith(node("p","时间点已失效"));
            player.currentTime=loc.start_ms/1000;
          };
          player.onerror=()=>player.replaceWith(node("p","原视频已不可用"));
          player.src=block.url;part.append(player);
        }));
      }
    }
    return part;
  }
  function openClaim(claim,trigger) {
    stopVoice?.();
    const rid=state.published.revision_id;
    const holder=root.closest(".sheet-body,.margin")||root,top=holder.scrollTop;
    const detail=node("div","","fx-evidence");
    const back=btn("返回摘要",()=>{releaseMedia();trigger.focus({preventScroll:true});holder.scrollTop=top});
    releaseMedia=()=>{
      for(const v of detail.querySelectorAll("video")){v.pause();v.removeAttribute("src");v.load()}
      detail.remove();main.hidden=false;actions.hidden=false;releaseMedia=null;
    };
    main.hidden=true;actions.hidden=true;panel.append(detail);
    detail.append(back,node("h4","原始证据"),node("p",claim.text));
    holder.scrollTop=0;back.focus({preventScroll:true});
    async function page(after) {
      const wait=node("p","正在核验引用…");detail.append(wait);
      try{
        const data=await request("/revisions/"+rid+"/evidence?claim_id="+claim.claim_id+"&after="+after+"&limit=10");
        if(!active()||!detail.isConnected)return;
        if(data.revision_id!==rid||data.claim_id!==claim.claim_id||!Array.isArray(data.items)||
            data.items.some(u=>!claim.evidence_ids.includes(u.id))) throw Error("wrong evidence");
        if(!data.items.length)detail.append(node("p","没有可用的原始证据"));
        for(const u of data.items)detail.append(sourceNode(u));
        if(Number.isSafeInteger(data.next_after)&&data.next_after>after)detail.append(btn("更多出处",e=>{e.currentTarget.remove();page(data.next_after)}));
      }catch(error){
        if(!detail.isConnected)return;
        if([401,403,404].includes(error.status))report(error);
        else detail.append(node("p","引用暂不可用"));
      }finally{wait.remove()}
    }
    if(/^[a-f0-9]{64}$/.test(claim.claim_id))void page(0);
  }
  function paint() {
    stopVoice?.();releaseMedia?.();quote=null;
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
      main.append(node("p",r.summary,"fx-lead"));
      if(state.capabilities?.preview_speech)main.append(speechTools(r));
      main.append(...claims(r,openClaim));
      main.append(node("p","原文陈述和数据仅代表来源所述，未独立核实。","fx-disclaimer"));
    }
    actions.replaceChildren(btn("重新读取",load));
    controls(r,job);
    if(legacy) actions.append(btn("查看正式摘要",legacy));
  }
  async function load() {
    clearTimeout(timer);stopVoice?.();releaseMedia?.();quote=null;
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
  let manualReload;
  if(manual) {
    return mountManual({root,item,legacy,panel,note,actions,main,request,controller,active,sourceNode,
      speechTools,stopVoice:()=>stopVoice?.(),setReload:fn=>{manualReload=fn},node,btn,sections,clock,format});
  }
  const recheck=()=>{if(document.hidden){stopVoice?.();clearTimeout(timer)}else if(active()) void load()};
  document.addEventListener("visibilitychange",recheck,{signal});
  const observer=new MutationObserver(()=>{if(!panel.isConnected) stop()});
  observer.observe(document.body,{childList:true,subtree:true});
  function stop(){stopVoice?.();clearTimeout(timer);releaseMedia?.();controller.abort();observer.disconnect();panel.remove()}
  void load();
  return stop;
}
