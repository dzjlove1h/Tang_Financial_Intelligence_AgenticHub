import {delay, readPage} from "./session.js";
import * as adapter from "./xiaohongshu.js";

const field = id => document.getElementById(id);
const report = message => { field("status").textContent = message; };
let running;

async function collect(profile, author, limit, signal) {
  const storage = chrome.storage.local;
  const prefix = "xiaohongshu:" + author + ":";
  const saved = new Set(Object.keys(await storage.get(null)).filter(key => key.startsWith(prefix))
    .map(key => key.slice(prefix.length)));
  const seen = new Set();
  let count = 0;
  let detailTab;
  const listTab = await chrome.tabs.create({url: profile, active: false});
  try {
    let stalls = 0;
    for (let page = 0; page < 100 && stalls < 3; page++) {
      const {links} = await readPage(listTab.id, adapter, ["list", author, ""], profile, signal, report);
      const previous = seen.size;
      for (const [id, href] of links) {
        seen.add(id);
        if (saved.has(id)) continue;
        signal.throwIfAborted();
        report("正在读取笔记 " + id + "，本轮已保存 " + count + " 篇");
        if (detailTab) await chrome.tabs.update(detailTab.id, {url: href});
        else detailTab = await chrome.tabs.create({url: href, active: false});
        const {observation} = await readPage(detailTab.id, adapter, ["detail", author, id], href, signal, report);
        await storage.set({[prefix + id]: {post_id: id, observations: {xiaohongshu: observation}}});
        saved.add(id);
        count++;
        if (count >= limit) return "达到本轮上限，已新增 " + count + " 篇";
      }
      stalls = previous === seen.size ? stalls + 1 : 0;
      if (stalls < 3) {
        await chrome.scripting.executeScript({target: {tabId: listTab.id},
          func: () => document.querySelector("section.note-item:last-of-type")?.scrollIntoView({block: "end"})});
        await delay(1200);
      }
    }
    return "本轮浏览结束，新增 " + count + " 篇，累计保存 " + saved.size + " 篇";
  } finally {
    for (const tab of [detailTab, listTab]) {
      if (tab) await chrome.tabs.remove(tab.id).catch(() => {});
    }
  }
}

field("job").onsubmit = async event => {
  event.preventDefault();
  if (running) return;
  running = new AbortController();
  field("start").disabled = true;
  field("stop").disabled = false;
  try {
    const profile = field("profile").value.trim();
    const author = adapter.authorId(profile);
    report("正在打开作者主页");
    report(await collect(profile, author, Number(field("limit").value), running.signal));
  } catch (error) {
    report(running.signal.aborted ? "本轮已停止，已保存的笔记可导出" : error.message);
  } finally {
    running = null;
    field("start").disabled = false;
    field("stop").disabled = true;
  }
};
field("stop").onclick = () => running?.abort();
field("save").onclick = async () => {
  try {
    const author = adapter.authorId(field("profile").value.trim());
    const prefix = "xiaohongshu:" + author + ":";
    const posts = Object.fromEntries(Object.entries(await chrome.storage.local.get(null))
      .filter(([key]) => key.startsWith(prefix)).map(([key, value]) => [key.slice(prefix.length), value]));
    if (!Object.keys(posts).length) return report("该作者尚无已保存的笔记");
    const data = {platform: "xiaohongshu", author_id: author, posts};
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
    link.download = "xiaohongshu-" + author + ".json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  } catch (error) {
    report(error.message);
  }
};
