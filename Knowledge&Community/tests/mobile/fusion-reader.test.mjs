import assert from "node:assert/strict";
import { test } from "node:test";
import { createRequire } from "node:module";
import { readFile } from "node:fs/promises";
import { randomUUID } from "node:crypto";
const require=createRequire(import.meta.url);
const {chromium}=require(process.env.MOBILE_PLAYWRIGHT||"playwright");
const id=randomUUID(), rev=randomUUID(), media=randomUUID(), video=randomUUID();
const path="/v2/contents/"+id+"/versions/2";
const text="原文称收入增长 3.8%。";
const article={id,version:2,title:"出口订单与汇率风险",author_name:"合成研究组",platform:"wechat",published_at:"2026-12-14T00:00:00Z",
 content_blocks:[{type:"paragraph",id:"p1",text,style:"body"},...[[media,"image"],[video,"video"]].map(([k,type])=>({type,media_id:k,availability:"ready",url:path+"/media/"+k}))]};
const kinds=["reported_fact","author_view","key_metric","investment_logic","risk","uncertainty"];
const claims=kinds.map((type,i)=>({type,text:[text,"作者认为订单将回暖。","收入 1,200 万元。","出口回暖带动订单。","汇率风险上升。","<img src=x> 待更新"][i],
  claim_id:String(i).repeat(64),uncertainty:i===5?"原表待更新":null,evidence_ids:["a","b","c"]}));
const coverage={state:"partial",text:{included:1,declared:1},images:[{ordinal:2,page_no:9,included:false},{ordinal:3,availability:"excluded"}],
 videos:[{ordinal:4,included:true,coverage:{duration_ms:548400,frames:{frames:12,last_frame_ms:41000,gaps_ms:[[41000,548400]]},audio:{decoded_ms:548400},reused_units:4}}],
 gaps:[{ordinal:2,reason:"missing"}]};
const state={target:"summary",version:2,origin:"simulation",capabilities:{generate:true,cloud:false},generation:{state:"failed"},
 published:{origin:"simulation",revision_id:rev,claims,sections:Object.fromEntries(claims.map(c=>[c.type,[c.claim_id]])),summary:text,
 published_at:"2026-12-14T02:00:00Z",model_revision:"simulated-finance-v1",prompt_version:"finance-sourced-v1",upgrade_available:true,coverage_detail:coverage},
 coverage_detail:coverage};

export async function setup(t,pc=false,manual=false,legacyOrder=false) {
  const browser=await chromium.launch({headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:pc?1366:390,height:844},serviceWorkers:"block"});
  page.setDefaultTimeout(4000);
  const errors=[],calls=[],fixture={state:manual?manualState():structuredClone(state),page,errors,calls};
  if(legacyOrder)fixture.state.images.find(p=>p.page_no===9).object_id=media;
  page.on("pageerror",err=>errors.push(err.message));
  await page.route("**/*",async route=>{
    const request=route.request(),url=new URL(request.url()),p=url.pathname;
    if(url.origin!=="http://127.0.0.1:40400") return route.abort();
    if(p==="/") return route.fulfill({contentType:"text/html",body:'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="reader-fusion" content="'+(manual?"manual":"simulation")+'"><link rel="stylesheet" href="'+(pc?"/pc.css":"/mobile/app.css")+'"></head><body><main id="root" style="height:100vh"><section id="page-article"><p data-pid="p1">'+text+'</p><button id="opener">摘要</button></section></main><dialog class="sheet" id="summary-sheet"></dialog></body></html>'});
    if(/^\/(mobile\/)?[a-z-]+\.(css|mjs)$/.test(p)) {
      const file=new URL("../../web/"+(p.startsWith("/mobile/")?p.slice(1):"pc/"+p.slice(1)),import.meta.url);
      return route.fulfill({contentType:p.endsWith(".mjs")?"text/javascript":"text/css",body:await readFile(file)});
    }
    if(/^\/assets\/[a-z0-9-]+\.svg$/.test(p))return route.fulfill({contentType:"image/svg+xml",body:await readFile(new URL("../../web/pc"+p,import.meta.url))});
    if(p==="/v2/contents/"+id||p===path) return route.fulfill({json:article});
    if(p.startsWith(path+"/analysis")){
      calls.push([p+url.search,request.method()]);
      if(fixture.intercept && await fixture.intercept(route,p,request,url)) return;
      return route.fulfill({status:fixture.code||200,json:fixture.state});
    }
    if(p==="/bridge/summary/stream") return route.fulfill({contentType:"application/x-ndjson",body:[{type:"material",legacy:true,version:2,coverage:"partial"},{type:"delta",text:"旧版正式文稿"},{type:"done",version:2,summary_sha256:"a".repeat(64)}].map(r=>JSON.stringify(r)).join("\n")});
    if(p.endsWith("/media/"+media))return route.fulfill({contentType:"image/svg+xml",body:'<svg xmlns="http://www.w3.org/2000/svg" width="320" height="200"><text x="10" y="55">3.8%</text></svg>'});
    return route.fulfill({status:404,body:""});
  });
  await page.goto("http://127.0.0.1:40400/");
  await page.evaluate(async ({pc,id,media,video,path,text})=>{
    if(pc) return (await import("/reading.mjs")).reader(document.querySelector("#root"),id);
    const {createSummary}=await import("/mobile/summary.mjs");
    const model=createSummary(document.querySelector("dialog"),{});
    const opener=document.querySelector("#opener");
    opener.onclick=()=>model.open({id,version:2,title:"出口订单与汇率风险",platform:"wechat",author:"合成研究组",blocks:[
      {type:"paragraph",id:"p1",text},...[[media,"image"],[video,"video"]].map(([k,type])=>({type,mediaId:k,availability:"ready",url:path+"/media/"+k}))]});
    opener.focus();opener.click();
  },{pc,id,media,video,path,text});
  await page.locator(".fx-lead").waitFor();
  return fixture;
}

for(const pc of [false,true]) test("E2 "+(pc?"desktop margin":"mobile drawer")+" renders claims, missing pages and failed refresh without writes",async t=>{
  const {page,calls,errors}=await setup(t,pc);
  assert.equal(await page.locator(".fx-claim").count(),6);
  assert.equal(await page.locator(".fx-claim img").count(),0);
  assert.match(await page.locator(".fx-panel").innerText(),/更新失败/);
  await page.locator(".fx-panel summary").click();
  const view=await page.locator(".fx-panel").innerText();
  for(const s of ["图 9","已排除 1","09:08","00:41","待核","1,200 万元","模拟预览"])assert.ok(view.includes(s),s);
  assert.ok(await page.locator(".fx-panel").evaluate(n=>n.scrollWidth<=n.clientWidth+1));
  assert.deepEqual(calls,[[path+"/analysis?target=summary","GET"]]);
  assert.deepEqual(errors,[]);
});
test("E2 rechecking a revoked or different version removes all claims",async t=>{
  const f=await setup(t);
  f.state.version=9;
  await f.page.getByText("重新读取").click();
  await f.page.locator(".fx-lead").waitFor({state:"detached"});
  f.code=403;
  await f.page.getByText("重新读取").click();
  await f.page.getByText("当前版本的预览不可访问").waitFor();
  assert.equal(await f.page.locator(".fx-claim").count(),0);
});
test("E2 explicit legacy path still reads the published summary",async t=>{
  const {page}=await setup(t);
  await page.getByText("查看正式摘要").click();
  await page.getByText("旧版正式文稿").waitFor();
  await page.getByText("听摘要").waitFor();
  assert.equal(await page.locator(".fx-panel").count(),0);
});

import {execFileSync} from "node:child_process";

for(const pc of [false,true])test("E3 "+(pc?"desktop":"mobile")+" anchors, original image region, seek and focus restoration",async t=>{
  const raw=execFileSync("docker",["run","--rm","--network","none","--pull","never","--entrypoint","python",
    "tang-data-platform-media:020c-test","-c","import subprocess,sys;subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=white:s=128x96:r=4','-t','3','-c:v','libvpx','/tmp/test.webm'],check=True);sys.stdout.buffer.write(open('/tmp/test.webm','rb').read())"]);
  const f=await setup(t,pc),p=f.page;
  await p.route("**/media/"+video,r=>{
    const range=r.request().headers().range,start=Number(range?.match(/bytes=(\d+)-/)?.[1]||0);
    return r.fulfill({status:range?206:200,headers:{"Accept-Ranges":"bytes",...(range&&{"Content-Range":"bytes "+start+"-"+(raw.length-1)+"/"+raw.length})},contentType:"video/webm",body:raw.subarray(start)});
  });
  f.intercept=async(route,path,req,url)=>{
    if(!path.endsWith("/evidence")) return false;
    assert(path.endsWith("/revisions/"+rev+"/evidence"));
    await route.fulfill({json:{revision_id:rev,claim_id:url.searchParams.get("claim_id"),next_after:null,items:[
      {kind:"paragraph",id:"a",text,location:{paragraph_id:"p1"}},
      {kind:"image",id:"b",text:"图中数据",location:{page_no:3,object_id:media,bbox:[0.1,0.1,0.6,0.7]}},
      {kind:"subtitle",id:"c",text:"字幕",location:{object_id:video,start_ms:1200,end_ms:1600}}]}});
    return true;
  };
  const trigger=p.getByText("出处 3").first();
  await trigger.click();
  await p.getByText("查看原图").click();
  await p.waitForFunction(()=>document.querySelector(".fx-image img")?.naturalWidth===320);
  assert.equal(await p.locator(".fx-image span").evaluate(n=>n.style.width),"50%");
  await p.getByText("跳到 00:01").click();
  await p.waitForFunction(()=>Math.abs(document.querySelector(".fx-source video")?.currentTime-1.2)<0.01).catch(async e=>{
    console.log(await p.locator(".fx-source").last().evaluate(n=>{const v=n.querySelector("video");return [n.textContent,v?.duration,v?.currentTime,v?.readyState,v?.seekable.length]}));throw e
  });
  await p.getByText("返回摘要").click();
  assert(await trigger.evaluate(n=>document.activeElement===n));
  await trigger.click();
  await p.getByText("定位原段").click();
  await p.locator('[data-pid="p1"].fx-anchor').waitFor();
  assert.deepEqual(f.errors,[]);
});

test("E3 no invented destinations for mismatched evidence",async t=>{
  const f=await setup(t);
  f.intercept=async r=>{await r.fulfill({json:{revision_id:randomUUID(),items:[{text:"不应泄漏的引文"}]}});return true};
  await f.page.getByText("出处 3").first().click();
  await f.page.getByText("引用暂不可用").waitFor();
  assert.doesNotMatch(await f.page.locator("body").innerText(),/不应泄漏/);
});
test("E3 quote, explicit retry, wait, cancel and old revision",async t=>{
  const f=await setup(t),p=f.page;
  const job=randomUUID(),op=randomUUID(),posts=[];
  f.state.capabilities.retry_failed=true;
  f.intercept=async (route,s,req,url)=>{
    if(s.endsWith("/estimate")){
      assert.equal(url.searchParams.get("action"),"retry_failed");
      await route.fulfill({json:{origin:"simulation",action:"retry_failed",allow_partial:true,cost_ceiling_cny:"0.00",calls_estimate:1,external_calls:0,plan_hash:"e".repeat(64)}});
    }else if(req.method()==="POST"){
      const body=req.postDataJSON();posts.push(body);
      if(s.endsWith("/cancel")){
        assert.equal(body.operation_id,op);f.state.generation={state:"cancelled"};
      }else {
        assert.equal(body.action,"retry_failed");assert.equal(body.max_cost_cny,"0.00");
        assert.equal(body.expected_plan_hash,"e".repeat(64));assert.match(body.operation_id,/^[a-f0-9-]{36}$/);
        f.state.generation={state:"retry_wait",job_id:job,retry_at:new Date(Date.now()+30000).toISOString()};
        f.state.capabilities.cancel_operation_id=op;
      }
      await route.fulfill({status:202,json:{job_id:job}});
    }else return false;
    return true;
  };
  await p.getByText("重新读取").click();
  await p.getByText("重试未完成步骤").click();
  await p.getByText("确认提交").waitFor();assert.equal(posts.length,0);
  await p.getByText("确认提交").click();await p.getByText("取消本次请求").click();
  await p.getByText(/已取消/).waitFor();assert.equal(posts.length,2);
  assert.equal(await p.locator(".fx-lead").textContent(),text);
  assert.deepEqual(f.errors,[]);
});
test("E3 blocked estimate cannot submit a billable route",async t=>{
  const f=await setup(t);
  f.intercept=async r=>{await r.fulfill({json:{origin:"simulation",external_calls:1,cost_ceiling_cny:"0.01"}});return true};
  await f.page.getByText("使用新证据").click();
  await f.page.getByText("返回摘要").waitFor();
  assert.equal(await f.page.getByText("确认提交").count(),0);
  assert.ok(f.calls.every(([,method])=>method==="GET"));
});

import { createHash } from "node:crypto";

function wav() {
  const raw=Buffer.alloc(44+16000*2*4);
  raw.write("RIFF");raw.writeUInt32LE(raw.length-8,4);raw.write("WAVEfmt ",8);
  raw.writeUInt32LE(16,16);raw.writeUInt16LE(1,20);raw.writeUInt16LE(1,22);
  raw.writeUInt32LE(16000,24);raw.writeUInt32LE(32000,28);raw.writeUInt16LE(2,32);
  raw.writeUInt16LE(16,34);raw.write("data",36);raw.writeUInt32LE(raw.length-44,40);
  return raw;
}
for (const pc of [false,true]) test("E4 "+(pc?"desktop":"mobile")+" revision pin, WAV, stop, voice change, stale response",async t=>{
  const f=await setup(t,pc),p=f.page,job=randomUUID(),posted=[];
  assert.equal(await p.locator(".fx-voice").count(),0);
  f.state.capabilities.preview_speech=true;
  f.intercept=async(route,s,req)=>{
    if(!s.includes("/speech"))return false;
    assert(s.includes("/revisions/"+rev+"/speech"));
    if(req.method()==="POST"){
      posted.push(req.postDataJSON());
      if(posted.length===3){await route.fulfill({status:409,json:{detail:"revision_changed"}});return true}
      await route.fulfill({status:202,json:{origin:"simulation",revision_id:rev,job_id:job}});
    }else{
      assert(s.endsWith("/speech/"+job));
      await route.fulfill({contentType:"audio/wav",body:wav()});
    }
    return true;
  };
  await p.getByText("重新读取").click();
  await p.getByText("听模拟摘要").click();
  await p.getByText(/正在播放 · 本地模拟预览/).waitFor();
  await p.getByLabel("模拟摘要音色").selectOption("Dylan");
  await p.getByText("听模拟摘要").click();
  await p.getByText(/正在播放 · 本地模拟预览/).waitFor();
  await p.getByRole("button",{name:"停止",exact:true}).click();
  await p.getByText("听模拟摘要").click();
  await p.getByText(/修订或权限已变化/).waitFor();
  assert.equal(await p.locator(".fx-claim").count(),0);
  assert.deepEqual(posted.map(r=>r.voice),["Serena","Dylan","Dylan"]);
  assert.deepEqual(posted[0],{voice:"Serena",expected_revision_id:rev,expected_summary_sha256:createHash("sha256").update(text).digest("hex")});
  assert.deepEqual(f.errors,[]);
});

for(const pc of [false,true])test("G8 "+(pc?"desktop":"mobile")+" identifies legacy pictures by object, never by display position",async t=>{
  const f=await setup(t,pc,true,true),{page,errors,calls}=f;
  let sent;
  f.intercept=async(route,p,req)=>{
    if(p.endsWith("/evidence")){
      await route.fulfill({json:{number:1,revision_id:rev,items:[{location:f.state.revision.citations[0].sources[0],excerpt:"核对图页"}]}});
      return true;
    }
    if(p.endsWith("/estimate")){sent=req.postDataJSON();await route.fulfill({json:quote});return true}
  };
  const exact=name=>page.getByRole("button",{name,exact:true});
  await exact("查看出处 1").click();
  const caption="阅读图 1 / 解析图 9";
  await page.locator(".fx-source strong").filter({hasText:caption}).waitFor();
  await exact("返回摘要").click();
  await exact("补充材料").click();
  await page.getByLabel(caption,{exact:true}).check();
  const image=page.locator(".fx-page-preview img");
  await image.waitFor();
  assert.equal(await image.getAttribute("src"),path+"/media/"+media+"?variant=thumbnail");
  assert.ok(!calls.some(c=>c[1]==="POST"));
  if(!pc)await page.setViewportSize({width:340,height:730});
  assert.ok(await page.locator(".fx-manual").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await exact("估算费用").click();
  await page.locator(".fx-page-selection").filter({hasText:caption}).waitFor();
  assert.deepEqual(sent.pages,[9]);
  assert.equal(calls.filter(c=>c[1]==="POST").length,1);
  assert.deepEqual(errors,[]);
});

// Manual mode exercises the same desktop reader and mobile summary drawer as the existing E tests.
function manualState() {
  const origin={evidence_id:"e".repeat(64),ordinal:2,kind:"image",page_no:9,object_id:media,quality:"candidate",bbox:[0,0,1,1]};
  return {mode:"manual",version:2,automatic:false,images:[1,2,9].map(page_no=>({page_no,status:"ready",cached:false})),
    videos:[{ordinal:4,status:"ready",object_id:video,sha256:"c".repeat(64),reused:true}],
    video_export:true,image_export:true,speech_available:true,job:null,
    revision:{revision_id:rev,official:false,origin:"manual",summary:text,created_at:"2026-12-14T03:02:00Z",
      coverage_detail:{...coverage,images:[{ordinal:2,page_no:9,included:true}],gaps:[{ordinal:4,reason:"video_partial"}],videos:[{ordinal:4,included:true,coverage:{speech_segments:12,last_speech_ms:548617,
         visual_segments:12,last_visual_ms:41000,subtitle_segments:0,visual_windows:[]}}]},
      citations:[{number:1,type:"key_metric",text,sources:[origin]}]}};
}
const quote={plan_hash:"d".repeat(64),cost_ceiling_cny:"0.470000",estimated_calls:2,models:["deepseek-flash"],
  cached_images:0,reused_videos:1,new_images:1,clips:0,blocked:null};
for(const pc of [false,true])test("G7 "+(pc?"desktop":"mobile")+" manual estimate, confirmation, scope and revocation",async t=>{
  const f=await setup(t,pc,true),{page,calls}=f;
  const manual=path+"/analysis/manual";
  assert.deepEqual(calls,[[manual,"GET"]]);
  const exact=name=>page.getByRole("button",{name,exact:true});
  await page.getByText("查看覆盖与缺口").click();
  await page.getByText(/语音 12 段，末次 09:08/).waitFor();
  await page.getByText(/画面 12 条，末次 00:41/).waitFor();
  await page.getByText("查看覆盖与缺口").click();
  let options,submitted;
  f.intercept=async (route,p,req,url)=>{
    if(p.endsWith("/evidence")){
      assert.equal(url.search,"?number=1");
      await route.fulfill({json:{number:1,revision_id:rev,items:[{location:f.state.revision.citations[0].sources[0],excerpt:"截图列明 3.8%"}]}});return true;
    }
    if(p.endsWith("/estimate")){options=req.postDataJSON();await route.fulfill({json:quote});return true}
    if(p.endsWith("/jobs")){
      submitted=req.postDataJSON();
      f.state.job={job_id:rev,state:"running",step:"image",completed_calls:0,estimated_calls:2};
      await route.fulfill({status:202,json:f.state.job});return true;
    }
  };
  if(process.env.G7_SCREENSHOTS)await page.screenshot({path:process.env.G7_SCREENSHOTS+(pc?"/desktop":"/mobile")+".png"});
  await exact("查看出处 1").click();
  await exact("查看原图").click();
  await page.locator(".fx-image img").waitFor();
  await exact("返回摘要").click();
  await exact("补充材料").click();
  await page.getByLabel("图 9",{exact:true}).check();
  assert.ok(!calls.some(c=>c[1]==="POST"));
  if(!pc)await page.setViewportSize({width:340,height:730});
  assert.ok(await page.locator(".fx-manual").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await exact("估算费用").click();
  await page.getByText("本次预留 ¥0.47").waitFor();
  assert.deepEqual(options.pages,[9]);assert.deepEqual(options.clips,[]);
  assert.equal(submitted,undefined);
  if(process.env.G7_SCREENSHOTS&&!pc)await page.screenshot({path:process.env.G7_SCREENSHOTS+"/quote.png"});
  await exact("确认生成").click();
  await page.getByRole("progressbar").waitFor();
  assert.equal(submitted.max_cost_cny,quote.cost_ceiling_cny);
  assert.equal(submitted.expected_plan_hash,quote.plan_hash);assert.equal(submitted.confirm_paid,true);
  assert.deepEqual(submitted.options,options);
  assert.equal(calls.filter(c=>c[0]===manual+"/jobs").length,1);
  f.code=403;await exact("重新读取").click();
  await page.locator(".fx-lead").waitFor({state:"detached"});
  assert.equal(await page.locator(".fx-claim").count(),0);
  assert.deepEqual(f.errors,[]);
});
test("G7 clip requires opt-in, short interval and server approval",async t=>{
  const f=await setup(t,false,true),{page}=f;
  let options;
  f.intercept=async(route,p,req)=>{
    if(p.endsWith("/estimate")){
      options=req.postDataJSON();
      await route.fulfill({json:{...quote,blocked:"manual_budget_exceeded",clips:1,new_images:0}});return true;
    }
  };
  await page.getByText("补充材料").click();
  await page.getByLabel("补充视频 4 的画面").check();
  await page.getByLabel("结束秒数").fill("20");
  await page.getByText("估算费用").click();
  await page.getByText(/最多选两个片段/).waitFor();
  assert.equal(options,undefined);
  await page.getByLabel("开始秒数").fill("2.2");
  await page.getByText("估算费用").click();
  await page.getByText(/超过本文或当日预算/).waitFor();
  assert.equal(options.clips[0].start_ms,2200);
  assert.equal(options.clips[0].end_ms,20000);
  assert.equal(await page.getByText("确认生成").count(),0);
  assert.ok(!f.calls.some(c=>c[0].endsWith("/jobs")));
  assert.deepEqual(f.errors,[]);
});

test("G7 local Qwen posts only voice and expected revision, stale speech clears the preview",async t=>{
  const f=await setup(t,false,true),p=f.page,job=randomUUID(),requests=[];
  f.intercept=async(route,s,req)=>{
    if(!s.includes("/speech"))return false;
    assert.ok(s.startsWith(path+"/analysis/manual/revisions/"+rev+"/speech"));
    if(req.method()==="POST"){
      requests.push(req.postDataJSON());
      if(requests.length===2){await route.fulfill({status:409,json:{detail:"revision_changed"}});return true}
      await route.fulfill({status:202,json:{origin:"manual",revision_id:rev,job_id:job}});
    }else await route.fulfill({contentType:"audio/wav",body:wav()});
    return true;
  };
  await p.getByText("听预览").click();
  await p.getByText(/正在播放 · 手动分析预览/).waitFor();
  await p.getByLabel("预览朗读音色").selectOption("Dylan");
  await p.getByText("听预览").click();
  await p.getByText(/修订或权限已变化/).waitFor();
  assert.equal(await p.locator(".fx-claim").count(),0);
  assert.deepEqual(requests[0],{voice:"Serena",expected_revision_id:rev,expected_summary_sha256:createHash("sha256").update(text).digest("hex")});
  await p.getByRole("button",{name:"重新读取",exact:true}).click();
  await p.locator(".fx-manual .fx-lead").waitFor();
  assert.deepEqual(f.errors,[]);
});
