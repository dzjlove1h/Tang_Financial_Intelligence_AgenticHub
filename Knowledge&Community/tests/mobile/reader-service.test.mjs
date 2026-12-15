import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import test from "node:test";
import { gatewayEnv, readerKey, supervise } from "../../scripts/reader-service.mjs";

const key = "b".repeat(64);
const feed = "a".repeat(64);
const health = {status:"ready", manual:true, persistent:false};
const details = 'true true [{"HostIp":"127.0.0.1","HostPort":"18771"}]\r\n' +
  'DP_LIVE_READER_KEY='+key+'\r\nDP_LIVE_SUMMARY=manual\r\n';

test("require the current read-only loopback container and manual health response",()=>{
  assert.equal(readerKey(details,health),key);
  for (const [from,to] of [["18771","18770"],["127.0.0.1","0.0.0.0"],["true true","true false"],
    ["manual","automatic"],[key,"invalid"],[key,key+"\nDP_LIVE_READER_KEY="+feed]]) {
    assert.throws(()=>readerKey(details.replace(from,to),health),/configuration/);
  }
  for(const patch of [{status:"offline"},{manual:false},{persistent:true},{persistent:null}]) {
    assert.throws(()=>readerKey(details,{...health,...patch}),/configuration/);
  }
});

test("only the operator gets the feed key and neither process inherits model or debug settings",()=>{
  const unsafe = { Path:"example", MOBILE_PREVIEW_TOKEN:"token", DP_MOBILE_FEED_KEY:feed,
    DP_LOCAL_DEV_MEMBER:"dev", READER_FUSION:"manual", NODE_OPTIONS:"unsafe", GLM_API_KEY:"cloud" };
  const local = gatewayEnv("mobile",key,feed,unsafe);
  const signedIn = gatewayEnv("members",key,feed,unsafe);
  for(const env of [local,signedIn]){
    assert.equal(env.READER_SUMMARY,"live");
    assert.equal(env.DP_LIVE_READER_URL,"http://127.0.0.1:18771");
    assert.deepEqual(Object.keys(env).filter(k => k in unsafe && k!=="DP_MOBILE_FEED_KEY"),["Path"]);
  }
  assert.equal(signedIn.MEMBER_PORT,"4187");
  assert.equal(signedIn.MEMBER_LOCAL,"1");
  assert.ok(!signedIn.DP_MOBILE_FEED_KEY && !signedIn.MOBILE_LOCAL_FEED_URL);
  assert.equal(local.MOBILE_PORT,"4186");
  assert.equal(local.DP_MOBILE_FEED_KEY,feed);
  assert.throws(()=>gatewayEnv("mobile",key,"bad"),/configuration/);
});

test("supervision waits for an occupied port and Docker, replaces only exited workers with bounded backoff",async()=>{
  let cycles=0, launches=0;
  const waits=[];
  await supervise(4186,async()=>{
    launches++;
    if (launches===1) throw new Error("Docker not ready");
    const child=new EventEmitter();
    setImmediate(()=>child.emit(launches===2?"error":"exit"));
    return child;
  },{running:()=>cycles<9,busy:async port=>{
    assert.equal(port,4186);
    return cycles++===0;
  }, sleep:async ms=>waits.push(ms)});
  assert.equal(launches,8);
  assert.deepEqual(waits,[15000,1500,3000,6000,12000,24000,30000,30000,30000]);
});
