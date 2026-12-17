import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import test, { after, before } from "node:test";

const { chromium }=createRequire(import.meta.url)(process.env.MOBILE_PLAYWRIGHT || "playwright");
const marker="【联调测试，稍后删除】";
const quote="负债端成本的下降往往滞后于资产端收益率";
const html=`<!doctype html><html lang="zh-CN" data-theme="light"><meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <link rel="stylesheet" href="/app.css">
  <style>dialog.k-panel[open],dialog.c-panel[open]{max-height:90dvh}</style>
  <link rel="stylesheet" href="/knowledge.css">
  <link rel="stylesheet" href="/community.css">
  <div class="app"><section class="page reader"><header class="topbar"><div class="who"></div><span id="aa">Aa</span></header>
  <article class="article"><h1>周观察：降息周期里的银行息差</h1><div class="prose">
  <p data-pid="p1">本周多家银行下调了存款挂牌利率，市场关注后续变化。</p>
  <p data-pid="p2">${quote}，息差在降息初期承压最明显。</p>
  <p data-pid="p3">定期存款占比仍在上升，这会抵消一部分挂牌利率下调带来的成本节约。</p>
  </div></article><div id="me"></div></section></div><div id="toast"></div></html>`;
const server=createServer(async (req,res)=>{
  const {pathname}=new URL(req.url,"http://localhost");
  if(pathname==="/") return res.writeHead(200,{"Content-Type":"text/html; charset=utf-8"}).end(html);
  if(/^\/[a-z0-9-]+\.(css|mjs)$/.test(pathname)){
    try {
      const data=await readFile(new URL("../../web/mobile"+pathname,import.meta.url));
      return res.writeHead(200,{"Content-Type":pathname.endsWith(".css")?"text/css":"text/javascript"}).end(data);
    }catch{}
  }
  res.writeHead(404).end();
});
let browser;
before(async()=>{
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  browser=await chromium.launch();
});
after(async()=>{
  await browser?.close();
  server.close();
});
const click=(root,name)=>root.getByRole("button",{name,exact:true}).click();

async function reader(t,options={}) {
  const page=await browser.newPage({viewport:{width:375,height:740},timezoneId:"Asia/Shanghai"});
  page.setDefaultTimeout(5000);
  const errors=[];
  page.on("pageerror",error=>errors.push(error.message));
  t.after(async()=>{await page.close();assert.deepEqual(errors,[]);});
  await page.goto("http://127.0.0.1:"+server.address().port+"/");
  await page.evaluate(async ({opts,quote,marker})=>{
    const {createKnowledge}=await import("/knowledge.mjs");
    const {createCommunity}=await import("/community.mjs");
    const id=()=>crypto.randomUUID();
    const doc={id:id(),version:3,title:document.querySelector("h1").textContent,
      blocks:[...document.querySelectorAll("[data-pid]")].map(p=>({id:p.dataset.pid,type:"paragraph",text:p.textContent}))};
    const pos=(p,start,end)=>[{paragraph_id:p,start,end}];
    const mark={id:id(),version:3,original_version:3,color:"yellow",revision:2,status:"resolved",
      ranges:pos("p2",8,quote.length+2),quote:doc.blocks[1].text.slice(8,quote.length+2)};
    const note={id:id(),content_id:doc.id,body:marker,highlight_id:mark.id,revision:7,visibility:opts.visibility || "private"};
    const peer={id:id(),author:"王蕾",mine:false,created_at:"2026-12-14T08:20:00Z",edited_at:null,
      body:marker,content_version:2,status:"resolved",ranges:pos("p2",0,quote.length),quote};
    const state={notes:opts.mine?[note]:[],highlights:opts.mine?[mark]:[],version:3,latest:3,can_select:true};
    const peers=opts.peers?[peer,{...peer,id:id(),mine:true,author:"我",ranges:pos("p1",0,3)}]:[];
    const requests=[];
    window.mock={requests,state,peers,doc,peer,mark,code:opts.code || 200};
    const ok=(data,status=200)=>new Response(status===204?null:JSON.stringify(data),{status});
    const add=(h,body)=>{
      const n={...note,id:id(),body,visibility:"private",highlight_id:h,revision:1};
      state.notes.push(n);
      return n;
    };
    const article="/v1/community/articles/"+doc.id+"/";
    const knowledge="/v1/knowledge/";
    const replies=[];
    window.fetch=async(path,init={})=>{
      const method=init.method || "GET", body=init.body && JSON.parse(init.body);
      const match=new Headers(init.headers).get("if-match");
      requests.push({path,method,body,match});
      if(path===knowledge+"articles/"+doc.id+"/state?version=3") return ok(state);
      if(path===article+"notes?version=3") return ok({items:peers},mock.code);
      if(path===article+"permissions") return ok({items:[{source_id:id(),name:"示例研究",
        scope:opts.personal?"personal":"organization",allow_article:false,max_excerpt:opts.excerpt || 0}]});
      if(path===knowledge+"articles/"+doc.id+"/highlights" && method==="POST"){
        const h={...mark,id:id(),revision:1,color:body.color,ranges:body.segments,quote:body.segments.map(p=>p.selected_text).join("\n")};
        state.highlights.push(h);
        if(body.note) add(h.id,body.note);
        return ok(h,201);
      }
      if(path===knowledge+"notes" && method==="POST") return ok(add(body.highlight_id,body.body),201);
      if(path.startsWith(knowledge+"notes?")) return ok({items:state.notes.map(n=>({...n,title:doc.title,latest:3}))});
      if(path===knowledge+"folders" || path==="/v1/community/groups") return ok({items:[]});
      const record=state.notes.find(n=>path.startsWith(knowledge+"notes/"+n.id));
      if(record){
        if(match!=='"'+record.revision+'"') return ok({},412);
        if(path.endsWith("/visibility") && method==="PUT"){
          if(body.public && record.body.length>5000) return ok({detail:"公开笔记最多 5000 字"},422);
          record.visibility=body.public?"public":"private";
        }else if(method==="PATCH") record.body=body.body;
        else if(method==="DELETE") {state.notes.splice(state.notes.indexOf(record),1);return ok(null,204);}
        else return ok({},405);
        record.revision++;
        return ok(record);
      }
      if(path==="/v1/community/notifications/unread-count") return ok({unread:0});
      if(path===article+"reactions") return ok({like_count:0});
      if(path===article+"comments") return ok({items:[...peers.map(n=>({...n,kind:"note",content_id:doc.id,status:"published",like_count:0})),...replies]});
      if(path==="/v1/community/comments/"+peer.id+"/replies" && method==="POST"){
        const reply={...peer,id:id(),parent_id:peer.id,kind:"text",status:"published",mine:true,body:body.body,author:"我",like_count:0};
        replies.push(reply);
        return ok(reply,201);
      }
      if(path==="/v1/community/publication-previews") return ok({...body,preview_token:"mock"});
      return ok({},404);
    };
    window.community=createCommunity({role:"member"});
    window.privateReader=createKnowledge();
    const cancel=new AbortController();
    window.leave=()=>cancel.abort();
    privateReader.toolbar(document.querySelector("header"),document.querySelector("#aa"));
    privateReader.open(document.querySelector("article"),doc,cancel.signal,privateReader.prepare(doc));
    document.querySelector("#me").append(privateReader.libraryEntry());
  },{opts:options,quote,marker});
  await page.locator(".k-bar").last().filter({hasText:/划线 \d+/}).waitFor();
  return {page,panel:page.locator(".k-panel"),dialog:page.locator(".c-panel")};
}

async function writeSelection(page,panel) {
  await page.locator('[data-pid="p1"]').evaluate(p=>getSelection().setBaseAndExtent(p.firstChild,0,p.firstChild,16));
  const picker=page.locator(".k-picker");
  await picker.waitFor();
  assert.doesNotMatch(await picker.innerText(),/写见解/);
  await click(picker,"写笔记");
  assert.equal(await panel.locator("h2").innerText(),"写笔记");
  await panel.getByPlaceholder("写下你的想法").fill(marker);
  await click(panel,"保存笔记");
}

test("选句先保存，再从新划线找到笔记，带修订号公开和撤回",async t=>{
  const {page,panel}=await reader(t,{mine:true});
  await writeSelection(page,panel);
  await panel.getByText("要公开这条笔记吗？").waitFor();
  assert.equal(await panel.locator("h2").innerText(),"笔记已保存");
  assert.equal(await panel.locator(".k-text").textContent(),marker);
  assert.match(await panel.locator("blockquote").textContent(),/本周多家银行/);
  assert.equal(await page.evaluate(()=>mock.requests.filter(r=>r.method==="PUT").length),0);
  await click(panel,"公开给同事");
  await panel.waitFor({state:"hidden"});
  await click(page,"划线 2");
  await click(panel,"笔记 2");
  assert.deepEqual(await panel.locator(".k-tag").allTextContents(),["仅自己可见","已公开"]);
  await click(panel,"改为仅自己可见");
  await panel.locator(".k-tag.on").waitFor({state:"detached"});
  const {changes,uid}=await page.evaluate(()=>({changes:mock.requests.filter(r=>r.method==="PUT"),uid:mock.state.notes[1].id}));
  assert.deepEqual(changes.map(r=>[r.path,r.body,r.match]),[
    ["/v1/knowledge/notes/"+uid+"/visibility",{public:true},'"1"'],
    ["/v1/knowledge/notes/"+uid+"/visibility",{public:false},'"2"'],
  ]);
});

test("灰底、灰线、双下划线与浅深主题，点击区分同事和自己的笔记",async t=>{
  const {page,panel}=await reader(t,{peers:true,mine:true});
  const gray=page.locator('.k-ink[data-color="public"]');
  const both=page.locator('.k-ink[data-overlap="public"]');
  assert.equal(await page.locator('[data-pid="p1"] .k-ink').count(),0);
  assert.equal(await both.getAttribute("data-color"),"yellow");
  for(const [theme,color] of [["light","rgb(139, 132, 123)"],["dark","rgb(141, 147, 146)"]]){
    await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
    const style=await gray.evaluate(node=>{
      const css=getComputedStyle(node);
      const probe=document.createElement("span");
      probe.style.background="color-mix(in srgb,var(--k-public) 15%,transparent)";
      document.body.append(probe);
      const bg=getComputedStyle(probe).backgroundColor;
      probe.remove();
      return {bg,actual:css.backgroundColor,line:css.boxShadow};
    });
    assert.equal(style.actual,style.bg);
    assert.ok(style.line.includes(color));
    const double=await both.evaluate(node=>getComputedStyle(node).boxShadow);
    assert.ok(double.includes(color) && double.includes("rgb(206, 148, 16)") && double.includes("4px"));
  }
  await gray.click();
  assert.equal(await panel.locator("h2").textContent(),"同事的笔记 · 1");
  assert.equal(await panel.locator(".k-quote").textContent(),quote);
  assert.equal(await panel.locator(".c-initial").innerText(),"王");
  assert.equal(await panel.locator(".c-by b").innerText(),"王蕾");
  assert.match(await panel.locator("time").innerText(),/12月14日.*16:20/);
  assert.equal(await panel.locator(".c-text").innerText(),marker);
  await click(panel,"关闭");
  await both.press("Enter");
  assert.deepEqual(await panel.locator("h2,h3").allTextContents(),["这段文字","我的笔记","同事的笔记 · 1"]);
  assert.equal(await panel.locator(".k-tag").textContent(),"仅自己可见");
  assert.doesNotMatch(await panel.innerText(),/null|undefined/);
  await page.setViewportSize({width:1280,height:800});
  assert.deepEqual(await panel.boundingBox(),{x:860,y:0,width:420,height:800});
  await page.evaluate(()=>document.documentElement.style.setProperty("--kb","180px"));
  assert.equal((await panel.boundingBox()).height,620);
});

test("回复同事笔记会关闭知识弹层，回到带引文和互动按钮的文章评论",async t=>{
  const {page,panel,dialog}=await reader(t,{peers:true});
  await page.locator("[data-public]").click();
  await click(panel,"回复");
  assert.equal(await panel.isVisible(),false);
  await dialog.getByPlaceholder("写下回复").fill(marker);
  assert.match(await dialog.innerText(),/有权阅读这篇文章/);
  await click(dialog,"发表回复");
  await dialog.getByText("文章评论",{exact:true}).waitFor();
  const first=dialog.locator(".c-comment").first();
  assert.equal(await first.locator(".c-by small").innerText(),"笔记");
  assert.equal(await first.locator(".c-parent + .c-text").textContent(),marker);
  assert.equal(await first.locator(".c-parent").textContent(),quote);
  assert.match(await first.innerText(),/赞 0[\s\S]*举报/);
  assert.equal(await dialog.locator(".c-reply").count(),1);
  assert.equal(await page.evaluate(()=>mock.requests.some(r=>r.path==="/v1/community/posts")),false);
  await click(dialog,"关闭讨论");
  await page.locator("[data-public]").click();
  await click(panel,"在文章评论里查看讨论");
  await dialog.locator(".c-comment").first().waitFor();
  await page.setViewportSize({width:1280,height:800});
  assert.deepEqual(await dialog.boundingBox(),{x:860,y:0,width:420,height:800});
});

test("聚焦与切回页面刷新笔记，同事页保留未定位和文章笔记，能跳回正文",async t=>{
  const {page,panel}=await reader(t,{peers:true});
  await page.locator("[data-public]").click();
  await page.evaluate(()=>{
    mock.peer.edited_at=new Date().toISOString();
    for(const status of ["none","ambiguous","invalid","restricted","missing"]){
      mock.peers.push({...mock.peer,id:crypto.randomUUID(),quote:undefined,ranges:[],status});
    }
    dispatchEvent(new Event("focus"));
  });
  await panel.getByText(/已编辑/).waitFor();
  await click(panel,"关闭");
  await click(page,"划线 0");
  await click(panel,"同事 6");
  const list=await panel.innerText();
  for(const reason of ["文章笔记","有多处相同文字","原选区无法还原","该版本正文已受限","原文已变化"]) assert.ok(list.includes(reason));
  assert.equal(await panel.getByText("定位原文").count(),1);
  await click(panel,"定位原文");
  await page.locator(".k-flash[data-public]").waitFor();
  await page.evaluate(()=>{
    mock.peers.length=0;
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await page.locator("[data-public]").waitFor({state:"detached"});
  const paths=await page.evaluate(()=>mock.requests.map(r=>r.path));
  assert.ok(paths.filter(p=>p.includes("/notes?version=3")).length>=3);
  assert.equal(paths.filter(p=>p.includes("/state?version=3")).length,paths.filter(p=>p.includes("/notes?version=3")).length);
  assert.equal(paths.filter(p=>p.endsWith("/permissions")).length,1);
});

test("添加划线笔记与文章笔记都询问公开，关闭或仅自己可见不发 PUT",async t=>{
  const {page,panel}=await reader(t,{mine:true});
  await page.locator("[data-marks]").click();
  await click(panel,"＋ 添加笔记");
  await panel.locator("textarea").fill(marker);
  await click(panel,"保存笔记");
  await panel.locator(".k-ask").waitFor();
  assert.match(await panel.innerText(),/灰色下划线/);
  await click(panel,"关闭");
  await click(page,"划线 1");
  await click(panel,"笔记 2");
  await click(panel,"＋ 写文章笔记");
  await panel.locator("textarea").fill(marker);
  await click(panel,"保存笔记");
  await panel.locator(".k-ask").waitFor();
  assert.match(await panel.innerText(),/文章评论/);
  assert.doesNotMatch(await panel.innerText(),/灰色下划线/);
  await click(panel,"仅自己可见");
  assert.deepEqual(await page.evaluate(()=>mock.state.notes.map(n=>n.visibility)),["private","private","private"]);
  assert.equal(await page.evaluate(()=>mock.requests.some(r=>r.method==="PUT")),false);
});

test("无许可的划线详情直接说明原因，转发与分享只有知道了，仍能公开笔记",async t=>{
  const {page,panel,dialog}=await reader(t,{mine:true});
  await page.locator("[data-marks]").click();
  assert.match(await panel.innerText(),/暂不能分享到企业广场[\s\S]*该来源尚未开放文字摘录/);
  assert.equal(await panel.getByRole("button",{name:"分享到企业广场"}).count(),0);
  await click(panel,"公开给同事");
  await panel.getByText("已公开",{exact:true}).waitFor();
  await click(panel,"关闭");
  await page.evaluate(()=>community.share(mock.doc,mock.mark));
  const body=dialog.locator(".c-body");
  assert.match(await body.innerText(),/该来源尚未开放文字摘录，选文不能发到企业广场。你的笔记不受影响。/);
  assert.deepEqual(await body.locator("button").allTextContents(),["知道了"]);
  await click(dialog,"知道了");
  await page.evaluate(()=>community.article(mock.doc));
  await click(dialog,"转发到广场");
  assert.match(await body.innerText(),/该来源尚未开放整篇转发，不能转发到企业广场。可以在文章下写评论。/);
  assert.doesNotMatch(await dialog.innerText(),/没有发布任何内容/);
  assert.deepEqual(await body.locator("button").allTextContents(),["知道了"]);
  assert.equal(await page.evaluate(()=>mock.requests.filter(r=>r.path.endsWith("/permissions")).length),1);
});

test("有摘录许可时预填正文，只有主动预览才发送，返回修改保留正文",async t=>{
  const {page,panel,dialog}=await reader(t,{mine:true,excerpt:300});
  await page.locator("[data-marks]").click();
  await click(panel,"分享到企业广场");
  assert.equal(await dialog.locator("textarea").inputValue(),marker);
  assert.equal(await page.evaluate(()=>mock.requests.some(r=>r.method==="POST")),false);
  await click(dialog,"预览发布");
  await dialog.getByText("发布预览").waitFor();
  await click(dialog,"返回修改");
  assert.equal(await dialog.locator("textarea").inputValue(),marker);
  const calls=await page.evaluate(()=>mock.requests.filter(r=>r.method==="POST"));
  assert.equal(calls.length,1);
  assert.equal(calls[0].path,"/v1/community/publication-previews");
  assert.equal(calls[0].body.kind,"quote_highlight");
  assert.equal(calls[0].body.body,marker);
  assert.equal(calls[0].body.highlight_revision,2);
});

test("我的笔记能切换状态，已公开时编辑和删除均有同步提醒",async t=>{
  const {page,panel}=await reader(t,{mine:true});
  await page.evaluate(()=>leave());
  await click(page,"我的笔记");
  await panel.getByText("仅自己可见",{exact:true}).waitFor();
  await click(panel,"公开给同事");
  await panel.getByText("已公开",{exact:true}).waitFor();
  await click(panel,"编辑笔记");
  assert.match(await panel.innerText(),/已公开 · 修改后同事看到的内容会同步更新/);
  await click(panel,"删除笔记");
  assert.match(await panel.innerText(),/这条笔记已公开，删除后同事也看不到。/);
  await click(panel,"取消");
  await click(panel,"保存笔记");
  await click(panel,"改为仅自己可见");
  await panel.getByText("仅自己可见",{exact:true}).waitFor();
  assert.deepEqual(await page.evaluate(()=>mock.requests.filter(r=>r.method!=="GET").map(r=>r.match)),['"7"','"8"','"9"']);
});

test("仅个人来源和已下架笔记不能公开，超长私人笔记也能保存",async t=>{
  const {page,panel}=await reader(t,{mine:true,personal:true,visibility:"hidden"});
  await page.locator("[data-marks]").click();
  assert.equal(await panel.locator(".k-tag").textContent(),"已下架");
  assert.equal(await panel.getByText("公开给同事",{exact:true}).count(),0);
  await click(panel,"关闭");
  await writeSelection(page,panel);
  await panel.getByText("笔记已保存").waitFor();
  assert.match(await panel.innerText(),/本文只在你的个人来源里/);
  assert.equal(await panel.getByText("公开给同事",{exact:true}).count(),0);
  await click(panel,"仅自己可见");
  const other=await reader(t);
  await click(other.page,"划线 0");
  await click(other.panel,"笔记 0");
  await click(other.panel,"＋ 写文章笔记");
  await other.panel.locator("textarea").fill("字".repeat(5001));
  await click(other.panel,"保存笔记");
  await click(other.panel,"公开给同事");
  await other.panel.getByText("公开笔记最多 5000 字").waitFor();
  assert.equal(await other.page.evaluate(()=>mock.state.notes[0].visibility),"private");
});

for(const code of [404,405,503]) test("公开笔记接口 "+code+" 时隐藏灰线和公开操作，私人保存可用",async t=>{
  const {page,panel}=await reader(t,{code,peers:true,mine:true});
  assert.equal(await page.locator("[data-public]").count(),0);
  await writeSelection(page,panel);
  await panel.waitFor({state:"hidden"});
  await click(page,"划线 2");
  assert.doesNotMatch(await panel.innerText(),/同事|公开/);
  await click(panel,"笔记 2");
  assert.doesNotMatch(await panel.innerText(),/公开/);
  await click(panel,"关闭");
  await page.locator("[data-marks]").last().click();
  assert.doesNotMatch(await panel.innerText(),/公开/);
  assert.equal(await page.evaluate(()=>mock.requests.some(r=>r.method==="PUT")),false);
});
