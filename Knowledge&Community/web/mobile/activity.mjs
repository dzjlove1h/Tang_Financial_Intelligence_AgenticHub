import {button,el,icon,toast} from "./ui.mjs";
import {createProgress,percent} from "./reading-progress.mjs";

const stamp = iso => new Date(iso).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false});
const hint = value => el("p","c-hint",value);
const line = (...children) => el("div","a-line",...children);
const names = {likes:"我的点赞",saves:"收藏的讨论",history:"阅读历史",notes:"私人笔记",highlights:"私人划线",bookmarks:"收藏文章",comments:"我的评论",posts:"我的发布"};
const targets = {posts:"观点",comments:"评论",articles:"文章"};
const labels = {comment:"评论了你的观点",reply:"回复了你的评论",quote:"引用了你的观点",like:"赞了你的"};
const historyUrl="/v1/knowledge/history";
const bot="/v1/knowledge/bot/";
const notice="notifications";
const reasonBox = placeholder => {
  const box=el("textarea","k-input");
  box.maxLength=500;box.rows=4;box.placeholder=placeholder;
  return box;
};
const menu = (label,fn,tail) => button("me-row",[el("span",null,label),tail,icon("chevronRight")].filter(Boolean),fn,{"aria-label":label});

export function createActivity({member,api,act,load,show,close,detail,threadRows,article,openArticle,refreshFeed,showTab,dialog,groups}) {
  const reader=createProgress(api,openArticle);
  const admin=member.role==="admin";
  let badgeEpoch=0, inboxMode="all", inboxPages=1, liveInbox=null;
  const badge=el("i","a-badge");
  badge.hidden=true;badge.setAttribute("aria-hidden","true");
  document.querySelector('#dock [data-go="me"]')?.append(badge);
  async function count(){
    const stamp=++badgeEpoch;
    try {
      const result=await api(notice+"/unread-count");
      if (stamp!==badgeEpoch) return;
      badge.hidden=!result.unread;
      badge.textContent=result.unread>99?"99+":result.unread;
      for (const node of document.querySelectorAll(".a-count")) {
        node.textContent=result.unread ? result.unread+" 条未读" : "全部已读";
        node.classList.toggle("has-new",!!result.unread);
      }
    } catch { badge.hidden=true; }
  }
  function feedback(item,type,back) {
    const data={...item};
    const url=type+"/"+data.id;
    const control=el("div","a-feedback");
    const toggle=(flag,label,on,action)=>{
      const btn=act("",async()=>{
        const result=await api(url+"/"+action,null,data[flag]?"DELETE":"PUT");
        Object.assign(data,result);paint();
        if(flag==="saved") toast(data.saved?"已加入收藏的讨论":"已取消收藏");
        if(dialog.open) void refreshFeed();
      },"a-switch");
      const paint=()=>{
        btn.textContent=(data[flag]?on:label)+(flag==="liked"?" "+data.like_count:"");
        btn.setAttribute("aria-pressed",String(data[flag]));
      };
      paint();return btn;
    };
    control.append(toggle("liked","赞","已赞","like"));
    if(type!=="articles"){
      control.append(toggle("saved","收藏","已收藏","save"));
      if(!item.mine) control.append(act("举报",()=>report(type,item,back),"a-flag"));
    }
    return control;
  }
  function report(type,item,back){
    const input=reasonBox("请说明需要管理员核查的问题");
    show("举报"+targets[type],hint(item.group_id?"仅加入本组的企业管理员可处理。请勿填写私人资料。":"仅交给企业管理员处理，请勿填写私人笔记或敏感资料。"),
      el("blockquote","c-parent",item.body),input,line(act("取消",back),act("提交举报",async()=>{
        if(!input.value.trim())return input.focus();
        await api("reports",{target:type,target_id:item.id,reason:input.value});
        await back();toast("已提交管理员审核");
      },"primary")));
  }

  async function readPages(path,pages) {
    const rows=[];
    let cursor=null,through;
    do {
      const result=await api(path+(cursor?(path.includes("?")?"&":"?")+"cursor="+cursor:""));
      rows.push(...result.items);
      through??=result.through;
      cursor=result.next_cursor;
    } while(cursor && --pages>0);
    return {rows,more:!!cursor,through};
  }
  function openTarget(entry) {
    if (entry.target==="posts") return detail(entry.target_id);
    if (entry.target==="articles") return openArticle(entry.content_id);
    const back=()=>openTarget(entry);
    return load("评论详情",()=>api("comments/"+entry.target_id),comment=>{
      if(comment.status!=="published") return show("评论详情",hint("评论已移除"));
      show("评论详情",threadRows({items:[comment]},back),
        line(comment.post_id ? act("查看原帖",()=>detail(comment.post_id),"outline") :
        act("查看文章",()=>openArticle(comment.content_id,comment.content_version),"outline"),
        !comment.post_id && act("本文讨论",()=>article({id:comment.content_id,version:comment.content_version}))));
    });
  }
  function targetButton(r,heading,go) {
    return button("a-record",[
      el("small",null,heading || [targets[r.target],r.author].filter(Boolean).join(" · ")),
      el("span","a-excerpt",r.excerpt || "查看讨论"),
      el("time",null,stamp(r.created_at)),
    ],go || (()=>openTarget(r)));
  }
  function library(kind,pages=1) {
    const back=()=>library(kind,pages);
    const url=kind==="history"?historyUrl:"me/"+kind;
    return load(names[kind],()=>readPages(url,pages),({rows,more,through})=>{
      const content=el("div","a-records");
      for (const r of rows) {
        if(kind==="history") {
          const meter=el("progress","a-meter");
          meter.max=10000;meter.value=r.progress;
          const version=r.version || r.opened_version;
          const record=button("a-record",[
            el("small",null,stamp(r.opened_at)+" · 第 "+version+" 版 · "+r.visits+" 次阅读"),
            el("strong",null,r.title),meter,
            el("span","a-resume-link",r.progress?"继续阅读 "+percent(r.progress):"打开文章"),
          ],()=>reader.resume(r));
          content.append(el("section","a-entry",record,line(
            version!==r.latest && act("读最新版",()=>openArticle(r.content_id)),
            r.saved_at && act("重置进度",async()=>{
              await api(reader.path(r.content_id)+"progress",null,"DELETE",reader.match(r.revision));
              await back();
            }),
            act("移除记录",async()=>{
              await api(historyUrl+"/"+r.content_id+"?through="+r.visit,null,"DELETE");
              await back();
            }))));
        } else {
          const action=kind==="likes"?"like":"save";
          content.append(el("section","a-entry",targetButton(r),act(kind==="likes"?"取消点赞":"取消收藏",async()=>{
            await api(r.target+"/"+r.target_id+"/"+action,null,"DELETE");await back();
          })));
        }
      }
      const clear=()=>show("清空阅读历史？",hint("仅清理本次打开列表时及之前的记录。续读位置和之后新打开的文章会保留。"),
        line(act("取消",back),act("确认清空",async()=>{
          await api(historyUrl+"/clear",{through});await library(kind);
        },"danger")));
      show(names[kind],kind==="history" && rows.length>0 && line(hint("仅自己可见"),act("清空历史",clear)),
        !rows.length && hint("暂无记录"),content,more && act("加载更多",()=>library(kind,pages+1)));
    });
  }

  function inbox(mode="all",pages=1,automatic=false){
    inboxMode=mode;
    inboxPages=pages;
    const path=notice+(mode==="new"?"?unread_only=true":mode==="reply"?"?replies_only=true":"");
    const back=()=>inbox(mode,pages);
    return load("消息中心",()=>readPages(path,pages),({rows,more})=>{
      const tabs=el("div","a-seg",...Object.entries({all:"全部",new:"未读",reply:"回复"}).map(([key,label])=>
        button(null,label,()=>inbox(key),{"aria-pressed":String(key===mode)})));
      const items=el("div","a-records");
      for(const r of rows) {
        const msg=r.actor_name+" "+labels[r.kind]+(r.kind==="like"?targets[r.target]:"");
        const node=targetButton(r,msg,async()=>{
          if(!r.read_at) {
            try {await api(notice+"/"+r.seq+"/read",null,"PUT");void count();}
            catch {await back();return toast("请刷新后查看消息");}
          }
          await openTarget(r);
        });
        node.classList.toggle("a-unread",!r.read_at);
        items.append(node);
      }
      const ids=rows.filter(r=>!r.read_at).map(r=>r.seq);
      show("消息中心",line(tabs,ids.length>0 && act("本页已读",async()=>{
        for(let i=0;i<ids.length;i+=100)await api(notice+"/read-through",{ids:ids.slice(i,i+100)});
        await back();
      })),!rows.length && hint(mode==="new"?"没有未读消息":"暂无消息"),items,more && act("加载更多",()=>inbox(mode,pages+1)));
      liveInbox=items;
      void count();
    },automatic);
  }
  function queue(closed=false,pages=1){
    const back=()=>queue(closed,pages);
    return load("举报管理",()=>readPages("reports?closed="+closed,pages),({rows,more})=>{
      const items=el("div","a-records");
      for (const r of rows) {
        const entry=el("section","a-review",hint(stamp(r.created_at)+" · "+(targets[r.target] || "内容已不可见")),
          el("strong",null,"举报原因"),el("p",null,r.reason));
        if(r.target) entry.append(targetButton(r));
        if(closed) entry.append(hint(({dismissed:"已驳回",hidden:"已下架",unavailable:"已归档"})[r.status]+" · "+r.decision));
        else entry.append(line(act(r.target?"驳回举报":"归档",()=>resolve(r,"dismiss",back)),
          r.target && act("下架内容",()=>resolve(r,"hide",back),"danger")));
        items.append(entry);
      }
      show("举报管理",line(hint(closed?"已处理记录":"待处理举报"),act(closed?"返回待处理":"查看已处理",()=>queue(!closed))),
        !rows.length&&hint("暂无记录"),items,more && act("加载更多",()=>queue(closed,pages+1)));
    });
  }
  function resolve(r,action,back){
    const input=reasonBox("请填写处理依据");
    const hide=action==="hide";
    show(hide?"确认下架？":"确认处理？",hint(hide?"下架将清除原文及附件，相关引用失效。此操作无法撤销。":"处理依据将与审核记录一同保存。"),
      el("blockquote","c-parent",r.reason),input,line(act("取消",back),act("确认处理",async()=>{
        if(!input.value.trim()) return input.focus();
        await api("reports/"+r.id+"/resolve",{action,reason:input.value});
        await back();void refreshFeed();
      },hide?"danger":"primary")));
  }

  function permissions(){
    return load("个人 Bot 检索权限",()=>api(bot+"permissions"),current=>{
      const options=el("div","a-scopes");
      for(const [id,label] of Object.entries(names)){
        const box=el("input");
        box.type="checkbox";box.value=id;box.checked=current.scopes.includes(id);
        options.append(el("label","c-toggle",box,label));
      }
      const apply=async scopes=>{
        await api(bot+"permissions",{scopes,hours:24},"PUT");
        await permissions();toast(scopes.length?"已授权 24 小时":"已撤销全部权限");
      };
      const confirm=()=>{
        const scopes=Array.from(options.querySelectorAll("input:checked"),box=>box.value);
        if(!scopes.length) return toast("请先选择范围");
        show("确认授权范围",hint("仅本人的登录会话可以调用，24 小时后自动到期。"),el("p",null,scopes.map(s=>names[s]).join("、")),
          line(act("返回",permissions),act("确认授权",()=>apply(scopes),"primary")));
      };
      show("个人 Bot 检索权限",hint("仅为个人只读检索预留，当前不会把数据发送给外部模型。"),
        el("strong",null,current.expires_at?"有效至 "+stamp(current.expires_at):"尚未授权"),options,
        line(act("设置授权",confirm,"primary"),current.scopes.length>0 && act("全部撤销",()=>apply([]),"danger")));
    });
  }
  function libraryEntry(){
    return [
      menu("阅读历史",()=>library("history")),menu("收藏的讨论",()=>library("saves")),
      menu("我的点赞",()=>library("likes")),menu("我的评论",()=>showTab("comments")),
      menu("我的发布",()=>showTab("mine")),
    ];
  }
  function myEntry(){
    const group=el("section","me-group k-library",el("h3",null,"消息与权限"),
      menu("消息中心",()=>inbox(),el("em","a-count","")),
      menu(admin?"群组管理":"我的群组",groups.home),
      menu("个人 Bot 检索权限",permissions),admin && menu("举报管理",()=>queue()));
    void count();
    return group;
  }
  function sync() {
    if(document.hidden) return;
    if(dialog.open && liveInbox?.isConnected) void inbox(inboxMode,inboxPages,true);
    else void count();
  }
  void count();
  return {feedback,libraryEntry,myEntry,track:reader.track,sync};
}
