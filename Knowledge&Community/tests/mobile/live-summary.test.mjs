import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer } from "node:http";
import { createHash, randomUUID } from "node:crypto";
import { createRequire } from "node:module";
import { after, before, test } from "node:test";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";
import { alternateXReader, alternateVideoReader } from "../../web/mobile/summary.mjs";

const {chromium}=createRequire(import.meta.url)(process.env.MOBILE_PLAYWRIGHT || "playwright");
const id=randomUUID(), other=randomUUID(), key="a".repeat(64);
const lead="收入增长 3.8%，保留待更新项目。";
const text="## 一句话\n"+lead+"\n## 关键信息\n- 年度收入增长 3.8%（段1）\n## 关键词\n测试、数据\n## 分类\n其他";
const sha=createHash("sha256").update(text).digest("hex");
const receipt="1797251101."+sha+"."+"b".repeat(64);
const inputs=[id,other].map((n,i)=>({id:n,version:1,platform:"wechat",title:"自有测试 "+i,author_name:"合成作者",
  body_text:i?"":"原文收入增长 3.8%。", content_blocks:i?[{type:"video",availability:"reference_only"}]:
    [{type:"paragraph",style:"body",text:"原文收入增长 3.8%。"}]}));
const nd=o=>JSON.stringify(o)+"\n";
const api="/v1/contents/"+id+"/versions/1/summary/stream";
const start=async (t,server)=>{
  server.listen(0,"127.0.0.1");
  t.after(()=>{server.closeAllConnections();server.close()});
  await once(server,"listening");
  return "http://127.0.0.1:"+server.address().port;
};
let browser;
before(async()=>{browser=await chromium.launch({args:["--no-proxy-server","--autoplay-policy=no-user-gesture-required"]})});
after(async()=>browser?.close());

async function fixture(t,{width=390,xPlan=null,platform="x",videoInfo={}}={}){
  const f={generated:0,speech:[],checks:0,other:[],delayed:false,revoke:false,bad:false};
  const confirmId="cccccccc-cccc-8ccc-8ccc-cccccccccccc";
  const items=xPlan?[{...inputs[0],platform},inputs[1]]:inputs;
  const upstream=await start(t,createServer(async (req,res)=>{
    const path=new URL(req.url,"http://test").pathname;
    const json=(o,status=200)=>{res.writeHead(status,{"Content-Type":"application/json"});res.end(JSON.stringify(o))};
    if(path==="/v1/contents")return json({items,next_cursor:null});
    if(path==="/v1/speech/models/qwen3-tts")return json({enabled:true,default_voice:"Serena",voices:[{id:"Serena",label:"女声"},{id:"Dylan",label:"男声"}]});
    if(path.startsWith("/v2/contents/"))return json(items.find(x=>path.includes(x.id)));
    let data="";for await (const chunk of req)data+=chunk;
    if(path==="/tts/live"){
      const voice=JSON.parse(data);
      assert(!req.headers["x-live-key"]);
      assert(voice.text.includes(lead));
      assert(!voice.text.includes("关键词"));
      f.speech.push(voice.speaker);
      res.writeHead(200,{"Content-Type":"application/x-ndjson"});
      return res.end(nd({type:"start"})+nd({type:"audio",sample_rate:24000,audio_base64:Buffer.alloc(96000).toString("base64")})+nd({type:"completed"}));
    }
    if(path!==api){
      if(req.method==="POST"||path.includes("processing"))f.other.push(path);
      return json({},404)
    }
    assert.equal(req.headers["x-live-key"],key);
    assert.equal(req.headers["x-live-reader"],"local");
    assert(!req.headers.authorization&&!req.headers.cookie);
    const intent=JSON.parse(data);
    if(intent.action==="verify"){
      assert.deepEqual(intent,{action:"verify",receipt});
      f.checks++;
      if(f.revoke)return json({detail:"retention_not_allowed"},403);
      return json({version:1,summary_sha256:sha,speech:true,title:"自有测试",author:"合成作者"});
    }
    if(xPlan && intent.action==="generate" && intent.request_id!==confirmId){
      f.request=intent.request_id;
      res.writeHead(200,{"Content-Type":"application/x-ndjson"});
      return res.end(nd({type:"consent",version:1,images:4,visual_ms:0,reused_videos:0,confirm_id:confirmId,...xPlan}));
    }
    if(xPlan)assert.deepEqual(intent,{action:"generate",request_id:confirmId});
    else assert.deepEqual(Object.keys(intent).sort(),["action","request_id"]);
    f.generated++;
    res.writeHead(200,{"Content-Type":"application/x-ndjson"});
    res.write(nd({type:"stage",stage:"collecting"})+nd({type:"material",version:1,realtime:true,paragraphs:1,coverage:"完整",...videoInfo})+
       nd({type:"delta",text:text.slice(0,24)}));
    const finish=()=>res.end(nd({type:"delta",text:text.slice(24)})+nd({type:"done",version:1,origin:"realtime",speech:true,receipt,
       summary_sha256:f.bad?"9".repeat(64):sha}));
    if(f.delayed){f.release=finish;res.once("close",()=>{f.stopped=true})}else finish();
  }));
  f.base=await start(t,createMobileServer({upstream,localFeedUrl:upstream,localListenUrl:upstream, localFeedKey:"fixture",
    live:{url:upstream,key,ttsUrl:upstream}}));
  const page=f.page=await browser.newPage({viewport:{width,height:820},reducedMotion:"reduce"});
  const errors=[];page.on("pageerror",error=>errors.push(error.message));
  t.after(async()=>{await page.close();assert.deepEqual(f.other,[]);assert.deepEqual(errors,[])});
  page.setDefaultTimeout(6500);
  f.sheet=page.locator("#summary-sheet");
  f.play=page.locator("#player-sheet");
  f.entry=page.locator(".ai-entry");
  f.button=(label)=>f.sheet.getByRole("button",{name:label,exact:true});
  f.open=async(n=id)=>{
    await page.goto(f.base+"/#/a/"+n);
    await f.entry.getByText(/点击实时生成/).waitFor();
  };
  return f;
}

test("one explicit live click streams before completion, reopens after verification, then refreshes on demand",async t=>{
  const f=await fixture(t,{width:340});
  await f.open();
  assert.equal(f.generated,0);
  f.delayed=true;
  await f.entry.click();
  await f.sheet.locator(".sum-lead",{hasText:"3.8%"}).waitFor();
  assert.equal(await f.button("听摘要").count(),0);
  await f.button("关闭摘要").click();
  await f.entry.click();
  f.delayed=false;f.release();
  await f.button("听摘要").waitFor();
  assert.equal(f.generated,1);
  await f.button("关闭摘要").click();
  await f.entry.click();
  await f.button("听摘要").waitFor();
  assert.equal(f.generated,1);assert.equal(f.checks,1);
  assert(!await f.page.evaluate(s=>[localStorage,sessionStorage].some(store=>JSON.stringify(store).includes(s)),"3.8%"));
  assert(await f.sheet.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await f.button("重新生成").click();
  await f.button("听摘要").waitFor();
  assert.equal(f.generated,2);
  await f.page.reload();
  await f.entry.waitFor();
  assert.equal(f.generated,2);
});

test("X local upgrade link keeps reader type and original version, without credentials",()=>{
  const run={item:{id,platform:"x",version:2},live:true,errorCode:"retention_not_allowed"};
  for (const port of [4173,4183,4184]) {
    assert.equal(alternateXReader("http://127.0.0.1:"+port,run),"http://127.0.0.1:4186/#/a/"+id+"/v/2");
  }
  assert.equal(alternateXReader("http://localhost:4180",run),"http://localhost:4187/#/a/"+id+"/v/2");
  for(const origin of ["http://localhost:4187","https://example.invalid","http://127.0.0.1:4186"]){
    assert.equal(alternateXReader(origin,run),null);
  }
  for(const override of [{live:false},{errorCode:"summary_export_denied"},{item:{...run.item,platform:"wechat"}},
    {item:{...run.item,id:"../"}}]){
    assert.equal(alternateXReader("http://127.0.0.1:4173",{...run,...override}),null);
  }
});

test("old video readers open only the same article and preserve the original identity mode",()=>{
  const item={id,platform:"douyin",version:1,blocks:[{type:"video"}]};
  for (const port of [4173,4183,4184]){
    assert.equal(alternateVideoReader("http://127.0.0.1:"+port,item),"http://127.0.0.1:4186/#/a/"+id+"/v/1");
  }
  for (const port of [4180,4185]){
    assert.equal(alternateVideoReader("http://localhost:"+port,item),"http://localhost:4187/#/a/"+id+"/v/1");
  }
  assert.equal(alternateVideoReader("http://127.0.0.1:4184",{...item,blocks:[]}),null);
  assert.equal(alternateVideoReader("http://127.0.0.1:4184",{...item,id:"../"}),null);
  assert.equal(alternateVideoReader("http://127.0.0.1:4186",item),null);
  assert.equal(alternateVideoReader("http://localhost:4187",item),null);
});

test("X approval is explicit, per request, and never repeated on reopen",async t=>{
  const f=await fixture(t,{width:320,xPlan:{visual_ms:null,video_mode:"original_mp4"}});
  await f.open();
  assert(!f.request);
  await f.entry.click();
  await f.button("仅本次生成").waitFor();
  await f.sheet.getByText(/GLM-5.3-Flash.*完整原视频.*音轨.*字幕/).waitFor();
  await f.sheet.getByText(/DeepSeek Flash.*4 张原图.*视频分析结果/).waitFor();
  assert(await f.sheet.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  assert.equal(f.generated,0);
  const before=f.request;
  await f.button("关闭摘要").click();
  await f.entry.click();await f.button("仅本次生成").waitFor();
  assert.notEqual(f.request,before);
  assert.equal(f.generated,0);
  await f.button("仅本次生成").click();await f.button("听摘要").waitFor();
  assert.equal(f.generated,1);
  await f.button("关闭摘要").click();await f.entry.click();await f.button("听摘要").waitFor();
  assert.equal(f.checks,1);
  await f.button("重新生成").click();await f.button("仅本次生成").waitFor();
  assert.equal(f.generated,1);
  assert(!await f.page.evaluate(()=>[localStorage,sessionStorage].some(s=>JSON.stringify(s).includes("cccccccc-cccc-8ccc-8ccc-cccccccccccc"))));
  await f.page.reload();await f.entry.waitFor();
  assert.equal(f.generated,1);
});

test("X omits GLM when reusing transcripts and rejects mismatched consent scopes",async t=>{
  const plan={reused_videos:1};
  const f=await fixture(t,{xPlan:plan});
  await f.open();await f.entry.click();
  await f.sheet.getByText(/已有视频解析结果.*不上传视频/).waitFor();
  assert.equal(await f.sheet.getByText(/GLM/).count(),0);
  await f.button("关闭摘要").click();
  plan.visual_ms=18000;
  await f.entry.click();await f.sheet.locator(".fail-icon").waitFor();
  assert.equal(await f.button("仅本次生成").count(),0);
  assert.equal(f.generated,0);
});

test("full MP4 consent covers other sources and separates speech from visible captions",async t=>{
  const plan={visual_ms:null,video_mode:"original_mp4"};
  const f=await fixture(t,{xPlan:plan,platform:"douyin",videoInfo:{
    videos:1,video_total:1,coverage:"视频语音未覆盖",visual_model:"glm-5.3-flash",
    video_input:{mode:"original_mp4",audio_track:true,visual:true,captions:true,speech:false}
  }});
  await f.open();await f.entry.click();
  await f.sheet.getByText(/仅为当前文章生成摘要/).waitFor();
  await f.sheet.getByText(/GLM-5.3-Flash.*完整原视频/).waitFor();
  assert.equal(f.generated,0);
  await f.button("仅本次生成").click();
  await f.sheet.locator(".sum-material",{hasText:/视频 1\/1.*GLM 原片分析.*画面、字幕.*视频语音未覆盖/}).waitFor();
  assert.equal(f.generated,1);
  plan.visual_ms=0;
  await f.button("重新生成").click();await f.sheet.locator(".fail-icon").waitFor();
  assert.equal(f.generated,1);
});

test("spoken live text is signed and never uses saved narration, replays or automatic next billing",async t=>{
  const f=await fixture(t);
  await f.open();await f.entry.click();
  await f.button("听摘要").click();
  await f.play.locator(".p-summary .sum-lead",{hasText:lead}).waitFor();
  await f.page.waitForFunction(()=>document.querySelector("#player-sheet .controls .play").getAttribute("aria-label")==="暂停");
  await f.play.locator(".voice",{hasText:"Dylan"}).click();
  await f.page.waitForFunction(()=>document.querySelector("#player-sheet .controls .play").getAttribute("aria-label")==="暂停");
  assert.deepEqual(f.speech,["Serena","Dylan"]);
  await f.play.getByRole("button",{name:"收起播放器"}).click();
  await f.button("听摘要").waitFor();
  assert.equal(f.generated,1);
  assert(f.checks>=4);
});

test("a stale receipt cannot silently initiate another paid call",async t=>{
  const f=await fixture(t);
  await f.open();await f.entry.click();await f.button("听摘要").waitFor();
  await f.button("关闭摘要").click();
  f.revoke=true;
  await f.entry.click();
  await f.sheet.getByText("该来源未授权摘要用途").waitFor();
  assert.equal(await f.sheet.locator(".sum-lead").count(),0);
  assert.equal(await f.button("重新生成").count(),0);
  assert.equal(f.generated,1);
});

test("a stop cancels the stream and a bad final digest cannot be spoken",async t=>{
  const f=await fixture(t);
  f.delayed=true;await f.open();await f.entry.click();
  await f.sheet.locator(".sum-lead",{hasText:"3.8%"}).waitFor();
  await f.button("停止生成").click();
  await f.button("重新生成").waitFor();
  assert.equal(await f.button("听摘要").count(),0);
  f.delayed=false;f.bad=true;
  await f.button("重新生成").click();
  await f.sheet.getByText("生成中断，未收到完整摘要").waitFor();
  assert(f.stopped);
  assert.equal(await f.button("听摘要").count(),0);
  assert.equal(f.generated,2);
});

test("unreadable article playback never chooses a cloud summary in the background",async t=>{
  const f=await fixture(t);
  await f.open(other);
  await f.page.getByRole("button",{name:"听这篇文章"}).click();
  await f.play.getByText("暂无可朗读的正文，请点 AI 摘要后再听").waitFor();
  assert.equal(f.generated,0);
  assert.deepEqual(f.speech,[]);
});

test("invalid source, extra fields and forged speech are rejected before dispatch",async t=>{
  const f=await fixture(t);
  const valid={action:"generate",content_id:id,version:1,request_id:randomUUID()};
  async function send(body,headers={}){
    const r=await fetch(f.base+"/bridge/summary/live",{method:"POST",headers:{origin:f.base,"content-type":"application/json","x-summary-intent":"reader",...headers},body:JSON.stringify(body)});
    return r.status;
  }
  assert.equal(await send(valid,{origin:"https://untrusted.invalid"}),403);
  assert.equal(await send(valid,{"x-summary-intent":""}),403);
  assert.equal(await send(valid,{authorization:"Bearer fixture"}),403);
  for(const extra of [{version:0},{version:true},{model:"external"},{url:"https://invalid.example"},{text:"bad"},{content_id:"other"}]){
    assert.equal(await send({...valid,...extra}),422);
  }
  assert.equal(await send({...valid,confirm_id:randomUUID()}),422);
  assert.equal(await send({...valid,video:true}),422);
  assert.equal(await send({action:"speak",receipt,content_id:id,version:1,summary:"forged",voice:"Dylan"}),409);
  assert.deepEqual(f.speech,[]);
  assert.equal(f.generated,0);
});

test("member reader validates session and CSRF before passing one scoped stream to the private service",async t=>{
  let calls=0;
  const privateURL=await start(t,createServer(async(req,res)=>{
    const h=req.headers;
    res.setHeader("Content-Type","application/json");
    if(req.url==="/v1/auth/session") {
      if(h.cookie!=="tang_session=demo"){ res.writeHead(401);return res.end("{}"); }
      return res.end(JSON.stringify({session_id:"session",csrf_token:"token"}));
    }
    assert.equal(req.url,api);
    assert.equal(h.cookie,"tang_session=demo");
    assert.equal(h["x-session-id"],"session");
    assert.equal(h["x-csrf-token"],"token");
    assert.equal(h["x-live-key"],key);
    assert.equal(h["x-live-reader"],"member");
    assert.equal(h.origin,privateURL);
    let content="";for await (const chunk of req) content+=chunk;
    assert.deepEqual(JSON.parse(content),{action:"verify",receipt});
    calls++;
    res.end(JSON.stringify({version:1,summary_sha256:sha,speech:false}));
  }));
  const reserve=createServer().listen(0,"127.0.0.1");await once(reserve,"listening");
  const port=reserve.address().port;await new Promise(resolve=>reserve.close(resolve));
  const {spawn}=await import("node:child_process");
  const proc=spawn(process.execPath,["scripts/serve-members.mjs"],{env:{SystemRoot:process.env.SystemRoot,
    MEMBER_LOCAL:"1",MEMBER_PORT:String(port),MEMBER_UPSTREAM:privateURL,READER_SUMMARY:"live",
    DP_LIVE_READER_KEY:key,DP_LIVE_READER_URL:privateURL},windowsHide:true});
  t.after(()=>proc.kill());
  await Promise.race([once(proc.stdout,"data"),once(proc,"exit").then(()=>{throw Error("gateway exited")})]);
  const base="http://localhost:"+port;
  const headers={origin:base,cookie:"tang_session=demo; unrelated=no","x-session-id":"session",
    "x-csrf-token":"token","x-summary-intent":"reader","content-type":"application/json"};
  const reply=async override=>fetch(base+"/bridge/summary/live",{method:"POST",headers:{...headers,...override},
    body:JSON.stringify({action:"verify",content_id:id,version:1,receipt})});
  assert.equal((await reply({cookie:""})).status,401);
  assert.equal((await reply({"x-csrf-token":"wrong"})).status,403);
  assert.equal((await reply({"x-session-id":""})).status,401);
  assert.equal((await reply({origin:"https://other.invalid"})).status,403);
  assert.equal(calls,0);
  const html=await (await fetch(base+"/",{headers})).text();
  assert(html.includes('name="reader-summary" content="live"')&&!html.includes(key));
  const response=await reply({});
  assert.equal(response.status,200);
  assert.equal((await response.json()).speech,false);
  assert.equal(calls,1);
});
