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
