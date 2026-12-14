import { strict as assert } from "node:assert";
import { test } from "node:test";
import { createServer } from "node:http";
import { once } from "node:events";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { createMobileServer } from "../../scripts/serve-mobile.mjs";
import { createPcServer } from "../../scripts/serve-pc.mjs";
import { analysisRoute } from "../../scripts/analysis-routes.mjs";

const id=randomUUID(), path="/v2/contents/"+id+"/versions/3/analysis", get=path+"?target=summary";
const payload={target:"summary",action:"generate",execution:"local_only",max_cost_cny:"0.00",allow_partial:true,operation_id:randomUUID(),expected_plan_hash:"d".repeat(64)};
async function start(t,server) {
  server.listen(0,"127.0.0.1");
  await once(server,"listening");
  t.after(()=>{server.closeAllConnections();server.close()});
  return "http://127.0.0.1:"+server.address().port;
}
function post(origin,body=payload,headers={}) {
  return {method:"POST",headers:{"Content-Type":"application/json",Origin:origin,...headers},body:JSON.stringify(body)};
}
test("routes require exact UUID, version, target, allowed cursor, method and claim",()=>{
  const check=(s,m="GET")=>analysisRoute(new URL(s,"http://localhost"),m);
  assert.equal(check(get),200);
  assert.equal(check(path+"/estimate?target=summary&action=retry_failed"),200);
  assert.equal(check(path+"/jobs/"+id+"/cancel","POST"),200);
  const ref=path+"/revisions/"+id+"/evidence?claim_id="+"a".repeat(64);
  assert.equal(check(ref+"&after=1&limit=20"),200);
  for(const route of [ref+"&limit=101",get+"&target=video",get+"&model=x",get.replace("/3/","/0/"),path+"/all",path+"/jobs"]) assert.notEqual(check(route),200);
});
test("desktop uses explicit server member only, denies cross-origin and paid submissions",async t=>{
  const seen=[];
  const upstream=await start(t,createServer((req,res)=>{seen.push([req.method,req.headers.authorization]);res.end("{}")}));
  const pc=await start(t,createPcServer({fusion:true,token:"synthetic",upstream}));
  const disabled=await start(t,createPcServer({fusion:true,upstream}));
  assert.equal((await fetch(disabled+get)).status,404);
  assert.equal((await fetch(pc+get)).status,200);
  assert.equal((await fetch(pc+path+"/jobs",post("http://other"))).status,403);
  for(const change of [{execution:"cloud"},{target:"images"},{model:"any"},{max_cost_cny:"1.00"}])
    assert.equal((await fetch(pc+path+"/jobs",post(pc,{...payload,...change}))).status,422);
  assert.equal((await fetch(pc+path+"/jobs",post(pc))).status,200);
  assert.deepEqual(seen,[["GET","Bearer synthetic"],["POST","Bearer synthetic"]]);
  const voice=pc+path+"/revisions/"+id+"/speech", valid={voice:"Serena",expected_revision_id:id,expected_summary_sha256:"1".repeat(64)};
  assert.equal((await fetch(voice,post(pc,valid))).status,200);
  assert.equal((await fetch(voice,post(pc,{...valid,text:"forbidden"}))).status,422);
  assert.equal((await fetch(voice,post(pc,{...valid,expected_revision_id:randomUUID()}))).status,422);
  assert.equal((await fetch(voice+"/"+id)).status,200);
});
test("mobile preview does not borrow shared identity",async t=>{
  const upstream=await start(t,createServer((req,res)=>res.end(req.headers.authorization)));
  const open=await start(t,createMobileServer({upstream,fusion:true}));
  const shared=await start(t,createMobileServer({upstream,fusion:true,previewToken:"sample"}));
  assert.equal((await fetch(shared+get)).status,404);
  assert.equal((await fetch(open+get)).status,401);
  assert.equal(await (await fetch(open+get,{headers:{Authorization:"Bearer mock"}})).text(),"Bearer mock");
});
test("member gateway forwards only current session and bridges scoped revision",async t=>{
  const seen=[];
  const upstream=await start(t,createServer((req,res)=>{
    seen.push([req.url,req.headers.cookie,req.headers["x-csrf-token"]]);
    res.end(JSON.stringify(req.url==="/v1/auth/session"?{csrf_token:"fake"}:{origin:"simulation",version:3,published:{origin:"simulation",revision_id:id,summary:"合成文稿"}}));
  }));
  const reserve=createServer().listen(0,"127.0.0.1");await once(reserve,"listening");
  const port=reserve.address().port;await new Promise(resolve=>reserve.close(resolve));
  const proc=spawn(process.execPath,["scripts/serve-members.mjs"],{env:{SystemRoot:process.env.SystemRoot,MEMBER_LOCAL:"1",MEMBER_PORT:String(port),MEMBER_UPSTREAM:upstream,READER_FUSION:"simulation"},windowsHide:true});
  t.after(()=>proc.kill());
  await Promise.race([once(proc.stdout,"data"),once(proc,"exit").then(()=>{throw Error("gateway exited")})]);
  const base="http://localhost:"+port,headers={Cookie:"other=skip; tang_session=fixture","x-session-id":"test","x-csrf-token":"fake"};
  assert.equal((await fetch(base+get)).status,401);
  assert.equal((await fetch(base+path+"/jobs",post(base,payload,{...headers,"x-csrf-token":""}))).status,403);
  assert.equal((await fetch(base+path+"/jobs",post(base,payload,headers))).status,200);
  assert.deepEqual(seen[0],[path+"/jobs","tang_session=fixture","fake"]);
  const data=await (await fetch(base+"/bridge/summary/stream",post(base,{content_id:id,version:3,target:"summary"},headers))).text();
  const events=data.trim().split("\n").map(line=>JSON.parse(line));
  assert.deepEqual(events.map(e=>e.type),["stage","material","delta","done"]);
  assert.equal(events.at(-1).revision_id,id);
  assert.equal(seen.at(-1)[0],get);
});

test("G7 manual member gateway only accepts version-bound plans and explicit confirmation",async t=>{
  const seen=[];
  const upstream=await start(t,createServer((req,res)=>{seen.push(req.url);res.end("{}")}));
  const pc=await start(t,createPcServer({manual:true,token:"synthetic",upstream}));
  const shared=await start(t,createMobileServer({manual:true,previewToken:"sample",upstream}));
  const old=await start(t,createPcServer({fusion:true,token:"synthetic",upstream}));
  const root=path+"/manual",options={pages:[9],clips:[],allow_partial:true,action:"generate"};
  assert.equal((await fetch(shared+root)).status,404);
  assert.equal((await fetch(old+root)).status,404);
  assert.equal((await fetch(pc+get)).status,404);
  assert.equal((await fetch(pc+root)).status,200);
  assert.equal((await fetch(pc+root+"/estimate",post(pc,options))).status,200);
  const body={options,operation_id:id,expected_plan_hash:"b".repeat(64),max_cost_cny:"0.470000",confirm_paid:true};
  for(const bad of [{confirm_paid:false},{api_key:"no"},{options:{...options,url:"https://bad.invalid"}},
    {options:{clips:[{type:"video",object_id:id,sha256:"a".repeat(64),start_ms:0,end_ms:18001}]}}]){
    assert.equal((await fetch(pc+root+"/jobs",post(pc,{...body,...bad}))).status,422);
  }
  assert.equal((await fetch(pc+root+"/jobs",post("http://other",body))).status,403);
  assert.equal((await fetch(pc+root+"/jobs",post(pc,body))).status,200);
  assert.equal((await fetch(pc+root+"/jobs/"+id+"/cancel",post(pc,{}))).status,200);
  assert.equal((await fetch(pc+root+"/revisions/"+id+"/evidence?number=1&number=1")).status,400);
  assert.deepEqual(seen,[root,root+"/estimate",root+"/jobs",root+"/jobs/"+id+"/cancel"]);
});

test("G7 independent mobile member requires session and CSRF, ignores unrelated cookies",async t=>{
  const seen=[];
  const upstream=await start(t,createServer((req,res)=>{
    seen.push([req.url,req.headers.cookie,req.headers["x-csrf-token"]]);res.end("{}");
  }));
  const reserve=createServer().listen(0,"127.0.0.1");await once(reserve,"listening");
  const port=reserve.address().port;await new Promise(resolve=>reserve.close(resolve));
  const proc=spawn(process.execPath,["scripts/serve-members.mjs"],{env:{SystemRoot:process.env.SystemRoot,
    MEMBER_LOCAL:"1",MEMBER_PORT:String(port),MEMBER_UPSTREAM:upstream,READER_FUSION:"manual"},windowsHide:true});
  t.after(()=>proc.kill());
  await Promise.race([once(proc.stdout,"data"),once(proc,"exit").then(()=>{throw Error("gateway exited")})]);
  const base="http://localhost:"+port,route=path+"/manual/estimate";
  const headers={Cookie:"other=skip; tang_session=fixture","x-session-id":"test","x-csrf-token":"fake"};
  assert.equal((await fetch(base+route,post(base,{}))).status,401);
  assert.equal((await fetch(base+route,post(base,{},{...headers,"x-csrf-token":""}))).status,403);
  assert.equal((await fetch(base+route,post(base,{},headers))).status,200);
  assert.deepEqual(seen,[[route,"tang_session=fixture","fake"]]);
});
