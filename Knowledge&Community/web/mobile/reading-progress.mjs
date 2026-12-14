// 仅在正文已渲染且成员真正停留时登记。跨端定位以段落和段内比例为主。
import {button, el, toast} from "./ui.mjs";

const units = value => Math.max(0,Math.min(10000,Math.round(value*10000)));
export const percent = value => Math.round(value/100)+"%";
const path = id => "/v1/knowledge/articles/"+id+"/";
const match = revision => ({"If-Match":'"'+revision+'"'});
const top = () => Math.max(75,document.querySelector("#page-article header")?.getBoundingClientRect().bottom+14 || 0);

function capture(root,doc) {
  const max = document.documentElement.scrollHeight-innerHeight;
  const progress = max>0 ? units(scrollY/max) : 10000;
  const point={version:doc.version,progress,fraction:0};
  for (const p of root.querySelectorAll(".prose [data-pid]")) {
    const rect=p.getBoundingClientRect();
    if (rect.height>0 && rect.bottom>top() && rect.top<innerHeight) {
      point.paragraph_id=p.dataset.pid;
      point.fraction=units((top()-rect.top)/rect.height);
      break;
    }
  }
  return point;
}

function jump(root,point) {
  const e=point.paragraph_id && root.querySelector('.prose [data-pid="'+point.paragraph_id+'"]');
  const rect=e && e.getBoundingClientRect();
  const y=rect?.height && point.progress<9950
    ? scrollY+rect.top+rect.height*point.fraction/10000-top()
    : (document.documentElement.scrollHeight-innerHeight)*point.progress/10000;
  window.scrollTo({top:Math.max(0,y),behavior:"instant"});
}

export function createProgress(api,openArticle) {
  let requested;
  function resume(row) {
    requested=row;
    openArticle(row.content_id,row.version || row.opened_version);
  }
  function track(root,doc,signal) {
    if (!doc?.version || signal.aborted) return;
    const url=path(doc.id);
    const fromHistory=requested?.content_id===doc.id;
    requested=null;
    let current, timer, saving=false, dirty=false, conflict=false, prompt, eligible=false;
    let latest, observed=false, started=false;
    const dismiss=()=>{prompt?.remove();prompt=null;};
    const show=(...children)=>{
      dismiss();
      prompt=el("aside","r-resume",...children);
      root.append(prompt);
    };
    function go(point) {
      dismiss();
      if(point.version!==doc.version) return resume(point);
      eligible=false;dirty=false;
      jump(root,point);
    }
    async function flush() {
      clearTimeout(timer);
      if (!dirty || !current || saving || conflict || !latest) return;
      const point=latest;
      saving=true; dirty=false;
      try {
        current=await api(url+"progress",point,"PUT",match(current.revision),true);
      } catch(error) {
        if (signal.aborted) return;
        if (error.status===412) {
          conflict=true;
          try {
            const other=await api(url+"progress");
            if (signal.aborted) return;
            if (!other.revision || !other.saved_at) {
              show(el("small",null,"其他设备已清理记录"),button(null,"知道了",dismiss));
              return;
            }
            show(el("small",null,"另一端已读 "+percent(other.progress)),
              button(null,"跟随进度",()=>{current=other;conflict=false;go(other);}),
              button(null,"保留本页",()=>{
                dismiss();current=other;conflict=false;dirty=true;
                latest=capture(root,doc);void flush();
              }));
          } catch {toast("请重新打开文章核对进度");}
        } else toast("进度暂未保存，请稍后重试");
      } finally {
        saving=false;
        if(dirty && !conflict) void flush();
      }
    }
    // 路由回跳、字号切换、图片加载造成的自动滚动不会覆盖另一设备的记录。
    function intent(event) {
      if(event.type==="keydown" && !["PageUp","PageDown","ArrowUp","ArrowDown","Home","End"," "].includes(event.key)) return;
      if(!document.querySelector("dialog[open]")) eligible=true;
    }
    function moved() {
      if (!eligible || signal.aborted || document.hidden || document.querySelector("dialog[open]")) return;
      observed=true;
      if(!conflict) dismiss();
      latest=capture(root,doc);dirty=true;
      clearTimeout(timer); timer=setTimeout(flush,750);
    }
    async function start() {
      if (started || signal.aborted || document.hidden) return;
      started=true;
      try {
        current=await api(url+"opens",{operation_id:crypto.randomUUID(),version:doc.version});
        if (signal.aborted) return;
        if(dirty) return void flush();
        if(observed || !current.saved_at || current.progress<200 || scrollY>60) return;
        if(fromHistory) return go(current);
        const label=current.version===doc.version?"继续阅读 ":"续读第 "+current.version+" 版 ";
        show(button(null,label+percent(current.progress),()=>go(current)),
          button(null,"×",dismiss,{"aria-label":"关闭续读提示"}));
      } catch { /* 阅读和语音继续使用原链路。 */ }
    }
    const opener=setTimeout(start,500);
    for (const type of ["wheel","touchmove","pointerdown","keydown"]) {
      window.addEventListener(type,intent,{signal,passive:true});
    }
    window.addEventListener("scroll",moved,{signal,passive:true});
    window.addEventListener("pagehide",flush,{signal});
    document.addEventListener("visibilitychange",()=>document.hidden ? flush() : start(),{signal});
    signal.addEventListener("abort",()=>{clearTimeout(opener);dismiss();void flush();},{once:true});
  }
  return {track,resume,match,path};
}
