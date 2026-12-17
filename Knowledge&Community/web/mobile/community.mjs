// 成员广场只使用同源企业会话。所有外部文本都按文本节点渲染。
import { button, el, icon, toast } from "./ui.mjs";
import {createActivity} from "./activity.mjs";
import {createGroups} from "./groups.mjs";

const BASE = "/v1/community/";
const messages = {401:"请重新登录",403:"当前没有操作权限，或来源许可已变更",404:"内容已撤回或当前不可见",
  409:"内容或许可已变化，请刷新后再试",412:"另一端已修改记录，请重新打开",413:"图片或文字过长",
  422:"请核对文章版本、选区和文字长度",428:"请先确认将公开的内容"};
const kinds = {original:"原创观点",quote_article:"转发文章",quote_highlight:"分享划线",quote_post:"引用观点",selection_comment:"笔记",selection:"笔记",note:"笔记"};
const row = (...items) => el("div","c-actions",...items);
const hint = value => el("p","c-hint",value);
const text = value => el("p","c-text",value);
const date = value => new Date(value).toLocaleString("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false});
const key = () => crypto.randomUUID();

async function api(path, body, method, headers={},keepalive=false) {
  const response = await fetch(path.startsWith("/") ? path : BASE+path,{
    method:method || (body ? "POST":"GET"),
    headers:body ? {"Content-Type":"application/json",...headers} : headers, body:body ? JSON.stringify(body) : undefined,keepalive,
  });
  if (!response.ok) throw Object.assign(new Error(messages[response.status] || "暂时无法读取，请稍后重试"),{status:response.status});
  return response.status===204 ? null : response.json();
}

// 游标在用户明确要求更多时推进。刷新时重新读取已展开的页数。
async function list(path, pages=1) {
  const items=[];
  let cursor;
  do {
    const extra=cursor ? (path.includes("?") ? "&":"?")+"cursor="+cursor : "";
    const result=await api(path+extra);
    items.push(...result.items);
    cursor=result.next_cursor;
  } while(cursor && --pages>0);
  return {items,more:!!cursor};
}

function imageData(file) {
  if (file.size>1200000) throw new Error("图片请控制在 1.2 MB 以内");
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.split(",")[1]);
    reader.onerror=()=>reject(new Error("图片读取失败"));
    reader.readAsDataURL(file);
  });
}

export function createCommunity(member) {
  const admin=member.role==="admin";
  const dialog=el("dialog","c-panel");
  dialog.setAttribute("aria-labelledby","c-heading");
  document.body.append(dialog);
  let page=0, refreshPage=null, feedRoot=null, feedTabs=null, tab="posts", feedEpoch=0, depth=1;
  const active=()=>location.hash==="#/plaza" && feedRoot;
  const showError=error=>{
    const message=error instanceof TypeError ? "网络连接失败，请稍后重试" : error.message;
    const outlet=dialog.querySelector(".c-error");
    if (dialog.open && outlet) outlet.textContent=message;
    else toast(message);
  };
  const act=(label,fn,cls="")=>button("c-btn "+cls,label,async event=>{
    const control=event.currentTarget;
    if (control.disabled) return;
    control.disabled=true;
    const last=page;
    try { await fn(); } catch(error) { if(last===page) showError(error); }
    finally { control.disabled=false; }
  });
  function close() {
    page++;
    refreshPage=null;
    if(dialog.open) dialog.close();
    dialog.replaceChildren();
  }
  dialog.addEventListener("cancel",event=>{event.preventDefault();close();});
  window.addEventListener("hashchange",()=>{close(); if(!active()) {feedEpoch++;feedRoot?.replaceChildren();}});
  function show(title,...children) {
    page++;
    refreshPage=null;
    const heading=el("h2",null,title);
    heading.id="c-heading";
    const status=el("p","c-error");
    status.setAttribute("role","alert");
    dialog.replaceChildren(el("div","k-head",heading,button("icon-btn",icon("close"),close,{"aria-label":"关闭讨论"})),
        el("div","k-body c-body",...children,status));
    if(!dialog.open) dialog.showModal();
    dialog.scrollTop=0;
    return page;
  }
  async function load(title,task,render,refresh=false) {
    const scroll=dialog.scrollTop;
    const stamp=refresh ? page : show(title,hint("正在读取…"));
    try {
      const result=await task();
      if(stamp!==page) return;
      render(result);
      if(refresh) dialog.scrollTop=scroll;
    } catch(error) {
      if(stamp===page) show(title,hint(error.message),act("重试",()=>load(title,task,render)));
    }
  }
  function openArticle(id,version) {
    close();
    location.hash="#/a/"+id+(version ? "/v/"+version : "");
  }
  function citation(card,preview=false) {
    if(!card) return null;
    if(card.state==="unavailable") return el("div","c-unavailable","引用已失效");
    const post=card.kind==="post";
    const box=el("div","c-cite",
      el("div","c-source",post ? card.author+" 的观点" : [card.author,"第 "+card.version+" 版"].filter(Boolean).join(" · ")),
      !post && el("strong",null,card.title || "未命名文章"),
      (card.body || card.quoted_text) && el("blockquote",null,card.body || card.quoted_text));
    if(!preview) {
      if(post) box.append(act("查看原观点",()=>detail(card.post_id)));
      else if(card.can_read && card.content_id) box.append(row(
        act("查看发布时原文",()=>openArticle(card.content_id,card.version)),
        act("读最新版",()=>openArticle(card.content_id)),
        globalThis.follows && act("关注作者",()=>globalThis.follows.fromContent(card.content_id))));
      else box.append(hint("仅可查看获准引文"));
    }
    return box;
  }
  function byline(item,context) {
    return el("div","c-by",el("i","c-initial",Array.from(item.author)[0]),
      el("b",null,item.author),context && el("small",null,context),el("time",null,date(item.created_at)+(item.edited_at?" · 已编辑":"")));
  }
  const badge=item=>item.group_id ? el("span","g-badge","仅群组 · "+groups.label(item.group_id)) : null;
  function actions(item,type,back) {
    if(!item.mine && !admin) return null;
    const menu=el("details","c-more",el("summary",null,"管理"));
    const choose=(task,label,info)=>{
      const url=type+"/"+item.id+(task==="delete" ? "" : "/"+task);
      const confirm=act(label,async()=>{
        await api(url,null,["delete","citation"].includes(task)?"DELETE":"POST");
        if(item.kind==="note") globalThis.privateReader?.sync?.();
        if(type==="posts" && task!=="citation") close();
        else await back();
        if(active()) await refreshFeed();
        toast("操作已完成");
      },"danger");
      show(label+"？",hint(info),row(act("取消",back),confirm));
    };
    if(item.mine) {
      if(item.citation?.state==="available") menu.append(act("仅撤销引用",()=>choose("citation","撤销引用","引用卡将失效。你写的公开文字和已有讨论都会保留。")));
      menu.append(act("撤回",()=>choose("withdraw","确认撤回",type==="posts"?"这条观点和讨论将不可见，引用它的卡片也会失效。":"此条评论将清空，其他人的回复会保留。")),
        act("删除",()=>choose("delete","确认删除","删除后无法恢复。私人划线和笔记不受影响。"),"danger"));
    } else if(admin) {
      menu.append(act("管理员下架",()=>choose("hide","确认下架","公开内容及附件将清除，操作留有审计记录。此操作不可恢复。"),"danger"));
    }
    return menu;
  }
  function itemCard(item,inside=false) {
    const id=item.id;
    const back=()=>detail(id);
    const body=text(item.body);
    if(!inside && ["posts","hot"].includes(tab)) {
      const parts=item.body.split(/(#[\p{L}\p{N}_]{1,40})/gu);
      if(parts.length>1) body.replaceChildren(...parts.map((part,i)=>i%2 ? button("a-topic",part,()=>search(part)) : part));
    }
    const node=el("article","c-post",byline(item,kinds[item.kind]),badge(item),body);
    node.dataset.post=id;
    if(item.has_image) {
      const img=el("img","c-image");
      img.alt="观点附图";
      img.loading="lazy";
      img.src=BASE+"posts/"+id+"/image";
      node.append(img);
    }
    const card=citation(item.citation);
    if(card) node.append(card);
    if(tab==="hot" && !inside && item.score>0) node.querySelector(".c-by").append(el("em","a-heat","热度 "+item.score));
    node.append(activity.feedback(item,"posts",back),row(!inside && act("讨论 "+item.comment_count,back),act("引用观点",()=>compose({kind:"quote_post",quoted_post_id:id},back,item)),
        actions(item,"posts",back)));
    return node;
  }
  function threadRows(data,back,own=false) {
    const names=new Map(data.items.map(r=>[r.id,r.author || "已撤回的评论"]));
    const list=el("div","c-list");
    if(!data.items.length) list.append(hint(own ? "你还没有发表过评论" : "还没有评论，欢迎写下第一条。"));
    for(const item of data.items) {
      const entry=el("article","c-comment"+(item.parent_id?" c-reply":""));
      entry.dataset.comment=item.id;
      if(item.status!=="published") entry.append(hint("此评论已移除"));
      else {
        entry.append(byline(item,kinds[item.kind] || (item.content_version ? "第 "+item.content_version+" 版" : "帖内讨论")));
        if(item.group_id) entry.append(badge(item));
        if(item.parent_id) entry.append(el("small","c-address","回复 "+(names.get(item.parent_id)||"上级评论")));
        if(item.kind==="note" && item.quote) entry.append(el("blockquote","c-parent",item.quote));
        entry.append(text(item.body));
        const card=citation(item.citation);
        if(card) entry.append(card);
        entry.append(activity.feedback(item,"comments",back),row(own ? act(item.post_id ? "查看原帖":"查看文章",()=>item.post_id ? detail(item.post_id) : openArticle(item.content_id,item.content_version))
          : act("回复",()=>commentEditor("comments/"+item.id+"/replies",back,item)),
          actions(item,"comments",back)));
      }
      list.append(entry);
    }
    return list;
  }
  async function commentEditor(path,back,parent=null,doc=null,postGroup=null) {
    const stamp=page;
    if(doc) await groups.refresh();
    if(stamp!==page) return;
    const picker=doc && groups.picker(null,null,true);
    const fixed=postGroup || parent?.group_id;
    const input=el("textarea","k-input");
    input.rows=5;
    input.maxLength=5000;
    input.placeholder=parent ? "写下回复" : "写下你的评论";
    let op=key();
    input.addEventListener("input",()=>{op=key();});
    const send=act(parent?"发表回复":"发表评论",async()=>{
      if(!input.value.trim()) return input.focus();
      const stamp=page;
      const body={body:input.value,operation_id:op};
      if(doc) {
        Object.assign(body,{kind:"text",content_id:doc.id,version:doc.version},picker.fields());
        if(body.group_id) {
          const {operation_id,...draft}=body;
          const preview=await api("publication-previews",draft);
          if(page!==stamp) return;
          return show("评论预览",el("p","c-audience","仅群组 · "+preview.group_name+" 中有本文阅读权的成员"),
            text(preview.body),row(act("取消",back),act("确认评论",async()=>{
              const current=page;
              await api(path,{...body,preview_token:preview.preview_token});
              if(current===page) await back();
            },"primary")));
        }
      }
      await api(path,body);
      if(stamp===page) await back();
      if(active()) void refreshFeed();
    },"primary");
    show(parent?"回复 "+parent.author:"写评论",
      picker?.node || hint(fixed ? "仅群组 · "+groups.label(fixed)+(parent?.content_id?" · 需原文阅读权":"") :
        parent?.content_id ? "对有权阅读这篇文章的同事公开" : "对本企业成员公开"),
      parent && el("blockquote","c-parent",parent.body),input,row(act("取消",back),send));
    input.focus();
  }
  function detail(id,pages=1,refresh=false) {
    const back=()=>detail(id,pages);
    const path="posts/"+id;
    return load("观点讨论",()=>Promise.all([api(path),list(path+"/comments",pages)]),([item,data])=>{
      show("观点讨论",itemCard(item,true),row(el("h3",null,"评论 "+item.comment_count),act("写评论",()=>commentEditor(path+"/comments",back,null,null,item.group_id),"primary")),
        threadRows(data,back),data.more && act("查看更多",()=>detail(id,pages+1)));
      refreshPage=()=>detail(id,pages,true);
    },refresh);
  }
  // 阅读页、划线详情和转发编辑器共用同一次查询，离开该文档后不保留。
  const policyCache=new WeakMap();
  function permissions(doc) {
    if(!policyCache.has(doc)) policyCache.set(doc,api("articles/"+doc.id+"/permissions").catch(error=>{
      policyCache.delete(doc);
      throw error;
    }));
    return policyCache.get(doc);
  }
  function policy(doc,source,back) {
    const check=el("input");
    check.type="checkbox";
    check.checked=source.allow_article;
    const cap=el("input","k-input");
    cap.type="number";cap.min=0;cap.max=12000;cap.value=source.max_excerpt;
    const basis=el("textarea","k-input");
    basis.rows=2;basis.maxLength=500;basis.placeholder="填写企业内部引用的授权依据";
    const save=act("确认保存许可",async()=>{
      if(!basis.value.trim() || !cap.value || !cap.checkValidity()) throw new Error("请填写有效的字数及授权依据");
      await api("/v1/sources/"+source.source_id+"/quote-permission",
        {allow_article:check.checked,max_excerpt:Number(cap.value),basis:basis.value.trim()},"PUT");
      policyCache.delete(doc);
      globalThis.privateReader?.sync?.();
      await back();
      if(active()) void refreshFeed();
    },"primary");
    show("来源引用许可",el("strong",null,source.name),
      hint("设置对该来源的全部文章生效。收紧许可将永久撤销超出范围的历史引用。"),
      el("label","c-toggle",check,"允许站内转发整篇文章"),
      el("label",null,"每次摘录上限（0–12000，0 表示关闭）",cap),basis,row(act("取消",back),save));
  }
  function article(doc,pages=1,refresh=false) {
    const back=()=>article(doc,pages);
    const path="articles/"+doc.id;
    return load("文章评论",()=>Promise.all([permissions(doc),list(path+"/comments",pages),api(path+"/reactions")]),([access,data,flags])=>{
      const enabled=access.items.some(s=>s.allow_article);
      const section=el("div","c-options",hint("第 "+doc.version+" 版 · 可选择有阅读权的同事或指定群组"),
        activity.feedback({id:doc.id,...flags},"articles",back),
        row(act("写评论",()=>commentEditor(path+"/comments",back,null,doc),"primary"),
          act("转发到广场",()=>compose({kind:"quote_article",content_id:doc.id,version:doc.version},back,doc),"outline"),
          act("相关观点",()=>related(doc,1))));
      if(!enabled) section.append(hint("来源尚未开放整篇转发。可联系管理员按来源授权。"));
      if(admin) for(const source of access.items.filter(s=>s.scope==="organization")) {
        section.append(act("引用许可 · "+source.name,()=>policy(doc,source,back)));
      }
      show("文章评论",section,threadRows(data,back),data.more && act("查看更多",()=>article(doc,pages+1)));
      refreshPage=()=>article(doc,pages,true);
    },refresh);
  }
  function related(doc,pages) {
    return load("相关观点",()=>list("articles/"+doc.id+"/related-posts",pages),data=>{
      show("相关观点",act("返回文章评论",()=>article(doc)),
        !data.items.length && hint("暂时没有引用本文的有效观点"),
        ...data.items.map(r=>itemCard(r)),data.more && act("查看更多",()=>related(doc,pages+1)));
      refreshPage=()=>related(doc,pages);
    });
  }
  async function compose(base,back,context,saved={}) {
    const kind=base.kind;
    const needsArticle=!!base.content_id;
    const title=kind==="quote_highlight"?"分享到企业广场":kinds[kind];
    const stamp=show(title,hint("核对可见范围…"));
    const options=needsArticle ? (await permissions(context).catch(error=>{
      if(stamp===page) show(title,hint(error.message),act("返回",back));
      return null;
    }))?.items : [];
    if(!options || stamp!==page) return;
    const enabled=options.filter(s=>kind==="quote_article" ? s.allow_article : s.max_excerpt>0);
    if(needsArticle && !enabled.length) {
      const message=kind==="quote_article"
        ? "该来源尚未开放整篇转发，不能转发到企业广场。可以在文章下写评论。"
        : "该来源尚未开放文字摘录，选文不能发到企业广场。你的笔记不受影响。";
      show(title,hint(message),act("知道了",close,"primary"));
      return;
    }
    let destination;
    try {
      const initial=Object.hasOwn(saved,"body") ? saved.group_id :
        (active() && !form.hidden && groups.filter.value!=="org" ? groups.filter.value : "");
      await groups.refresh();
      if(page!==stamp) return;
      destination=groups.picker(initial,kind==="quote_post" && context.group_id,false);
    } catch(error) {
      if(page===stamp) show(title,hint(error.message),act("返回",back));
      return;
    }
    const picker=el("select","k-input");
    picker.setAttribute("aria-label","引用来源");
    for(const s of enabled) picker.add(new Option(s.name+(s.scope==="personal"?" · 个人来源":"")+
      (kind==="quote_article"?"":" · 最多 "+s.max_excerpt+" 字"),s.source_id));
    if(saved.source_id) picker.value=saved.source_id;
    const input=el("textarea","k-input");
    input.rows=5;input.maxLength=5000;input.value=saved.body || "";
    input.placeholder="写下要公开的观点";
    const file=el("input","c-file");
    file.type="file";file.accept="image/jpeg,image/png,image/webp";
    const preview=act("预览发布",async()=>{
      if(!input.value.trim()) return input.focus();
      if(Array.from(input.value).length>5000) throw new Error("观点最多 5000 字，请缩短后再预览。");
      const current=page;
      const body={...base,body:input.value,...destination.fields()};
      if(needsArticle) body.source_id=picker.value;
      if(kind==="original") {
        const data=file.files[0] ? await imageData(file.files[0]) : saved.image;
        if(data) body.image=data;
      }
      if(page!==current) return;
      const shown=await api("publication-previews",body);
      if(page!==current) return;
      const op=key();
      const confirm=act("确认发布",async()=>{
        const view=page;
        const result=await api("posts",{...body,operation_id:op,preview_token:shown.preview_token});
        if(page!==view) return;
        if(active()) {query="";inputSearch.value="";groups.filter.value=body.group_id||"";tab="posts";depth=1;void refreshFeed();}
        await detail(result.id);
      },"primary");
      const img=body.image && el("img","c-image");
      if(img) {img.src="data:image/"+(body.image.startsWith("iV")?"png":body.image.startsWith("Ukl")?"webp":"jpeg")+";base64,"+body.image;img.alt="待公开附图";}
      const range=shown.group_id ? "仅群组 · "+shown.group_name : "本企业全体成员";
      show("发布预览",el("p","c-audience","可见范围 · "+range),text(shown.body),img,citation(shown.citation,true),
        hint("确认后将以你的昵称发布。预览 5 分钟内有效。"),
        row(act("返回修改",()=>compose(base,back,context,body)),confirm));
    },"primary");
    show(title,destination.node,
      kind==="quote_highlight" && hint("选文和下方正文会一起发布到企业广场。请在预览前核对正文。"),
      needsArticle && el("div","c-context",el("strong",null,context?.title || "文章"),hint("引用第 "+base.version+" 版")),
      kind==="quote_post" && el("blockquote","c-parent",context.author+" · "+context.body),
      needsArticle && picker,input,
      kind==="original" && el("label","c-file-label",saved.image?"已选择附图，可重新选择":"附一张图片（可选，最多 1.2 MB）",file),
      row(act("取消",back),preview));
    if(!needsArticle) input.focus();
  }
  function reply(doc,item) {
    return commentEditor("comments/"+item.id+"/replies",()=>article(doc),{...item,content_id:doc.id});
  }
  function share(doc,highlight,body="") {
    return compose({kind:"quote_highlight",content_id:doc.id,version:doc.version,
      highlight_id:highlight.id,highlight_revision:highlight.revision},()=>article(doc),doc,{body});
  }

  const groups=createGroups({api,admin,show,load,act,
    open:()=>{close();query="";inputSearch.value="";showTab(tab==="hot"?"hot":"posts");},
    change:lost=>{
      if(lost) {
        close();feedEpoch++;feedRoot?.replaceChildren();query="";inputSearch.value="";depth=1;
        toast("群组权限已更新，已关闭原讨论");
      }
      activity.sync();
      if(active()) void refreshFeed();
    },
  });
  const activity=createActivity({member,api,act,load,show,close,detail,threadRows,article,openArticle,refreshFeed,showTab,dialog,groups});
  const tabs=[["posts","最新"],["hot","热门"],["mine","我的发布"],["comments","我的评论"]];
  let query="";
  const inputSearch=el("input");
  inputSearch.type="search";inputSearch.placeholder="搜索观点、作者或 #话题";inputSearch.maxLength=120;
  inputSearch.setAttribute("aria-label","搜索广场");
  const form=el("form","a-search",inputSearch,button(null,"搜索",()=>search(inputSearch.value)));
  form.onsubmit=event=>{event.preventDefault();search(inputSearch.value);};
  inputSearch.addEventListener("search",()=>{if(!inputSearch.value && query) search("");});
  function search(value) {
    query=value.trim();inputSearch.value=query;inputSearch.blur();depth=1;
    window.scrollTo(0,0);void refreshFeed();
  }
  async function discover(){
    const items=[];
    let cursor,remaining=depth;
    do {
      const id=groups.filter.value;
      const scope=id==="org"?{organization_only:true}:id?{group_id:id}:{};
      const data=await api("search",{query,order:tab==="hot"?"hot":"recent",cursor,...scope});
      items.push(...data.items);
      cursor=data.next_cursor;
    } while(cursor && --remaining>0);
    return {items,more:!!cursor};
  }
  function showTab(name) {
    if(!["posts","hot"].includes(name)){query="";inputSearch.value="";}
    tab=name;depth=1;
    if(active()) {window.scrollTo(0,0);return refreshFeed();}
    location.hash="#/plaza";
  }
  async function refreshFeed() {
    if(!active()) return;
    const seq=++feedEpoch;
    for(const node of feedTabs.querySelectorAll("[data-scope]")) node.setAttribute("aria-pressed",String(node.dataset.scope===tab));
    const path=tab==="mine"?"posts?mine=true":tab;
    try {
      form.hidden=!["posts","hot"].includes(tab);
      groups.toolbar.hidden=form.hidden;
      if(!form.hidden) await groups.refresh();
      if(seq!==feedEpoch || !active()) return;
      const data=await (tab==="hot" || (tab==="posts" && (query || groups.filter.value))?discover():list(path,depth));
      if(seq!==feedEpoch || !active())return;
      const section=el("section","c-timeline");
      if(!form.hidden && query) section.append(row(hint("搜索结果 · "+query),act("清除",()=>search(""))));
      if(tab==="hot")section.append(hint("近 7 天 · 每位同事在同一帖只计最高一次互动"));
      if(!form.hidden && query && !data.items.length) section.append(el("p","a-missing","没有匹配的观点，换个关键词试试。"));
      else if(tab==="comments") section.append(threadRows(data,refreshFeed,true));
      else if(!data.items.length) section.append(el("div","c-empty",
        el("div","c-symbol","“"),el("h2",null,tab==="mine"?"还没有发布观点":"写下第一条观点"),
        hint("可以从阅读页分享获准的摘录，也可以直接发表自己的看法。"),
        act("写观点",()=>compose({kind:"original"},close),"primary")));
      else section.append(...data.items.map(p=>itemCard(p)));
      if(data.more) section.append(act("查看更多",()=>{depth++;return refreshFeed();}));
      feedRoot.replaceChildren(section);
    } catch(error) {
      if(seq===feedEpoch) feedRoot.replaceChildren(hint(error.message),act("重新加载",refreshFeed));
    }
  }
  function plaza(nav,root) {
    feedRoot=el("div");root.replaceChildren(form,groups.toolbar,feedRoot);feedTabs=nav;
    nav.replaceChildren(...tabs.map(([name,label])=>button("channel",label,()=>showTab(name),{"data-scope":name})),
      act("＋ 发布",()=>compose({kind:"original"},close),"primary c-compose"));
    return {start:refreshFeed};
  }
  function sync(){
    if(document.hidden) return;
    groups.watch();
    activity.sync();
    document.dispatchEvent(new Event("member-sync"));
    if(active() && !dialog.open) void refreshFeed();
    if(refreshPage && !dialog.querySelector("details[open]")) void refreshPage();
  }
  window.addEventListener("focus",sync);
  document.addEventListener("visibilitychange",sync);
  window.setInterval(sync,30000);
  return {plaza,article,permissions,reply,share,myEntry:activity.myEntry,libraryEntry:activity.libraryEntry,
    track:activity.track,account:activity.account};
}
