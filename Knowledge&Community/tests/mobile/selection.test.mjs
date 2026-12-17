import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { readFile } from "node:fs/promises";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.MOBILE_PLAYWRIGHT || "playwright");

test("range offsets survive clipped heading, rich text, emoji, tables and overlapping annotations", async (t) => {
  const browser=await chromium.launch();
  t.after(()=>browser.close());
  const page=await browser.newPage();
  const module=await readFile(new URL("../../web/mobile/selection.mjs",import.meta.url),"utf8");
  await page.setContent(`<div class="prose"><p data-pid="p1" data-origin="4" data-synthetic="1">…观察<mark>风险</mark></p>
    <figure><figcaption>图注不计入选区</figcaption></figure><ol><li data-pid="p3"><a href="https://example.org/"><b>👩🏽‍💻</b>é</a> 数据</li></ol>
    <table><tr><td data-pid="p4">甲📊增长</td></tr></table></div>`);
  const result=await page.evaluate(async code=>{
    const url=URL.createObjectURL(new Blob([code],{type:"text/javascript"}));
    const {capture,paint}=await import(url);
    URL.revokeObjectURL(url);
    const root=document.querySelector(".prose");
    const input=new Map([["p1","今日晨报观察风险"],["p3","👩🏽‍💻é 数据"],["p4","甲📊增长"]]);
    const selection=getSelection();
    const range=document.createRange();
    range.setStart(root.querySelector("p"),0);
    range.setEnd(root.querySelector("td").firstChild,3);
    selection.addRange(range);
    const group=capture(root,input);
    const a={id:"a",status:"resolved",ranges:group,color:"yellow"};
    const b={id:"b",status:"resolved",ranges:[{paragraph_id:"p3",start:0,end:6}],color:"pink"};
    selection.removeAllRanges();
    paint(root,input,[a,b]);
    const count=root.querySelectorAll("a [data-overlap]").length;
    const first=root.querySelector("b .k-ink").firstChild;
    selection.setBaseAndExtent(first,1,first,3);
    const emoji=capture(root,input);
    selection.removeAllRanges();
    paint(root,input,[b]);
    const remaining=root.querySelectorAll(".k-ink").length;
    paint(root,input,[]);
    return {group,emoji,count,remaining,mark:root.querySelector("mark").textContent,
      href:root.querySelector("a").href,bold:root.querySelector("b").textContent,inks:root.querySelectorAll(".k-ink").length};
  },module);
  assert.deepEqual(result.group.map(r=>[r.paragraph_id,r.start,r.end,r.selected_text]),
    [["p1",4,8,"观察风险"],["p3",0,9,"👩🏽‍💻é 数据"],["p4",0,2,"甲📊"]]);
  assert.equal(result.emoji[0].selected_text,"👩🏽‍💻");
  assert.equal(result.count,2);
  assert.equal(result.remaining,2);
  assert.equal(result.mark,"风险");
  assert.equal(result.href,"https://example.org/");
  assert.equal(result.bold,"👩🏽‍💻");
  assert.equal(result.inks,0);
});

test("同事笔记和私人划线分开标记，重叠时优先显示自己的颜色，能按公开 ID 定位", async t=>{
  const browser=await chromium.launch();
  t.after(()=>browser.close());
  const page=await browser.newPage();
  const module=await readFile(new URL("../../web/mobile/selection.mjs",import.meta.url),"utf8");
  await page.setContent('<article><p data-pid="p1">甲📊乙丙丁</p></article>');
  const result=await page.evaluate(async code=>{
    const url=URL.createObjectURL(new Blob([code],{type:"text/javascript"}));
    const {paint,jump}=await import(url);
    URL.revokeObjectURL(url);
    const root=document.querySelector("article");
    const blocks=new Map([["p1",root.textContent]]);
    const mark=(id,start,end,props)=>({id,status:"resolved",ranges:[{paragraph_id:"p1",start,end}],...props});
    const pub="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee";
    const own=mark("own",2,5,{color:"green"});
    const other=mark("other",3,5,{color:"pink"});
    paint(root,blocks,[mark(pub,1,4,{public:true}),mark("mine",0,5,{public:true,mine:true}),own,other,
      mark("unresolved",0,1,{public:true,status:"restricted"})]);
    const spans=[...root.querySelectorAll(".k-ink")].map(s=>[s.textContent,s.dataset.marks || "",s.dataset.public || "",
      s.dataset.color,s.dataset.overlap || ""]);
    const label=root.querySelector('[data-marks="own other"][data-public]').ariaLabel;
    const signal=new AbortController();
    const found=jump(root,pub,signal.signal);
    const flashes=root.querySelectorAll(".k-flash").length;
    signal.abort();
    paint(root,blocks,[own,other]);
    return {pub,spans,label,found,flashes,publicLeft:root.querySelectorAll("[data-public]").length,text:root.textContent};
  },module);
  assert.deepEqual(result.spans,[
    ["📊","",result.pub,"public",""],["乙","own",result.pub,"green","public"],
    ["丙","own other",result.pub,"green","public"],["丁","own other","","green","pink"],
  ]);
  assert.match(result.label,/2 条私人划线，1 条同事笔记/);
  assert.equal(result.found,true);
  assert.equal(result.flashes,3);
  assert.equal(result.publicLeft,0);
  assert.equal(result.text,"甲📊乙丙丁");
});
