// Manual previews are session-bound. No article text, plan or credentials in local storage.
const uuid=/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i;
const labels={queued:"等待执行",running:"正在处理",succeeded:"处理完成",partial:"部分覆盖",revoked:"已取消",failed:"生成失败",
  image:"读图",video:"分析画面",extract:"分段提取",summary:"综合摘要",prepare:"核对材料"};
const messages={
  settlement_pending:"有一笔调用费用待核对，先不要重发。",manual_budget_exceeded:"预留金额超过本文或当日预算。",
  manual_call_limit:"本次请求次数过多，请少选几页或只复用已有材料。",manual_cloud_disabled:"云端手动调用尚未开启。",
  summary_export_denied:"该来源没有摘要授权。",video_export_denied:"该视频未授权外发。",rate_limited:"模型服务限流，请稍后手动重试。",
  manual_busy:"已有任务在处理，请稍后重试。",estimate_changed:"材料或配置有变化，请重新估算。",material_changed:"材料已变化，请重新读取。",
  partial_not_allowed:"材料不完整，可允许部分覆盖后再试。",insufficient_material:"还没有可用证据，请选择可读取的图页。",
  no_verified_claims:"没有可核实的结论，请查看原文。",lease_expired:"上次任务中断，请核对费用后再重试。",
  revision_changed:"当前预览已变化，请重新读取。",outside_manual_scope:"该版本未开放手动分析。",cancelled:"已停止后续步骤。",
  model_unavailable:"该模型尚未配置。",model_input_unsupported:"当前模型不支持这项输入。",image_unreadable:"图片无法读取。",
  manual_timeout:"分析超时，已停止后续请求。",upstream_rejected:"上游未接受请求，请检查配置。",
};
const gaps={not_prepared:"未解析",missing:"缺失",unavailable:"归档不可用",blocked:"未授权",reference_only:"仅有链接",
  image_unreadable:"无法辨认",video_partial:"视频仅部分覆盖",unverified_values:"含待核数据",no_text_evidence:"无文字证据"};
const modelNames={"deepseek-flash":"DeepSeek Flash","glm-5.3-flash":"GLM-5.3-Flash"};
const money=amount=>"¥"+Number(amount).toFixed(6).replace(/0{1,4}$/,"");

// Some legacy archives display images in a different order than the source snapshot.
// Use the object identity to explain the difference. Never submit a display position.
export function pageLabel(item, page) {
  const no=page.page_no;
  if(!uuid.test(page.object_id))return "图 "+no;
  const displayed=(item.blocks||[]).filter(b=>b.type==="image"&&!["cover","poster"].includes(b.role));
  if(displayed[no-1]?.mediaId===page.object_id)return "图 "+no;
  const positions=displayed.flatMap((b,i)=>b.mediaId===page.object_id?[i+1]:[]);
  return (positions.length===1?"阅读图 "+positions[0]+" / ":"")+"解析图 "+no;
}

export function mountManual({root,item,legacy,panel,note,actions,main,request,controller,active,sourceNode,
    speechTools,stopVoice,setReload,node,btn,sections,clock,format}) {
  panel.classList.add("fx-manual");
  const {signal}=controller;
  const call=(path="",data)=>request("/manual"+path,data);
  let current,sequence=0,timer,detail,cleanup;
  function button(text,fn,primary=false){
    const el=btn(text,fn);
    if(primary)el.classList.add("fx-primary");
    return el;
  }
  function reset(){
    clearTimeout(timer);stopVoice();cleanup?.();
    main.replaceChildren();actions.replaceChildren();
  }
  function inform(error) {
    if(!active())return;
    reset();
    const denied=[401,403,404,409].includes(error.status);
    note.textContent=messages[error.code]||(denied?"当前版本的手动预览不可访问。":"操作未完成，请重新读取状态。");
    actions.append(button("重新读取",load));
    if(legacy)actions.append(button("查看正式摘要",legacy));
  }
  function describe(c) {
    const line=node("div","","fx-stats"),info=node("details");
    const count=(name,n,d)=>{if(d)line.append(node("span",name+" "+n+"/"+d))};
    count("段落",c.text?.included,c.text?.declared);
    const images=c.images.filter(i=>i.availability!=="excluded");
    count("图页",images.filter(i=>i.included).length,images.length);
    if(c.videos.length)line.append(node("span","视频 "+c.videos.filter(v=>v.included).length+" 段有证据"));
    info.append(node("summary","查看覆盖与缺口"));
    for(const v of c.videos){
      const x=v.coverage;
      if(!x)continue;
      info.append(node("p","语音 "+x.speech_segments+" 段，末次 "+clock(x.last_speech_ms)+"。字幕 "+x.subtitle_segments+" 条，画面 "+x.visual_segments+" 条，末次 "+clock(x.last_visual_ms)+"。"));
      for(const w of x.visual_windows||[])info.append(node("p","静音画面抽样 "+clock(w.start_ms)+" 至 "+clock(w.end_ms)));
      info.append(node("p","末次证据只表示时间位置，无法证明全片已覆盖。"));
    }
    for(const gap of c.gaps){
      const pic=images.find(i=>i.ordinal===gap.ordinal);
      info.append(node("p",(pic?pageLabel(item,current.images.find(i=>i.page_no===pic.page_no)||pic):"位置 "+gap.ordinal)+" · "+(gaps[gap.reason]||"未覆盖")));
    }
    if(c.dropped_claims)info.append(node("p","有 "+c.dropped_claims+" 处内容未采用。"));
    if(c.images.length>images.length)info.append(node("p","排除封面或装饰等 "+(c.images.length-images.length)+" 项。"));
    if(info.childElementCount===1)info.append(node("p","已覆盖本版本可用材料，自动识别内容仍需核对。"));
    main.append(line,info);
  }
  async function evidence(point,trigger) {
    stopVoice();cleanup?.();
    const rid=current.revision.revision_id;
    const holder=root.closest(".margin,.sheet-body")||root,top=holder.scrollTop;
    const part=detail=node("section","","fx-evidence");
    const back=button("返回摘要",()=>{cleanup();trigger.focus({preventScroll:true});holder.scrollTop=top});
    cleanup=()=>{
      for(const video of part.querySelectorAll("video")){video.pause();video.removeAttribute("src");video.load()}
      part.remove();main.hidden=false;actions.hidden=false;cleanup=null;detail=null;
    };
    main.hidden=true;actions.hidden=true;panel.append(part);holder.scrollTop=0;
    part.append(back,node("h4","原始出处"),node("p",point.text));back.focus({preventScroll:true});
    try{
      const reply=await call("/revisions/"+rid+"/evidence?number="+point.number);
      if(!active()||part!==detail)return;
      if(reply.revision_id!==rid||reply.number!==point.number||!reply.items.length)throw Error("stale");
      for(const {location,excerpt,original_video_only} of reply.items){
        if(!point.sources.some(a=>a.evidence_id===location.evidence_id))throw Error("stale");
        part.append(sourceNode({location,kind:location.kind,quality:location.quality,
          text:original_video_only?"仅保留时间定位，请打开原视频核对。":excerpt}));
      }
    }catch(error){if(part===detail)inform(error)}
  }
  function renderRevision(r) {
    const c=r.coverage_detail,partial=c.state!=="complete";
    main.append(node("h3",partial?"部分覆盖":"已覆盖可用材料"));
    describe(c);
    main.append(node("p",r.summary,"fx-lead"));
    if(current.speech_available)main.append(speechTools(r));
    for(const point of r.citations){
      const row=node("section","","fx-claim");
      row.append(node("strong",sections[point.type]||"待核实"));
      if(r.citations.length>1||point.text!==r.summary)row.append(node("p",point.text));
      row.append(button("查看出处 "+point.sources.length,e=>evidence(point,e.currentTarget)));
      main.append(row);
    }
    main.append(node("small","DeepSeek Flash · "+format(r.created_at)),
      node("p","原文陈述和图表数据未经独立核实。","fx-disclaimer"));
  }
  function setup(action){
    reset();
    note.textContent="手动分析 · 第 "+item.version+" 版";
    main.append(node("h3",action==="refresh_summary"?"仅更新摘要":"选择本次材料"));
    main.append(node("p","复用已有正文、图页证据和转录。本次选择只影响新增解析。"));
    const pages=current.images.filter(r=>r.status==="ready"&&!r.cached&&current.image_export);
    const selected=new Set(),intervals=[];
    if(action!=="refresh_summary"&&pages.length){
      const group=node("fieldset","","fx-pages");
      group.append(node("legend","待解析图页 · "+pages.length+" 页"));
      if(pages.some(p=>pageLabel(item,p).startsWith("阅读图 "))) {
        main.append(node("p","这篇文章的阅读顺序与原始图序不同。请对照缩略图选择，提交时使用解析图号。","fx-disclaimer"));
      }
      for(const page of pages){
        const label=node("label"),box=node("input");
        box.type="checkbox";box.checked=pages.length<=2;
        const change=()=>box.checked?selected.add(page.page_no):selected.delete(page.page_no);
        box.onchange=change;change();
        const title=pageLabel(item,page);
        if(uuid.test(page.object_id)){
          const thumbnail=node("img");
          thumbnail.alt="";thumbnail.loading="lazy";thumbnail.decoding="async";
          thumbnail.onerror=()=>thumbnail.remove();
          thumbnail.src="/v2/contents/"+item.id+"/versions/"+item.version+"/media/"+page.object_id+"?variant=thumbnail";
          label.className="fx-page-preview";
          label.append(thumbnail);
        }
        label.append(box,node("span",title));group.append(label);
      }
      const all=button("全选",()=>{for(const el of group.querySelectorAll("input")){el.checked=true;el.onchange()}});
      const none=button("清空",()=>{for(const el of group.querySelectorAll("input")){el.checked=false;el.onchange()}});
      main.append(group,all,none);
    }
    if(action!=="refresh_summary")for(const video of current.videos){
      if(video.status!=="ready"||!current.video_export){
        main.append(node("p",video.reused?"此视频只复用已有解析。":"视频暂无获准的可用解析。","fx-disclaimer"));continue;
      }
      const field=node("fieldset","","fx-range"),toggle=node("input"),label=node("label");
      toggle.type="checkbox";label.append(toggle,node("span","补充视频 "+video.ordinal+" 的画面"));
      const input=(text,initial)=>{
        const el=node("input"),row=node("label");
        el.type="number";el.min="0";el.step="0.001";el.value=initial;
        el.disabled=true;row.append(node("span",text),el);field.append(row);return el;
      };
      field.append(label);
      const a=input("开始秒数","0"),b=input("结束秒数","18");
      toggle.onchange=()=>{a.disabled=b.disabled=!toggle.checked};
      intervals.push(()=>toggle.checked?{type:"video",object_id:video.object_id,sha256:video.sha256,
        start_ms:Math.round(a.valueAsNumber*1000),end_ms:Math.round(b.valueAsNumber*1000)}:null);
      field.append(node("small","只发送静音片段，每段最长 18 秒。"));main.append(field);
    }
    const label=node("label","","fx-check"),partial=node("input");
    partial.type="checkbox";partial.checked=true;
    label.append(partial,node("span","材料缺失时允许生成部分摘要"));main.append(label);
    actions.append(button("估算费用",()=>{
      const clips=intervals.map(fn=>fn()).filter(Boolean);
      if(clips.length>2||clips.some(c=>!Number.isSafeInteger(c.start_ms)||!Number.isSafeInteger(c.end_ms)||
          c.start_ms<0||c.end_ms<=c.start_ms||c.end_ms-c.start_ms>18000)){
        note.textContent="最多选两个片段，结束时间须晚于开始时间且每段不超过 18 秒。";return;
      }
      if(selected.size>40 && selected.size!==pages.length){note.textContent="最多指定 40 页。";return}
      void quote({action,pages:selected.size>40?null:[...selected],clips,allow_partial:partial.checked});
    },true),button("返回",paint));
  }
  async function quote(options){
    reset();
    const token=++sequence;
    note.textContent="正在核对材料和预算…";
    try{
      const plan=await call("/estimate",options);
      if(!active()||token!==sequence)return;
      if(!/^[a-f\d]{64}$/.test(plan.plan_hash)||!Number.isSafeInteger(plan.estimated_calls)||
          !Number.isFinite(Number(plan.cost_ceiling_cny)))throw Error("plan");
      note.textContent="第 "+item.version+" 版 · 尚未调用模型";
      main.append(node("h3",plan.cached_revision?"可复用现有预览":"预计 "+plan.estimated_calls+" 次调用"));
      if(!plan.cached_revision)main.append(node("p",plan.models.map(m=>modelNames[m]||"未知模型").join("、")));
      main.append(node("p","新增 "+plan.new_images+" 张图、"+plan.clips+" 个静音片段。复用 "+plan.cached_images+" 张图、"+plan.reused_videos+" 段视频。"),
        node("p","本次预留 "+money(plan.cost_ceiling_cny),"fx-lead"),node("small","实际费用以上游账单为准。"));
      if(plan.new_images){
        const chosen=current.images.filter(p=>p.status==="ready"&&!p.cached&&
          (options.pages===null||options.pages.includes(p.page_no)));
        if(chosen.length)main.append(node("p","本次所选　"+chosen.map(p=>pageLabel(item,p)).join("、"),"fx-page-selection"));
      }
      if(plan.blocked)main.append(node("p",messages[plan.blocked]||"当前无法提交，请核对权限和预算。","fx-alert"));
      else if(!plan.cached_revision&&plan.estimated_calls>0){
        const body={options,operation_id:crypto.randomUUID(),expected_plan_hash:plan.plan_hash,
          max_cost_cny:plan.cost_ceiling_cny,confirm_paid:true};
        const confirm=button("确认生成",async()=>{
          for(const el of actions.querySelectorAll("button"))el.disabled=true;
          note.textContent="正在提交第 "+item.version+" 版…";
          try{
            await call("/jobs",body);
            if(active()&&token===sequence)await load();
          }catch(error){
            if(!active()||token!==sequence)return;
            if(error.status)inform(error);
            else{
              note.textContent="提交状态未知，请核对同一个请求。";
              confirm.textContent="核对原请求";confirm.disabled=false;
            }
          }
        },true);
        actions.append(confirm);
      }
      actions.append(button("返回摘要",load));
    }catch(error){if(token===sequence)inform(error)}
  }
  function paint(){
    reset();
    const {revision:r,job}=current;
    const busy=["queued","running"].includes(job?.state);
    note.textContent="手动预览 · 第 "+item.version+" 版";
    if(busy){
      const progress=node("progress");progress.max=job.estimated_calls;progress.value=job.completed_calls;
      progress.setAttribute("aria-label","模型调用进度");
      main.append(node("p",(labels[job.step]||labels[job.state])+" · "+job.completed_calls+"/"+job.estimated_calls),progress);
      actions.append(button("取消任务",async e=>{
        e.currentTarget.disabled=true;
        try{clearTimeout(timer);await call("/jobs/"+job.job_id+"/cancel",{});if(active())await load()}catch(err){inform(err)}
      }));
      timer=setTimeout(load,2000);
    }
    if(job?.error_code)main.append(node("p",messages[job.error_code]||"生成未完成，请核对材料和本次费用。","fx-alert"));
    if(job?.usage){
      main.append(node("small","上次请求 "+job.usage.calls+" 次，估算 "+money(job.usage.estimated_cny)));
      if(Number(job.usage.pending_cny)>0)main.append(node("p","待核 "+money(job.usage.pending_cny)+"，已停止重发。","fx-alert"));
    }
    if(r)renderRevision(r);
    else if(!busy)main.append(node("h3","尚无手动预览"),node("p","可选图页 "+current.images.filter(i=>i.status==="ready").length+
      " 张，可复用视频 "+current.videos.filter(v=>v.reused).length+" 段。确认费用后才会调用模型。"));
    if(!busy&&!(Number(job?.usage?.pending_cny)>0)){
      actions.append(button(r?"补充材料":"选择材料",()=>setup("generate"),true));
      if(r)actions.append(button("仅更新摘要",()=>setup("refresh_summary")));
      if(job?.can_retry)actions.append(button("手动重试",()=>setup("retry_failed")));
    }
    actions.append(button("重新读取",load));
    if(legacy)actions.append(button("查看正式摘要",legacy));
  }
  async function load(){
    if(!active())return;
    clearTimeout(timer);
    const token=++sequence;
    try{
      const next=await call();
      if(!active()||sequence!==token)return;
      if(next.mode!=="manual"||next.version!==item.version||next.automatic!==false||
         (next.job&&!uuid.test(next.job.job_id))||(next.revision&&(!uuid.test(next.revision.revision_id)||
          next.revision.origin!=="manual"||next.revision.official!==false)))throw Error("scope");
      current=next;paint();
    }catch(err){if(token===sequence)inform(err)}
  }
  setReload(load);
  const observer=new MutationObserver(()=>{if(!panel.isConnected)stop()});
  observer.observe(document.body,{childList:true,subtree:true});
  function stop(){observer.disconnect();controller.abort();reset();panel.remove()}
  document.addEventListener("visibilitychange",()=>{
    if(document.hidden){++sequence;reset();note.textContent="切回页面时重新核对权限。"}
    else void load();
  },{signal});
  void load();
  return stop;
}
