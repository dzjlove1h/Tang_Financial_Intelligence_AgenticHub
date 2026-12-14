// 群组名称和成员只在当前会话的内存中使用。服务端对每次请求重新校验。
import {el,toast} from "./ui.mjs";
const hint = value => el("p","c-hint",value);
const row = (...children) => el("div","c-actions",...children);
const match = g => ({"If-Match":'"'+g.revision+'"'});
const descriptions = {created:"创建群组",renamed:"修改名称",added:"加入成员",removed:"移出成员",left:"退出群组",archived:"归档群组"};

export function createGroups({api,admin,show,load,act,open,change}) {
  const filter=el("select","g-filter");
  filter.setAttribute("aria-label","广场范围");
  const toolbar=el("div","g-toolbar",filter,act(admin?"群组管理":"我的群组",home));
  let groups=[], waiting, ready=false, signature;
  function label(id) {
    return groups.find(g=>g.id===id)?.name || "限群组成员";
  }
  function render(next) {
    const stamp=JSON.stringify(next);
    if(stamp===signature) return;
    const lost=groups.some(g=>!next.some(x=>x.id===g.id));
    const previous=filter.value;
    groups=next;
    signature=stamp;
    filter.replaceChildren(new Option("全部可见观点",""),new Option("仅企业公开","org"),
      ...groups.map(g=>new Option("群组 · "+g.name,g.id)));
    if(previous==="org" || groups.some(g=>g.id===previous)) filter.value=previous;
    if(ready) change(lost);
    ready=true;
  }
  function refresh() {
    if(!waiting) waiting=api("groups").then(data=>render(data.items)).finally(()=>{waiting=null;});
    return waiting;
  }
  function watch() {
    if(document.hidden) return;
    refresh().catch(()=>{
      // 失去连接时不继续显示已经加载的群内讨论。
      if(groups.length) render([]);
    });
  }
  async function changed(message) {
    await waiting?.catch(()=>{});
    await refresh();
    toast(message);
    return home();
  }
  function picker(initial,locked,article) {
    const select=el("select","k-input");
    select.setAttribute("aria-label","发布范围");
    const selected=locked || initial || "";
    if(selected && !groups.some(g=>g.id===selected)) throw new Error("当前已无此群组权限，请重新选择。");
    if(!locked) select.add(new Option(article?"有阅读权的同事":"本企业全体成员",""));
    for(const g of groups) if(!locked || g.id===locked) select.add(new Option("仅群组 · "+g.name,g.id));
    select.value=selected;
    select.disabled=!!locked;
    const note=hint("");
    const explain=()=>{note.textContent=select.value?
      (article?"仅有本文阅读权的组员可见。":"组员可查看历史讨论，离组后失去访问权。"):
      "当前范围为企业内部。";};
    explain();select.onchange=explain;
    return {
      node:el("div","g-picker",el("label",null,"可见范围",select),note),
      fields:()=>select.value ? {audience:"group",group_id:select.value} : {},
    };
  }
  function roster() {
    return (async()=>{
      let cursor="",people=[];
      do {
        const data=await api("/v1/admin/members?limit=100"+(cursor?"&cursor="+cursor:""));
        people.push(...data.items);
        cursor=data.next_cursor;
      } while(cursor);
      return people;
    })();
  }
  function home() {
    const title=admin?"群组管理":"我的群组";
    return load(title,()=>api("groups"+(admin?"?manage=true":"")),data=>{
      const entries=data.items.filter(g=>!g.archived_at);
      const past=data.items.filter(g=>g.archived_at);
      const list=el("div","g-list");
      for(const g of entries) {
        list.append(el("article","g-entry",el("strong",null,g.name),
          hint(g.joined?"已加入 · 可查看组内历史观点":"未加入 · 仅可管理名单"),
          row(g.joined && act("查看观点",async()=>{
            await refresh();
            if(!groups.some(item=>item.id===g.id)) return home();
            filter.value=g.id;open();
          },"outline"),
          admin && act("编辑成员",()=>edit(g)),g.joined && act("退出",()=>leave(g),"danger"))));
      }
      if(!entries.length) list.append(hint(admin?"暂时没有群组。":"还未加入任何群组，可联系企业管理员。"));
      const history=el("details","c-more",el("summary",null,"已归档 · "+past.length));
      for(const item of past) history.append(act(item.name,()=>edit(item)));
      show(title,admin && row(act("新建群组",()=>edit(null),"primary")),
        hint(admin?"管理权限不含阅读权。只有名单内的成员可以查看讨论。":"只能查看已加入群组的讨论。退出不会删除已发布的内容。"),
        list,past.length>0 && history);
    });
  }
  function leave(g) {
    show("退出群组？",el("strong",null,g.name),hint("退出后立即失去组内观点、评论与消息的访问权。重新加入需要管理员操作。"),
      row(act("取消",home),act("确认退出",async()=>{
        await api("groups/"+g.id+"/membership",null,"DELETE",match(g));
        await changed("已退出群组");
      },"danger")));
  }
  function archive(g) {
    show("归档群组？",el("strong",null,g.name),hint("所有人都将失去访问权。历史记录保留，归档后无法恢复。"),
      row(act("取消",()=>edit(g)),act("确认归档",async()=>{
        await api("groups/"+g.id+"/archive",{},"POST",match(g));
        await changed("群组已归档");
      },"danger")));
  }
  function edit(item) {
    const title=item?"编辑群组":"新建群组";
    return load(title,()=>Promise.all([roster(),item && api("groups/"+item.id)]),([people,g])=>{
      const names=new Map(people.map(p=>[p.user_id,p.nickname+" · "+p.login]));
      const audit=el("details","g-audit",el("summary",null,"最近的变更"));
      for(const e of g?.events || []) audit.append(hint(
        [new Date(e.created_at).toLocaleString("zh-CN"), names.get(e.actor_id),descriptions[e.action],names.get(e.subject_id)].filter(Boolean).join(" · ")));
      if(g?.archived_at) {
        audit.open=true;
        return show("已归档",el("strong",null,g.name),audit,act("返回",home));
      }
      const name=el("input","k-input");
      name.value=g?.name||"";name.placeholder="群组名称";name.maxLength=48;
      const query=el("input","k-input");query.type="search";query.placeholder="查找昵称或账号";
      const selected=new Set(g?.members || []);
      const list=el("div","g-roster");
      const count=el("strong");
      const paint=()=>{
        count.textContent="已选 "+selected.size+" 人";
        list.replaceChildren();
        for(const p of people) {
          const id=p.user_id,active=p.status==="active";
          if(!active && !g?.members.includes(id)) continue;
          if(!names.get(id).toLowerCase().includes(query.value.trim().toLowerCase())) continue;
          const box=el("input");
          box.type="checkbox";box.checked=selected.has(id);box.value=id;
          box.disabled=!active && !box.checked;
          box.onchange=()=>{
            if(box.checked) selected.add(id);else selected.delete(id);
            count.textContent="已选 "+selected.size+" 人";
          };
          list.append(el("label","g-person",box,el("span",null,p.nickname,el("small",null,p.login)),
            el("small",null,!active?"请移出":p.role==="admin"?"管理员":"成员")));
        }
        if(!list.childElementCount) list.append(hint("没有匹配的成员"));
      };
      query.oninput=paint;paint();
      function preview() {
        if(!name.value.trim()) return name.focus();
        const body={name:name.value.trim(),members:[...selected]};
        const added=body.members.filter(id=>!g?.members.includes(id));
        const removed=(g?.members||[]).filter(id=>!selected.has(id));
        if(added.length===0 && !removed.length && body.name===g?.name) return home();
        const operation_id=crypto.randomUUID();
        const namesOf=ids=>ids.map(id=>names.get(id)||"已停用成员").join("、");
        show("核对成员范围",el("strong",null,body.name+" · "+selected.size+" 人"),
          added.length>0 && el("p","g-add","加入并可访问历史讨论 · "+namesOf(added)),
          removed.length>0 && el("p","g-remove","移出并收回访问权 · "+namesOf(removed)),
          hint(selected.size?"管理员也需要在名单中才能阅读。":"当前没有成员，暂时无人可以阅读或发布。"),
          row(act("返回修改",editor),act("确认保存",async()=>{
            try {
              if(g) await api("groups/"+g.id,body,"PUT",match(g));
              else await api("groups",{...body,operation_id});
            } catch(error) {
              if(error.status===412) return show("名单已变更",hint("请核对新的成员范围再修改。"),act("重新读取",()=>edit(g)));
              if(error.status===409) throw new Error("群组名称已使用，请核对后再试。");
              if(error.status===422) throw new Error("请检查群名和成员状态，最多可选 500 位在职成员。");
              throw error;
            }
            await changed("群组已保存");
          },"primary")));
      }
      function editor() {
        show(title,el("label",null,"群组名称",name),row(count,g && act("归档群组",()=>archive(g),"danger")),
          query,list,row(act("返回",home),act("核对名单",preview,"primary")),g && audit);
      }
      editor();
    });
  }
  filter.onchange=open;
  window.setInterval(watch,10000);
  window.addEventListener("pageshow",watch);
  watch();
  return {home,watch,refresh,picker,label,filter,toolbar};
}
