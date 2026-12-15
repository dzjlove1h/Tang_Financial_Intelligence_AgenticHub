// 登录站点独有的阅读工具。文档、锚点和笔记不写入 localStorage。
import { button, el, icon, toast } from "./ui.mjs";
import { capture, jump, paint } from "./selection.mjs";

const palette = {yellow:"黄色",green:"绿色",blue:"蓝色",pink:"粉色"};
const missing = {missing:"原文已变化",ambiguous:"有多处相同文字",invalid:"原选区无法还原",restricted:"该版本正文已受限"};
const kinds = {highlights:"我的划线",notes:"我的笔记",bookmarks:"我的收藏",folders:"收藏夹"};
const uuid = () => crypto.randomUUID();
const articleRoute = id => "#/a/"+id;
const box = (...nodes) => el("div","k-row",...nodes);
const copy = text => el("p","k-text",text);
const meta = text => el("p","k-meta",text);
const excerpt = (text,color) => {
  const node=el("blockquote","k-quote",text);
  if(color) node.dataset.color=color;
  return node;
};
const labels = {private:"仅自己可见",public:"已公开",hidden:"已下架"};
const personal = "本文只在你的个人来源里，同事读不到，公开后他们也看不到。";
const organization = sources => sources?.some(s=>s.scope==="organization");
const tag = value => el("span","k-tag"+(value==="public"?" on":""),labels[value] || labels.private);
const peerDate = new Intl.DateTimeFormat("zh-CN",{month:"long",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false});
const messages = {401:"会话已结束，请重新登录",403:"当前没有保存权限",404:"文章或记录已不可用",
  409:"收藏夹重名或记录已变化，请重新核对",412:"另一台设备已修改这条记录。请保留草稿，重新打开后再编辑",
  413:"内容过长，请缩短选区或笔记",422:"选区与原文不一致或输入不符合要求，请重新选择"};
async function api(path, method="GET", payload, revision) {
  const headers = {};
  if (payload) headers["Content-Type"]="application/json";
  if (revision != null) headers["If-Match"]='"'+revision+'"';
  const res=await fetch(path.startsWith("/")?path:"/v1/knowledge/"+path,{method,headers,priority:"high",body:payload ? JSON.stringify(payload) : undefined});
  if (!res.ok) {
    const detail=[403,422].includes(res.status) && (await res.json().catch(()=>null))?.detail;
    const message=["公开笔记最多 5000 字","这条笔记已下架"].includes(detail) ? detail : messages[res.status];
    throw Object.assign(new Error(message || "暂时无法连接个人知识库，请重试"),{status:res.status});
  }
  return res.status === 204 ? null : res.json();
}

export function createKnowledge() {
  const panel=el("dialog","k-panel");
  panel.setAttribute("aria-labelledby","k-title");
  const picker=el("div","k-picker");
  picker.setAttribute("role","toolbar");
  picker.setAttribute("aria-label","选中文字");
  picker.hidden=true;
  document.body.append(panel,picker);
  let reading=null, pending=null, serial=0, paletteChoice="yellow", reselect=null;
  let saved, marks, refreshPanel=null, publicAvailable;
  const fallbackPermissions=new WeakMap();
  const action=(label,fn,cls="") => button("k-action "+cls,label,async event=>{
    const b=event.currentTarget;
    if(b.disabled) return;
    b.disabled=true;
    const context=reading, page=serial;
    try { await fn(); }
    catch(error) {
      if (reading!==context || page!==serial) return;
      const status=panel.querySelector(".k-status");
      const message=error.status ? error.message : "操作未完成，请检查网络后重试";
      if(panel.open && status) status.textContent=message;
      else toast(message);
    } finally { b.disabled=false; }
  });
  const close=()=>{ if(panel.open) panel.close(); serial++; reselect=null; refreshPanel=null; };
  panel.addEventListener("cancel",()=>{serial++; refreshPanel=null; clearSelection();});
  panel.addEventListener("click",event=>{
    if(event.target!==panel) return;
    const r=panel.getBoundingClientRect();
    if(event.clientY<r.top || event.clientX<r.left || event.clientX>r.right) close();
  });
  function show(title,...nodes) {
    refreshPanel=null;
    const heading=el("h2",null,title);
    heading.id="k-title";
    const x=button("icon-btn",icon("close"),close,{"aria-label":"关闭"});
    const status=el("div","k-status");
    status.setAttribute("role","alert");
    panel.replaceChildren(el("header","k-head",heading,x),el("div","k-body",...nodes),status);
    if(!panel.open) panel.showModal();
    panel.scrollTop=0;
    return ++serial;
  }
  function paletteSelect(value,onPick) {
    const node=el("div","k-colors");
    for(const [key,name] of Object.entries(palette)){
      const btn=button("k-dot",el("span",null,name),()=>{
        for(const peer of node.children) peer.setAttribute("aria-pressed",String(peer===btn));
        onPick(key);
      },{"aria-pressed":String(key===value),"aria-label":name});
      btn.dataset.color=key;
      node.append(btn);
    }
    return node;
  }
  function toolbar(top,anchor) {
    saved=action("收藏",()=>bookmarkEditor(reading.article.id,reading.state.bookmark),"k-bar");
    marks=action("划线",articlePanel,"k-bar");
    saved.hidden=marks.hidden=true;
    top.insertBefore(saved,anchor);
    top.insertBefore(marks,anchor);
  }
  function tools(ctx) {
    if (reading!==ctx) return;
    saved.hidden=!ctx.state || !!ctx.failure;
    saved.disabled=!!ctx.saving;
    marks.hidden=false;
    saved.classList.toggle("selected",!!ctx.state?.bookmark);
    saved.textContent=ctx.state?.bookmark ? "★ 已收藏":"☆ 收藏";
    saved.setAttribute("aria-pressed",String(!!ctx.state?.bookmark));
    marks.textContent=ctx.failure ? "重试划线" : ctx.state ? "划线 "+ctx.state.highlights.length : "划线";
    marks.disabled=!!ctx.saving || (!ctx.state && !ctx.failure);
    marks.classList.toggle("needs",!!ctx.state?.highlights.some(h=>h.status!=="resolved"));
  }
  function goToMark(h) {
    if (!reading) return;
    if (h.status!=="resolved") return details(h);
    close();
    if (!jump(reading.prose,h.id,reading.signal)) toast("当前排版无法定位，请打开标准原文");
  }
  function permissions(article) {
    if(globalThis.community?.permissions) return community.permissions(article).then(data=>data.items).catch(()=>null);
    if(!fallbackPermissions.has(article)) {
      fallbackPermissions.set(article,api("/v1/community/articles/"+article.id+"/permissions")
        .then(data=>data.items).catch(()=>{fallbackPermissions.delete(article);return null;}));
    }
    return fallbackPermissions.get(article);
  }
  function prepare(article) {
    const path="articles/"+article.id+"/";
    const result=Promise.all([
      api(path+"state?version="+article.version),
      api("/v1/community/"+path+"notes?version="+article.version).then(data=>data.items).catch(()=>null),
      permissions(article),
    ]);
    result.catch(()=>{}); // 如果正文渲染已取消，不留下未处理的拒绝。
    return result;
  }
  async function refresh(ctx,initial=null) {
    if (!ctx || ctx.signal.aborted) return;
    const seq=++ctx.sequence;
    try {
      const [data,publicNotes,sources]=await (initial || prepare(ctx.article));
      if (ctx!==reading || ctx.signal.aborted || seq!==ctx.sequence) return;
      ctx.state=data;
      publicAvailable=ctx.publicEnabled=Array.isArray(publicNotes);
      ctx.peers=ctx.publicEnabled ? publicNotes.filter(n=>!n.mine) : [];
      ctx.sources=sources;
      ctx.failure=null;
      tools(ctx);
      const redraw=() => {
        if(ctx!==reading || seq!==ctx.sequence) return;
        if (!window.getSelection()?.isCollapsed && ctx.prose?.contains(window.getSelection().anchorNode)) {
          ctx.awaitPaint=redraw;
          return;
        }
        paint(ctx.prose,ctx.blocks,[...data.highlights,...ctx.peers.map(n=>({...n,public:true}))]);
        if(panel.open && !ctx.saving && refreshPanel) {
          const scroll=panel.scrollTop;
          refreshPanel();
          panel.scrollTop=scroll;
        }
        if (pending?.content_id===ctx.article.id) {
          const target=pending;
          pending=null;
          const h=data.highlights.find(h=>h.id===(target.highlight_id||target.id));
          if (h) goToMark(h);
          else if (target.body) articlePanel("notes");
          else toast("该划线已移除");
        }
      };
      redraw();
    } catch (error) {
      if (ctx!==reading || ctx.signal.aborted || seq!==ctx.sequence) return;
      if ([401,403,404].includes(error.status)) {
        ctx.state=null;
        paint(ctx.prose,ctx.blocks,[]);
        close();
      }
      ctx.failure=error;
      tools(ctx);
      if(!ctx.state) marks.textContent="重试划线";
    }
  }
  async function finish(ctx,message,after) {
    if (ctx!==reading) return;
    close();
    picker.hidden=true;
    reselect=null;
    window.getSelection()?.removeAllRanges();
    if(ctx) {
      // 保存已提交时暂缓打开旧列表，等新快照绘制完成。
      ctx.saving=true;
      tools(ctx);
      try { await refresh(ctx); }
      finally { ctx.saving=false; tools(ctx); }
    }
    if (ctx!==reading) return;
    if(ctx?.failure) return toast("修改已提交，点击划线重新同步");
    toast(message);
    if(after) await after();
  }
  function open(root,article,signal,initial) {
    const prose=root.querySelector(".prose");
    const blocks=new Map(article.blocks.filter(b=>b.type==="paragraph" && b.id).map(b=>[b.id,b.text]));
    const ctx={article,prose,blocks,signal,state:null,sequence:0};
    reading=ctx;
    if(pending?.content_id!==article.id) pending=null;
    signal.addEventListener("abort",()=>{
      if(reading!==ctx) return;
      reading=null;
      reselect=null;
      close();
      panel.replaceChildren();
      picker.hidden=saved.hidden=marks.hidden=true;
    },{once:true});
    const choose=event=>{
      if (event.target.closest("a") || !window.getSelection()?.isCollapsed || !ctx.state) return;
      const ink=event.target.closest(".k-ink");
      if(!ink) return;
      const ids=ink.dataset.marks?.split(" ") || [];
      const peers=ink.dataset.public?.split(" ") || [];
      if(peers.length) return peerPanel(ids,peers);
      const all=ctx.state.highlights.filter(h=>ids.includes(h.id));
      if (all.length===1) details(all[0]);
      else show("重叠划线", ...all.map(markRow));
    };
    prose?.addEventListener("click",choose,{signal});
    prose?.addEventListener("keydown",event=>{
      if (event.key==="Enter" || event.key===" ") {
        if(event.target.matches(".k-ink")){event.preventDefault(); choose(event);}
      }
    },{signal});
    tools(ctx);
    void refresh(ctx,initial);
  }
  function sync() {
    if (!document.hidden && reading && !reading.saving && picker.hidden) void refresh(reading);
  }
  window.addEventListener("focus",sync);
  document.addEventListener("visibilitychange",sync);
  function clearSelection() {
    picker.hidden=true;
    reselect=null;
    window.getSelection()?.removeAllRanges();
  }
  async function changeVisibility(n,back) {
    const ctx=reading, page=serial, publish=n.visibility!=="public";
    await api("notes/"+n.id+"/visibility","PUT",{public:publish},n.revision);
    if(ctx!==reading) return;
    if(page!==serial) return sync();
    await finish(ctx,publish?"笔记已公开":"已改为仅自己可见",back);
  }
  function visibilityAction(n,sources,back) {
    if(n.visibility==="hidden") return null;
    if(n.visibility==="public") return action("改为仅自己可见",()=>changeVisibility(n,back));
    if(!sources) return meta("暂时无法读取来源权限，请稍后重试。");
    if(!organization(sources)) return meta(personal);
    return action("公开给同事",()=>changeVisibility(n,back));
  }
  async function savedNote(ctx,page,noteId,highlightId) {
    if(ctx!==reading) return;
    if(page===serial) clearSelection();
    ctx.saving=true;
    tools(ctx);
    try { await refresh(ctx); }
    finally { ctx.saving=false; tools(ctx); }
    // 保存期间用户可能已经关掉弹层、切换文章或在另一台设备上修改笔记。
    if(ctx!==reading || page!==serial || !panel.open) return;
    const n=ctx.state?.notes.find(item=>noteId ? item.id===noteId : item.highlight_id===highlightId);
    if(ctx.failure || !n || !ctx.publicEnabled || (n.visibility && n.visibility!=="private")) {
      close();
      return toast(ctx.failure?"笔记已保存，点击划线重新同步":"笔记已保存");
    }
    const h=ctx.state.highlights.find(item=>item.id===n.highlight_id);
    const selection=h?.quote && excerpt(h.quote,h.color);
    if(!organization(ctx.sources)) {
      show("笔记已保存",selection,copy(n.body),visibilityAction(n,ctx.sources),action("仅自己可见",close,"selected"));
      return;
    }
    show("笔记已保存",selection,copy(n.body),
      el("div","k-ask",el("h3",null,"要公开这条笔记吗？"),
        meta(h ? "公开后，企业内能阅读本文的同事会在这段文字下看到灰色下划线，点开能看到你的昵称、时间和笔记内容。"
          : "公开后，企业内能阅读本文的同事会在文章评论里看到你的昵称、时间和笔记内容。"),
        box(action("仅自己可见",close,"selected"),action("公开给同事",()=>changeVisibility(n),"primary"))),
      meta("现在是仅自己可见。之后可以在笔记里随时修改。"));
    refreshPanel=()=>{
      const current=ctx.state.notes.find(item=>item.id===n.id);
      if(!ctx.publicEnabled || current?.revision!==n.revision || current.visibility!==n.visibility) close();
    };
  }
  function confirmSelection(ctx,segments,withNote) {
    const old=reselect, token=uuid();
    const quote=segments.map(s=>s.selected_text).join("\n");
    const input=el("textarea","k-input");
    input.placeholder="写下你的想法";
    input.maxLength=10000;
    input.rows=5;
    const save=async()=>{
      if(ctx!==reading) return;
      if(withNote && !input.value.trim()) {input.focus(); return;}
      const page=serial;
      const payload={operation_id:token,version:ctx.article.version,segments};
      if(old) await api("highlights/"+old.id+"/anchors","POST",{...payload,reason:old.status==="resolved"?"edit":"relink"},old.revision);
      else {
        const h=await api("articles/"+ctx.article.id+"/highlights","POST",{...payload,color:paletteChoice,note:withNote ? input.value : null});
        if(withNote) return savedNote(ctx,page,null,h.id);
      }
      await finish(ctx,old?"已重新关联，原笔记已保留":"已保存到我的划线");
    };
    if(!withNote && !old) return save();
    picker.hidden=true;
    show(old?"确认重新关联":"写笔记",old && meta("原选文"),old && excerpt(old.quote || "原文已不可读"),
      old && meta("新选文 · 第 "+ctx.article.version+" 版"),excerpt(quote),
      !old && paletteSelect(paletteChoice,key=>{paletteChoice=key;}),withNote && input,
      box(action("取消",()=>{close();clearSelection();}),action(old?"确认关联":"保存笔记",save,"primary")));
    if(withNote) input.focus();
  }
  let timer;
  function selecting() {
    const ctx=reading;
    if (!ctx || !ctx.state || ctx.failure || panel.open) return;
    if(window.getSelection()?.isCollapsed) {
      ctx.awaitPaint?.();
      ctx.awaitPaint=null;
    }
    const segments=capture(ctx.prose,ctx.blocks);
    if(!segments.length && !reselect){picker.hidden=true; return;}
    if(!ctx.state.can_select) return;
    const tooLong=segments.length>100 || segments.reduce((n,s)=>n+Array.from(s.selected_text).length,0)>20000;
    const cancel=button("icon-btn",icon("close"),clearSelection,{"aria-label":"取消选区"});
    picker.replaceChildren();
    if (tooLong) picker.append(meta("最多选取 100 段、2 万字"),cancel);
    else if(reselect) picker.append(segments.length ?
      action("预览关联",()=>confirmSelection(ctx,segments,false),"primary") : meta("请在本篇重新选中文字"),cancel);
    else picker.append(paletteSelect(paletteChoice,key=>{paletteChoice=key;}),
      action("划线",()=>confirmSelection(ctx,segments,false),"primary"),
      action("写笔记",()=>confirmSelection(ctx,segments,true)),cancel);
    picker.hidden=false;
    const rect=segments.length ? window.getSelection().getRangeAt(0).getBoundingClientRect():null;
    picker.classList.toggle("above",!!rect && rect.bottom>window.innerHeight-120 && rect.top>175);
  }
  document.addEventListener("selectionchange",()=>{clearTimeout(timer);timer=setTimeout(selecting,100);});
  picker.addEventListener("mousedown",e=>e.preventDefault());
  document.addEventListener("keydown",e=>{if(e.key==="Escape" && !picker.hidden) clearSelection();});

  function markRow(h) {
    const ctx=reading;
    const count=ctx?.state.notes.filter(n=>n.highlight_id===h.id).length;
    const row=el("div","k-record");
    row.dataset.color=h.color;
    row.dataset.highlight=h.id;
    const line=missing[h.status] || (palette[h.color]+"划线"+(count?" · "+count+" 条笔记":""));
    const jumpBtn=action([meta(line),excerpt(h.quote || "选文不可用")],()=>goToMark(h),"k-link");
    row.append(jumpBtn,action(h.status==="resolved"?"编辑":"查看",()=>details(h)));
    return row;
  }
  function peerRow(n,list=false,showQuote=list) {
    const ctx=reading;
    const byline=el("div","c-by",el("i","c-initial",Array.from(n.author)[0]),el("b",null,n.author),
      el("time",null,peerDate.format(new Date(n.created_at))+(n.edited_at?" · 已编辑":"")));
    const content=[byline,showQuote && n.quote && excerpt(n.quote,"public"),
      list && n.status!=="resolved" && meta(n.status==="none"?"文章笔记":missing[n.status]),
      el("p","c-text",n.body)].filter(Boolean);
    const canJump=list && n.status==="resolved";
    const locate=()=>goToMark(n);
    return el("div","k-peer",...(canJump?[action(content,locate,"k-link")]:content),
      box(canJump && action("定位原文",locate),globalThis.community?.reply && action("回复",()=>{
        close();
        return community.reply(ctx.article,n);
      })));
  }
  function discussionLink(ctx) {
    return globalThis.community?.article && action("在文章评论里查看讨论",()=>{
      close();
      return community.article(ctx.article);
    });
  }
  function peerPanel(ids,peerIds) {
    const ctx=reading;
    const mine=ctx.state.highlights.filter(h=>ids.includes(h.id));
    const peers=ctx.peers.filter(n=>peerIds.includes(n.id));
    if(!peers.length) {
      if(mine.length===1) return details(mine[0]);
      if(mine.length) return show("重叠划线",...mine.map(markRow));
      return close();
    }
    const title="同事的笔记 · "+peers.length;
    const shared=peers.every(n=>n.quote===peers[0].quote);
    const nodes=[];
    if(shared) nodes.push(excerpt(peers[0].quote,mine[0]?.color || "public"));
    const back=()=>peerPanel(ids,peerIds);
    if(mine.length) {
      nodes.push(el("h3",null,"我的笔记"));
      for(const h of mine) {
        const notes=ctx.state.notes.filter(n=>n.highlight_id===h.id);
        nodes.push(box(meta(palette[h.color]+"划线 · "+notes.length+" 条笔记"),action("编辑划线",()=>details(h))));
        if(!notes.length) nodes.push(action("＋ 添加笔记",()=>noteEditor(null,h)));
        for(const n of notes) nodes.push(noteRow(n,back));
      }
      nodes.push(el("h3",null,title));
    }
    show(mine.length?"这段文字":title,...nodes,...peers.map(n=>peerRow(n,false,!shared)),
      meta("只显示同事公开的笔记。"),discussionLink(ctx));
    refreshPanel=back;
  }
  function articlePanel(tab="highlights") {
    const ctx=reading;
    if (!ctx?.state || ctx.failure) {
      show("本篇划线",meta("个人记录暂时无法读取，正文仍可阅读。"),
        action("重新加载",async()=>{await refresh(ctx); if(ctx===reading) articlePanel(tab);},"primary"));
      return;
    }
    const data=ctx.state;
    const sections=[["highlights","划线",data.highlights],["notes","笔记",data.notes]];
    if(ctx.publicEnabled) sections.push(["peers","同事",ctx.peers]);
    else if(tab==="peers") tab="notes";
    const tabs=el("div","k-tabs",...sections.map(([key,title,items])=>{
      const btn=action(title+" "+items.length,()=>articlePanel(key),key===tab?"selected":"");
      btn.setAttribute("aria-pressed",String(key===tab));
      return btn;
    }));
    const nodes=[];
    if (data.latest!==data.version) nodes.push(action("正在阅读第 "+data.version+" 版 · 打开最新版本",()=>{
      close(); location.hash=articleRoute(ctx.article.id);
    }));
    if(tab==="notes"){
      nodes.push(action("＋ 写文章笔记",()=>noteEditor(),"primary"));
      for(const note of data.notes) nodes.push(noteRow(note));
    }else if(tab==="peers"){
      if(!ctx.peers.length) nodes.push(meta("还没有同事公开笔记。"));
      for(const n of ctx.peers) nodes.push(peerRow(n,true));
      nodes.push(discussionLink(ctx));
    }else{
      const sorted=[...data.highlights].sort((a,b)=>{
        const pos=h=>h.ranges[0] || {paragraph_id:"p0",start:0};
        return Number(pos(a).paragraph_id.slice(1))-Number(pos(b).paragraph_id.slice(1)) || pos(a).start-pos(b).start;
      });
      const problems=sorted.filter(h=>h.status!=="resolved");
      if(problems.length) nodes.push(el("h3",null,"待重新关联 · "+problems.length),...problems.map(markRow));
      if(!sorted.length) nodes.push(meta(data.can_select ? "在正文上长按或拖选文字，即可划线并写下笔记。" : "这篇文章没有可选正文，仍可收藏或写文章笔记。"));
      nodes.push(...sorted.filter(h=>h.status==="resolved").map(markRow));
    }
    show("本篇记录",tabs,...nodes);
    refreshPanel=()=>articlePanel(tab);
  }
  function shareOption(ctx,h,notes) {
    if(!globalThis.community?.share || h.status!=="resolved") return null;
    if(!ctx.sources) return meta("暂时无法读取来源权限，请稍后重试。");
    if(!ctx.sources.some(s=>s.max_excerpt>0)) {
      const message=ctx.publicEnabled && organization(ctx.sources)
        ? "该来源尚未开放文字摘录，选文不能发到企业广场。笔记不受影响，可以照常保存，也可以公开给能阅读本文的同事。"
        : "该来源尚未开放文字摘录，选文不能发到企业广场。笔记不受影响，可以照常保存。";
      return el("div","k-hint",el("b",null,"暂不能分享到企业广场"),el("br"),message);
    }
    const share=body=>{
      close();
      panel.replaceChildren();
      return community.share(ctx.article,h,body);
    };
    return action("分享到企业广场",()=>{
      if(notes.length<=1) return share(notes[0]?.body || "");
      show("选择要带入正文的笔记",excerpt(h.quote,h.color),
        ...notes.map(n=>action(copy(n.body),()=>share(n.body),"k-link")),
        box(action("取消",()=>details(h)),action("只分享选文",()=>share(""))));
    },"selected");
  }
  function details(h) {
    const ctx=reading;
    let color=h.color;
    const notes=ctx.state.notes.filter(n=>n.highlight_id===h.id);
    const start=()=>{
      close(); window.getSelection()?.removeAllRanges();
      reselect=h; selecting();
    };
    const back=()=>{
      const current=ctx.state.highlights.find(item=>item.id===h.id);
      if(current) details(current);
      else close();
    };
    show(missing[h.status] || "我的划线",
      meta(h.original_version===h.version ? "保存于文章第 "+h.version+" 版" :
        "首次保存于第 "+h.original_version+" 版 · 已关联第 "+h.version+" 版"),
      excerpt(h.quote || "该版本选文已无法读取",h.color),
      box(h.status==="resolved" && action("回到原文",()=>goToMark(h)),
        h.version!==ctx.article.version && h.quote && action("对照旧版",()=>{
          close();location.hash=articleRoute(ctx.article.id)+"/v/"+h.version;
        }),
        ctx.state.can_select && action(h.status==="resolved"?"调整范围":"重新关联",start,"selected")),
      shareOption(ctx,h,notes),
      el("h3",null,"划线颜色"),
      box(paletteSelect(color,c=>{color=c;}),action("保存颜色",async()=>{
        await api("highlights/"+h.id,"PATCH",{color},h.revision);
        await finish(ctx,"已更新颜色");
      },"primary")),
      box(el("h3",null,"笔记"),action("＋ 添加笔记",()=>noteEditor(null,h))),
      ...notes.map(n=>noteRow(n,back)),
      action("删除划线",()=>{
        const erase=async mode=>{
          await api("highlights/"+h.id+"?notes="+mode,"DELETE",null,h.revision);
          await finish(ctx,notes.length && mode==="detach"?"已保留为文章笔记":"已删除划线");
        };
        show("删除这条划线？",excerpt(h.quote),meta(notes.length?"默认保留附带的 "+notes.length+" 条笔记。":"其他重叠划线不会受到影响。"),
          notes.some(n=>n.visibility==="public") && meta("保留笔记后，已公开的笔记仍在文章评论中。一起删除后，同事也看不到。"),
          box(action("取消",()=>details(h)),action(notes.length?"删除并保留笔记":"确认删除",()=>erase("detach"),"primary")),
          notes.length>0 && action("同时删除这些笔记",()=>erase("delete"),"danger"));
      },"danger"));
    refreshPanel=()=>{ if(color===h.color) back(); };
  }
  function noteRow(n,back=()=>articlePanel("notes")){
    const ctx=reading;
    const h=ctx.state.highlights.find(i=>i.id===n.highlight_id);
    return el("div","k-note",el("p","k-meta",h?"划线笔记":"文章笔记",ctx.publicEnabled && tag(n.visibility)),copy(n.body),
      box(h && action("定位划线",()=>goToMark(h)),
        ctx.publicEnabled && visibilityAction(n,ctx.sources,back),
        action("编辑笔记",()=>noteEditor(n,h,back))));
  }
  function noteEditor(n=null,h=null,back=null) {
    const ctx=reading,token=uuid();
    const input=el("textarea","k-input");
    input.rows=7; input.maxLength=10000; input.value=n?.body || "";
    input.placeholder="写下你的想法";
    const published=n?.visibility==="public";
    const save=action("保存笔记",async()=>{
      const body=input.value.trim();
      if(!body){ input.focus();return; }
      const page=serial;
      if(!n) {
        const created=await api("notes","POST",{content_id:ctx.article.id,content_version:ctx.article.version,
          highlight_id:h?.id || null,body,operation_id:token});
        return savedNote(ctx,page,created.id);
      }
      await api("notes/"+n.id,"PATCH",{body},n.revision);
      if(page===serial) await finish(ctx,"已保存笔记",back || (()=>articlePanel("notes")));
      else sync();
    },"primary");
    show(n?"编辑笔记":"写笔记",h?.quote && excerpt(h.quote,h.color),
      published && meta("已公开 · 修改后同事看到的内容会同步更新"),input,
      box(action("取消",back || close),save),n && action("删除笔记",()=>{
        show("确认删除笔记？",copy(n.body),published && meta("这条笔记已公开，删除后同事也看不到。"),
          box(action("取消",()=>noteEditor(n,h,back)),action("确认删除",async()=>{
          await api("notes/"+n.id,"DELETE",null,n.revision);
          await finish(ctx,"已删除笔记",back || (()=>articlePanel("notes")));
        },"danger")));
      },"danger"));
    input.focus();
  }
  function folderEditor(folder,back) {
    const ctx=reading,token=uuid();
    const input=el("input","k-input");
    input.placeholder="收藏夹名称"; input.maxLength=48;input.value=folder?.name || "";
    const order=el("input","k-input");
    order.type="number";order.min=0;order.max=100000;order.value=folder?.sort_order||0;
    const save=action("保存收藏夹",async()=>{
      const name=input.value.trim();
      if(!name){ input.focus();return; }
      const sort_order=Number(order.value);
      const out=folder ? await api("folders/"+folder.id,"PATCH",{name,sort_order},folder.revision)
        :await api("folders","POST",{name,sort_order,operation_id:token});
      if(reading===ctx) return back(out.id);
    },"primary");
    show(folder?"编辑收藏夹":"新建收藏夹",input,el("label","k-meta","排序数字，较小的在前",order),
      box(save,action("返回",()=>back())),folder && action("删除收藏夹",()=>{
        show("删除「"+folder.name+"」？",meta("其中的文章会保留在未分类。"),
          box(action("返回",()=>folderEditor(folder,back)),action("确认删除",async()=>{
            await api("folders/"+folder.id,"DELETE",null,folder.revision);
            await finish(ctx,"已移至未分类",()=>back());
          },"danger")));
      },"danger"));
    input.focus();
  }
  async function bookmarkEditor(cid,savedBookmark,back=null,selected=undefined) {
    const ctx=reading;
    const page=serial;
    const folders=(await api("folders")).items;
    if(page!==serial || ctx!==reading) return;
    let folder=selected ?? savedBookmark?.folder_id ?? null;
    const list=el("div","k-folders");
    for(const item of [{id:null,name:"未分类"},...folders]){
      const b=action(item.name,()=>{
        folder=item.id;
        for(const entry of list.children) entry.setAttribute("aria-pressed",String(entry===b));
      });
      b.setAttribute("aria-pressed",String(item.id===folder));
      list.append(b);
    }
    show(savedBookmark?"管理收藏":"收藏文章",list,action("＋ 新建收藏夹",()=>folderEditor(null,id=>bookmarkEditor(cid,savedBookmark,back,id))),
      box(action(savedBookmark?"保存位置":"确认收藏",async()=>{
        await api("bookmarks/"+cid,"PUT",{folder_id:folder},savedBookmark?.revision);
        await finish(ctx,"收藏已保存",back);
      },"primary"),savedBookmark && action("取消收藏",async()=>{
        await api("bookmarks/"+cid,"DELETE",null,savedBookmark.revision);
        await finish(ctx,"已取消收藏",back);
      },"danger")));
  }
  function libraryEntry(){
    return el("section","me-group k-library",el("h3",null,"个人知识库"),
      ...Object.keys(kinds).map(key=>button("me-row",[el("span",null,kinds[key]),icon("chevronRight")],()=>library(key))),
      ...(globalThis.community?.libraryEntry?.() || []));
  }
  async function library(kind,folder="") {
    const body=el("div","k-results");
    const page=show(kinds[kind],body);
    const back=()=>library(kind,folder);
    const openItem=r=>{
      close();
      pending=kind==="bookmarks"?null:r;
      location.hash=articleRoute(r.content_id);
    };
    try {
      const folders=(await api("folders")).items;
      if(page!==serial) return;
      if(kind==="folders") {
        body.append(action("＋ 新建收藏夹",()=>folderEditor(null,back),"primary"));
        for(const f of folders) body.append(el("div","k-record",action(f.name,()=>library("bookmarks",f.id),"k-link"),
          action("编辑",()=>folderEditor(f,back))));
        body.append(action("未分类",()=>library("bookmarks","none")));
        return;
      }
      if(kind==="bookmarks"){
        const select=el("select","k-input");
        select.setAttribute("aria-label","选择收藏夹");
        select.add(new Option("全部收藏","")); select.add(new Option("未分类","none"));
        for(const f of folders) select.add(new Option(f.name,f.id));
        select.value=folder;
        select.onchange=()=>library(kind,select.value);
        body.append(select,action("管理收藏夹",()=>library("folders")));
      }
      const filter=el("input","k-input");
      filter.type="search";
      filter.placeholder=kind==="notes"?"搜索笔记、标题或作者":kind==="bookmarks"?"搜索标题或作者":"搜索选文、标题或作者";
      const results=el("section");
      const hint=meta("正在读取…");
      body.append(filter,hint,results);
      let records=[];
      const sources=new Map();
      function libraryNote(r,title,info) {
        // 旧服务的列表没有 visibility。来源许可按文章去重，搜索时不重复请求。
        const enabled=!!r.visibility && publicAvailable!==false;
        const controls=box(action("编辑笔记",()=>noteEditor(r,null,back)));
        if(enabled && r.visibility==="public") controls.prepend(visibilityAction(r,null,back));
        if(enabled && r.visibility==="private") {
          if(!sources.has(r.content_id)) sources.set(r.content_id,permissions({id:r.content_id}));
          sources.get(r.content_id).then(items=>{
            if(page===serial && controls.isConnected) controls.prepend(visibilityAction(r,items,back));
          });
        }
        return el("div","k-note",action([title,copy(r.body),
          el("p","k-meta",info || (r.highlight_id?"划线笔记":"文章笔记"),enabled && tag(r.visibility))],
          ()=>openItem(r),"k-link"),controls);
      }
      function render(){
        const query=filter.value.trim().toLowerCase();
        const list=records.filter(r=>[r.title,r.quote,r.body,r.author].some(value=>value?.toLowerCase().includes(query)));
        hint.textContent=list.length?list.length+" 条"+(kind==="notes"?"":" · 仅自己可见"):query?"没有找到匹配内容":"还没有记录";
        results.replaceChildren(...list.map(r=>{
          const title=el("strong",null,r.title || r.author || "未命名文章");
          const info=missing[r.status] || (kind==="bookmarks" ? folders.find(f=>f.id===r.folder_id)?.name || "未分类" : r.author);
          if(kind==="notes") return libraryNote(r,title,info);
          const record=el("div","k-record",
            action([title,r.quote && excerpt(r.quote),r.body && copy(r.body),info && meta(info)].filter(Boolean),()=>openItem(r),"k-link"),
            kind==="bookmarks" && action("管理",()=>bookmarkEditor(r.content_id,r,back)));
          if(r.color) record.dataset.color=r.color;
          return record;
        }));
      }
      filter.oninput=render;
      let cursor=null;
      do {
        const params=new URLSearchParams({limit:"30"});
        if (cursor) params.set("cursor",cursor);
        if(folder) params.set(folder==="none"?"unfiled":"folder_id",folder==="none"?"true":folder);
        const batch=await api(kind+"?"+params);
        if(page!==serial)return;
        records.push(...batch.items);
        cursor=batch.next_cursor;
        render();
      } while(cursor);
    }catch(error){
      if(page===serial) body.replaceChildren(meta(messages[error.status] || "个人知识库暂时无法读取"),action("重试",back));
    }
  }
  return {toolbar,open,prepare,libraryEntry,sync};
}
