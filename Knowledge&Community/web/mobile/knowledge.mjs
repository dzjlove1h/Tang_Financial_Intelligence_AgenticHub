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
const excerpt = text => el("blockquote","k-quote",text);
const messages = {401:"会话已结束，请重新登录",403:"当前没有保存权限",404:"文章或记录已不可用",
  409:"收藏夹重名或记录已变化，请重新核对",412:"另一台设备已修改这条记录。请保留草稿，重新打开后再编辑",
  413:"内容过长，请缩短选区或笔记",422:"选区与原文不一致或输入不符合要求，请重新选择"};
async function api(path, method="GET", payload, revision) {
  const headers = {};
  if (payload) headers["Content-Type"]="application/json";
  if (revision != null) headers["If-Match"]='"'+revision+'"';
  const res=await fetch("/v1/knowledge/"+path,{method,headers,priority:"high",body:payload ? JSON.stringify(payload) : undefined});
  if (!res.ok) throw Object.assign(new Error(messages[res.status] || "暂时无法连接个人知识库，请重试"),{status:res.status});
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
  let saved, marks;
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
  const close=()=>{ if(panel.open) panel.close(); serial++; reselect=null; };
  panel.addEventListener("cancel",()=>{serial++; clearSelection();});
  panel.addEventListener("click",event=>{
    if(event.target!==panel) return;
    const r=panel.getBoundingClientRect();
    if(event.clientY<r.top || event.clientX<r.left || event.clientX>r.right) close();
  });
  function show(title,...nodes) {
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
  function prepare(article) {
    const result=api("articles/"+article.id+"/state?version="+article.version);
    result.catch(()=>{}); // 如果正文渲染已取消，不留下未处理的拒绝。
    return result;
  }
  async function refresh(ctx,initial=null) {
    if (!ctx || ctx.signal.aborted) return;
    const seq=++ctx.sequence;
    try {
      const data=await (initial || prepare(ctx.article));
      if (ctx!==reading || ctx.signal.aborted || seq!==ctx.sequence) return;
      ctx.state=data;
      ctx.failure=null;
      tools(ctx);
      const redraw=() => {
        if(ctx!==reading || seq!==ctx.sequence) return;
        if (!window.getSelection()?.isCollapsed && ctx.prose?.contains(window.getSelection().anchorNode)) {
          ctx.awaitPaint=redraw;
          return;
        }
        paint(ctx.prose,ctx.blocks,data.highlights);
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
    if(after) after();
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
      const ids=event.target.closest("[data-marks]")?.dataset.marks.split(" ");
      if(!ids) return;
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
    if (!document.hidden && reading && !panel.open && picker.hidden) void refresh(reading);
  }
  window.addEventListener("focus",sync);
  document.addEventListener("visibilitychange",sync);
  function clearSelection() {
    picker.hidden=true;
    reselect=null;
    window.getSelection()?.removeAllRanges();
  }
  function confirmSelection(ctx,segments,withNote) {
    const old=reselect, token=uuid();
    const quote=segments.map(s=>s.selected_text).join("\n");
    const input=el("textarea","k-input");
    input.placeholder="写下自己的思考，仅自己可见";
    input.maxLength=10000;
    input.rows=5;
    const save=async()=>{
      if(ctx!==reading) return;
      if(withNote && !input.value.trim()) {input.focus(); return;}
      const payload={operation_id:token,version:ctx.article.version,segments};
      if(old) await api("highlights/"+old.id+"/anchors","POST",{...payload,reason:old.status==="resolved"?"edit":"relink"},old.revision);
      else await api("articles/"+ctx.article.id+"/highlights","POST",{...payload,color:paletteChoice,note:withNote ? input.value : null});
      await finish(ctx,old?"已重新关联，原笔记已保留":"已保存到我的划线");
    };
    if(!withNote && !old) return save();
    picker.hidden=true;
    show(old?"确认重新关联":"写划线笔记",old && meta("原选文"),old && excerpt(old.quote || "原文已不可读"),
      old && meta("新选文 · 第 "+ctx.article.version+" 版"),excerpt(quote),
      !old && paletteSelect(paletteChoice,key=>{paletteChoice=key;}),withNote && input,
      box(action("取消",()=>{close();clearSelection();}),action(old?"确认关联":"保存划线与笔记",save,"primary")));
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
      action("写笔记",()=>confirmSelection(ctx,segments,true)),
      ...(globalThis.community ? [action("写见解",()=>{
        clearSelection();
        community.selection(ctx.article,segments);
      })] : []),cancel);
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
  function articlePanel(tab="highlights") {
    const ctx=reading;
    if (!ctx?.state || ctx.failure) {
      show("本篇划线",meta("个人记录暂时无法读取，正文仍可阅读。"),
        action("重新加载",async()=>{await refresh(ctx); if(ctx===reading) articlePanel(tab);},"primary"));
      return;
    }
    const data=ctx.state;
    const tabs=box(...["highlights","notes"].map(key=>action((key==="highlights"?"划线 ":"笔记 ")+data[key].length,
      ()=>articlePanel(key),key===tab?"selected":"")));
    const nodes=[];
    if (data.latest!==data.version) nodes.push(action("正在阅读第 "+data.version+" 版 · 打开最新版本",()=>{
      close(); location.hash=articleRoute(ctx.article.id);
    }));
    if(tab==="notes"){
      nodes.push(action("＋ 写文章笔记",()=>noteEditor(),"primary"));
      for(const note of data.notes) nodes.push(noteRow(note));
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
  }
  function details(h) {
    const ctx=reading;
    let color=h.color;
    const notes=ctx.state.notes.filter(n=>n.highlight_id===h.id);
    const start=()=>{
      close(); window.getSelection()?.removeAllRanges();
      reselect=h; selecting();
    };
    show(missing[h.status] || "私人划线",
      meta(h.original_version===h.version ? "保存于文章第 "+h.version+" 版" :
        "首次保存于第 "+h.original_version+" 版 · 已关联第 "+h.version+" 版"),
      excerpt(h.quote || "该版本选文已无法读取"),
      box(h.status==="resolved" && action("回到原文",()=>goToMark(h)),
        h.version!==ctx.article.version && h.quote && action("对照旧版",()=>{
          close();location.hash=articleRoute(ctx.article.id)+"/v/"+h.version;
        }),
        ctx.state.can_select && action(h.status==="resolved"?"调整范围":"重新关联",start,"selected")),
      globalThis.community && h.status==="resolved" && action("分享到观点广场",()=>{
        close();
        panel.replaceChildren();
        community.share(ctx.article,{id:h.id,revision:h.revision,version:h.version});
      },"selected"),
      el("h3",null,"划线颜色"),
      box(paletteSelect(color,c=>{color=c;}),action("保存颜色",async()=>{
        await api("highlights/"+h.id,"PATCH",{color},h.revision);
        await finish(ctx,"已更新颜色");
      },"primary")),
      box(el("h3",null,"私人笔记"),action("＋ 添加笔记",()=>noteEditor(null,h))),
      ...notes.map(noteRow),
      action("删除划线",()=>{
        const erase=async mode=>{
          await api("highlights/"+h.id+"?notes="+mode,"DELETE",null,h.revision);
          await finish(ctx,notes.length && mode==="detach"?"已保留为文章笔记":"已删除划线");
        };
        show("删除这条划线？",excerpt(h.quote),meta(notes.length?"默认保留附带的 "+notes.length+" 条私人笔记。":"其他重叠划线不会受到影响。"),
          box(action("取消",()=>details(h)),action(notes.length?"删除并保留笔记":"确认删除",()=>erase("detach"),"primary")),
          notes.length>0 && action("同时删除这些笔记",()=>erase("delete"),"danger"));
      },"danger"));
  }
  function noteRow(n){
    const h=reading.state.highlights.find(i=>i.id===n.highlight_id);
    return el("div","k-note",meta(h?"划线笔记":"文章笔记"),copy(n.body),
      box(h && action("定位划线",()=>goToMark(h)),action("编辑笔记",()=>noteEditor(n,h))));
  }
  function noteEditor(n=null,h=null,back=null) {
    const ctx=reading,token=uuid();
    const input=el("textarea","k-input");
    input.rows=7; input.maxLength=10000; input.value=n?.body || "";
    input.placeholder="写下自己的思考，仅自己可见";
    const save=action("保存笔记",async()=>{
      const body=input.value.trim();
      if(!body){ input.focus();return; }
      if(n) await api("notes/"+n.id,"PATCH",{body},n.revision);
      else await api("notes","POST",{content_id:ctx.article.id,content_version:ctx.article.version,
        highlight_id:h?.id || null,body,operation_id:token});
      await finish(ctx,"已保存私人笔记",back || (()=>articlePanel("notes")));
    },"primary");
    show(n?"编辑笔记":h?"添加划线笔记":"写文章笔记",h?.quote && excerpt(h.quote),input,
      box(save,n && action("删除笔记",()=>{
        show("确认删除笔记？",copy(n.body),box(action("取消",()=>noteEditor(n,h,back)),action("确认删除",async()=>{
          await api("notes/"+n.id,"DELETE",null,n.revision);
          await finish(ctx,"已删除笔记",back || (()=>articlePanel("notes")));
        },"danger")));
      },"danger")));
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
      function render(){
        const query=filter.value.trim().toLowerCase();
        const list=records.filter(r=>[r.title,r.quote,r.body,r.author].some(value=>value?.toLowerCase().includes(query)));
        hint.textContent=list.length?list.length+" 条 · 仅自己可见":query?"没有找到匹配内容":"还没有记录";
        results.replaceChildren(...list.map(r=>{
          const title=el("strong",null,r.title || r.author || "未命名文章");
          const info=missing[r.status] || (kind==="bookmarks" ? folders.find(f=>f.id===r.folder_id)?.name || "未分类" : r.author);
          const record=el("div","k-record",
            action([title,r.quote && excerpt(r.quote),r.body && copy(r.body),info && meta(info)].filter(Boolean),()=>openItem(r),"k-link"),
            kind==="notes" && action("编辑",()=>noteEditor(r,null,back)),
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
  return {toolbar,open,prepare,libraryEntry};
}
