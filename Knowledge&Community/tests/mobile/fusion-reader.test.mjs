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

export async function setup(t,pc=false) {
  const browser=await chromium.launch({headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:pc?1366:390,height:844},serviceWorkers:"block"});
  page.setDefaultTimeout(4000);
  const errors=[],calls=[],fixture={state:structuredClone(state),page,errors,calls};
  page.on("pageerror",err=>errors.push(err.message));
  await page.route("**/*",async route=>{
    const request=route.request(),url=new URL(request.url()),p=url.pathname;
    if(url.origin!=="http://127.0.0.1:40400") return route.abort();
    if(p==="/") return route.fulfill({contentType:"text/html",body:'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="reader-fusion" content="simulation"><link rel="stylesheet" href="'+(pc?"/pc.css":"/mobile/app.css")+'"></head><body><main id="root" style="height:100vh"><section id="page-article"><p data-pid="p1">'+text+'</p><button id="opener">摘要</button></section></main><dialog class="sheet" id="summary-sheet"></dialog></body></html>'});
    if(/^\/(mobile\/)?[a-z-]+\.(css|mjs)$/.test(p)) {
      const file=new URL("../../web/"+(p.startsWith("/mobile/")?p.slice(1):"pc/"+p.slice(1)),import.meta.url);
      return route.fulfill({contentType:p.endsWith(".mjs")?"text/javascript":"text/css",body:await readFile(file)});
    }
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
