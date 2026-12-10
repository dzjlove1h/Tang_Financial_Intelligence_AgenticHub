"use strict";

const stories = samples.stories;
const main = document.querySelector("#main");
const dock = document.querySelector("#dock");
const sheet = document.querySelector("#sheet");
const player = new Audio();
const preview = new Audio();
const channels = { article: "原文章", summary: "AI 摘要", post: "企业广场" };
const pages = { feed: "信息广场", plaza: "企业广场", listen: "听模式" };
const storageKey = "tang.mobile-plaza.posts.v1";
const voices = { huihui: "慧慧", kangkang: "康康" };
const own = readOwnPosts();
const state = { page: "feed", feed: "article", scope: "all", platform: "", channel: "article", voice: "huihui", index: 0 };
let draft = { body: "", ref: "", mode: "article" };
let sheetReturn = null;
let timer;
let activeSpeech = null;
let audioMessage = "";
let speechStatus = "idle";
let soundKey = "";

function readOwnPosts() {
  try {
    const entries = JSON.parse(localStorage.getItem(storageKey) || "[]");
    return Array.isArray(entries) ? entries.filter(p => p && typeof p.body === "string" && p.mine) : [];
  } catch { return []; }
}
const paths = {
  feed:"M3 4h18v16H3z M7 8h4v4H7z M14 8h3m-3 4h3M7 16h10",
  plaza:"M2 20a6 6 0 0 1 12 0m1-6a5 5 0 0 1 7 5 M12 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0 M15 4a3 3 0 1 1 0 6",
  listen:"M3 15v-3a9 9 0 0 1 18 0v3 M3 13h4v8H4q-1 0-1-2z M21 13h-4v8h3q1 0 1-2z",
  article:"M5 3h9l5 5v13H5z M14 3v5h5 M8 12h8m-8 4h6",
  summary:"M7 6h13M7 12h13M7 18h13M3 6h.1M3 12h.1M3 18h.1",
  plus:"M12 4v16M4 12h16",close:"m5 5 14 14M19 5 5 19",next:"m8 4 8 8-8 8",
  play:"m8 5 11 7-11 7z",pause:"M8 5v14m8-14v14",prevTrack:"M5 5v14m13-14L8 12l10 7z",
  nextTrack:"M19 5v14M6 5l10 7-10 7z",quote:"M4 6h6v7l-4 5H4l3-6H4z M14 6h6v7l-4 5h-2l3-6h-3z"
};
const icon = key => '<svg aria-hidden="true" class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[key]+'"/></svg>';
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const getStory = id => stories.find(s => s.id === id);
const posts = () => [...own,...samples.posts];
const platformName = source => source === "公众号" ? "微信公众号" : source;
const sourceMeta = story => '<span class="meta"><img class="platform" src="'+samples.icons[story.source]+'" alt="">'+esc(platformName(story.source))+' · '+esc(story.author)+'</span>';
function toast(message) {
  const n = document.querySelector("#notice");
  n.textContent = message;
  clearTimeout(timer);
  timer = setTimeout(() => { n.textContent = ""; }, 3200);
}
function tabs(key, items) {
  return '<div class="tabs">'+Object.entries(items).map(([val,label]) =>
    '<button data-do="'+key+'" data-id="'+val+'" aria-pressed="'+(state[key]===val)+'">'+label+'</button>').join("")+'</div>';
}
function feed() {
  const items = stories.filter(s => !state.platform || s.source === state.platform);
  const opts = ['<option value="">全部平台</option>',...Object.keys(samples.icons).map(p =>
    '<option value="'+p+'" '+(state.platform===p?"selected":"")+'>'+platformName(p)+'</option>')];
  return tabs("feed",{article:channels.article,summary:channels.summary})+
    '<div class="datebar"><strong>12月8日<span class="day">星期二</span></strong><select id="platform" aria-label="按来源平台筛选">'+opts.join("")+'</select></div>'+
    '<ol class="timeline">'+items.map(s => '<li class="story"><time>'+s.time+'</time><button data-do="article" data-id="'+s.id+'"><h2>'+esc(s.title)+'</h2>'+sourceMeta(s)+'<p class="excerpt">'+
    esc(state.feed==="summary" ? s.summary || "暂无 AI 摘要" : s.body[0])+'</p></button></li>').join("")+'</ol>';
}
function quoteBox(ref, mode="article", canOpen=true) {
  const s = getStory(ref);
  if (!s) return "";
  const label = mode==="summary" ? "AI 摘要" : platformName(s.source);
  const body = icon("quote")+'<span><strong>'+esc(s.title)+'</strong><small>'+label+' · '+esc(s.author)+'</small></span>';
  return canOpen ? '<button class="quote" data-do="reference" data-id="'+s.id+'" data-mode="'+esc(mode)+'">'+body+icon("next")+'</button>' : '<div class="quote">'+body+'</div>';
}
function plaza() {
  const items = posts().filter(p => state.scope==="all" || p.mine);
  return tabs("scope",{all:"企业",mine:"我的"})+items.map(p =>
    '<article class="post"><div class="author"><span class="avatar '+(p.mine?"blue":p.name==="周禾"?"green":"")+'">'+esc(p.name[0])+'</span><div><strong>'+esc(p.name)+'</strong> <small>· '+esc(p.team)+'</small><time>'+esc(p.time)+'</time></div></div><p>'+esc(p.body)+'</p>'+quoteBox(p.ref,p.mode)+'</article>').join("")+
    '<button class="fab" aria-label="发布帖子" data-do="compose">'+icon("plus")+'</button>';
}
function currentQueue() {
  if (state.channel==="post") return posts().map(p => ({
    id:p.id,title:p.body,meta:p.name+" · 企业广场",text:p.body+(getStory(p.ref)?"。引用，"+getStory(p.ref).title:""),local:!!p.created
  }));
  return stories.filter(s => state.channel!=="summary" || s.summary).map(s => ({
    id:s.id,title:s.title,meta:platformName(s.source)+" · "+s.author,text:state.channel==="summary"?s.summary:s.body.join("。")
  }));
}
const currentTrack = () => currentQueue()[state.index];
function stopSound() {
  player.pause();
  if (activeSpeech) { activeSpeech=null; window.speechSynthesis?.cancel(); }
  speechStatus="idle";
  soundKey="";
  audioMessage="";
}
function loadTrack() {
  const track=currentTrack();
  if (!track) return;
  const key=[state.channel,state.voice,track.id].join(".");
  if (soundKey===key) return;
  stopSound();
  soundKey=key;
  player.removeAttribute("src");
  if(!track.local) player.src=recordings[[state.voice,state.channel,track.id].join("-")];
  player.load();
}
function listen() {
  const track=currentTrack();
  const wave=Array.from({length:64},(_,i) => '<i style="height:'+Math.round(12+65*Math.abs(Math.sin(i*1.9)*Math.cos(i*.26))*Math.sin((i+4)*Math.PI/72))+'%"></i>').join("");
  return '<section class="player"><h2 class="player-title">'+esc(track.title)+'</h2><div class="meta">'+esc(track.meta)+'</div><div aria-hidden="true" class="wave">'+wave+'</div>'+
    '<input class="seek" type="range" id="seek" min="0" max="1" step=".1" value="0" aria-label="朗读进度"><div class="clock"><span id="elapsed">00:00</span><span id="duration">—</span></div>'+
    '<div class="track-controls"><button data-do="previous" aria-label="上一条" '+(state.index===0?"disabled":"")+'>'+icon("prevTrack")+'</button><button class="round" data-do="toggle" aria-label="播放"></button><button data-do="next" aria-label="下一条" '+(state.index>=currentQueue().length-1?"disabled":"")+'>'+icon("nextTrack")+'</button></div></section>'+
    '<h2 class="section-title">朗读内容</h2><div class="choices">'+Object.entries(channels).map(([key,label]) =>
    '<button class="choice" data-do="channel" data-id="'+key+'" aria-pressed="'+(state.channel===key)+'">'+icon(key==="post"?"plaza":key)+label+'</button>').join("")+'</div>'+
    '<button class="voice-line" data-do="voices"><b>音色</b><span>'+voices[state.voice]+(state.voice==="huihui"?"（默认）":"")+icon("next")+'</span></button>'+
    '<button id="listen-toggle" class="primary block" data-do="toggle">开始朗读</button><p id="audio-note" class="hint" role="status"></p>';
}
function clock(seconds) {
  const n=Math.floor(Number.isFinite(seconds)?seconds:0);
  return String(Math.floor(n/60)).padStart(2,"0")+":"+String(n%60).padStart(2,"0");
}
function updatePlayer() {
  const seek=document.querySelector("#seek");
  if (!seek) return;
  const local=currentTrack().local;
  const playing=local?speechStatus==="playing":!player.paused;
  const resumable=local?speechStatus==="paused":player.currentTime>0&&!player.ended;
  const duration=!local&&Number.isFinite(player.duration)?player.duration:0;
  seek.disabled=!duration;
  seek.max=duration||1;
  seek.value=duration?player.currentTime:0;
  document.querySelector("#elapsed").textContent=local?"设备朗读":clock(player.currentTime);
  document.querySelector("#duration").textContent=duration?clock(duration):"—";
  const small=main.querySelector(".round");
  small.innerHTML=icon(playing?"pause":"play");
  small.setAttribute("aria-label",playing?"暂停":"播放");
  document.querySelector("#listen-toggle").textContent=playing?"暂停朗读":resumable?"继续朗读":"开始朗读";
  document.querySelector("#audio-note").textContent=audioMessage || (local?"新发布的帖子使用设备的中文朗读音色。":"");
}
function render() {
  const name=pages[state.page];
  main.innerHTML='<h1>'+name+'</h1>'+(state.page==="feed"?feed():state.page==="plaza"?plaza():listen());
  dock.innerHTML=Object.entries(pages).map(([key,label])=>'<button data-do="page" data-id="'+key+'" '+(state.page===key?'aria-current="page"':'')+'>'+icon(key)+label+'</button>').join("");
  if (state.page==="listen") { loadTrack(); updatePlayer(); }
}
async function toggleSound() {
  preview.pause();
  const track=currentTrack();
  audioMessage="";
  if (!track.local) {
    if (!player.paused) player.pause();
    else {
      const key=soundKey;
      try { await player.play(); }
      catch(e) { if(key===soundKey && e.name!=="AbortError") audioMessage="这段音频暂时无法播放，请重新尝试。"; }
    }
  } else {
    const synth=window.speechSynthesis;
    const localVoices=synth?.getVoices().filter(v=>v.localService && /^zh|^cmn/i.test(v.lang)) || [];
    if (!localVoices.length) audioMessage="设备暂未提供中文音色。可切换到示例帖子试听。";
    else if (speechStatus==="playing") { synth.pause(); speechStatus="paused"; }
    else if (speechStatus==="paused") { synth.resume(); speechStatus="playing"; }
    else {
      const u=new SpeechSynthesisUtterance(track.text);
      u.voice=localVoices.find(v=>v.name.toLowerCase().includes(state.voice)) || localVoices[0];
      u.lang=u.voice.lang;
      activeSpeech=u;
      audioMessage="设备音色 · "+u.voice.name;
      u.onstart=()=>{if(activeSpeech===u){speechStatus="playing";updatePlayer();}};
      u.onend=()=>{if(activeSpeech===u){activeSpeech=null;speechStatus="idle";advance();}};
      u.onerror=()=>{if(activeSpeech===u){activeSpeech=null;speechStatus="idle";audioMessage="设备朗读中断，请重试。";updatePlayer();}};
      synth.speak(u);
    }
  }
  updatePlayer();
}
function advance() {
  if(state.page!=="listen") return;
  if(state.index+1<currentQueue().length) { state.index++; render(); void toggleSound(); }
  else { audioMessage="本组内容已播完"; updatePlayer(); }
}
function openSheet(title,html) {
  preview.pause();
  if(!sheet.open) sheetReturn=document.activeElement;
  sheet.innerHTML='<div class="sheet-head"><h2 id="sheet-title" tabindex="-1">'+title+'</h2><button class="icon-btn" data-do="close" aria-label="关闭">'+icon("close")+'</button></div>'+html;
  if(!sheet.open) sheet.showModal();
  sheet.scrollTop=0;
  sheet.querySelector("h2").focus();
}
function article(id,mode) {
  const s=getStory(id);
  if(!s) return;
  const paragraphs=mode==="summary"?[s.summary || "这篇文章暂无 AI 摘要。"]:s.body;
  openSheet(channels[mode],'<div class="detail"><h3>'+esc(s.title)+'</h3>'+sourceMeta(s)+'<small>12月8日 '+s.time+'</small>'+
    paragraphs.map(p=>'<p>'+esc(p)+'</p>').join("")+
    '<button class="primary block" data-do="quote" data-id="'+s.id+'" data-mode="'+mode+'" '+(mode==="summary"&&!s.summary?"disabled":"")+'>引用并写时评</button></div>');
}
function composer() {
  openSheet(draft.ref?"引用并写时评":"发布帖子",'<label for="opinion" class="hint">发表到企业广场 · 仅保存在此浏览器</label><textarea id="opinion" maxlength="1500" placeholder="写下你的观察…">'+esc(draft.body)+'</textarea>'+
    quoteBox(draft.ref,draft.mode,false)+'<div class="sheet-actions"><button data-do="'+(draft.ref?"unquote":"pick")+'">'+(draft.ref?"移除引用":"选择引用文章")+'</button>'+
    '<button class="primary" data-do="publish" '+(!draft.body.trim()?"disabled":"")+'>发布</button></div>');
}
function publish() {
  const body=draft.body.trim();
  if(!body) return;
  own.unshift({id:"own-"+Date.now()+"-"+Math.random().toString(36).slice(2,7),mine:true,created:true,name:"汤宁",team:"我",time:new Date().toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"}),body,ref:draft.ref,mode:draft.mode});
  let persisted=true;
  try { localStorage.setItem(storageKey,JSON.stringify(own)); } catch { persisted=false; }
  draft={body:"",ref:"",mode:"article"};
  sheet.close(); state.page="plaza";state.scope="mine";render();window.scrollTo(0,0);
  toast(persisted?"已发布到演示广场":"已发布，本次浏览有效");
}
function voiceSheet() {
  openSheet("选择音色",Object.entries(voices).map(([key,name])=>'<div class="row sheet-row"><button class="voice-pick" data-do="voice" data-id="'+key+'" aria-pressed="'+(state.voice===key)+'">'+name+(key==="huihui"?" · 默认":"")+(key===state.voice?" ✓":"")+'</button><button class="text-btn" data-do="sample" data-id="'+key+'">试听</button></div>').join("")+'<p class="hint" id="preview-note" role="status"></p>');
}
document.addEventListener("click",e=>{
  const b=e.target.closest("[data-do]");
  if(!b) return;
  const {do:action,id,mode}=b.dataset;
  switch(action) {
    case "theme": changeAppearance("theme",appearance.theme==="dark"?"light":"dark");break;
    case "page": if(state.page!==id){stopSound();state.page=id;render();window.scrollTo(0,0);} break;
    case "feed": case "scope": state[action]=id;render();break;
    case "article": article(id,state.feed);break;
    case "reference": article(id,mode || "article");break;
    case "quote": draft.ref=id;draft.mode=mode;composer();break;
    case "compose": composer();break;
    case "unquote": draft.ref="";composer();break;
    case "pick": openSheet("选择引用文章",stories.map(s=>'<button class="sheet-row" data-do="pick-story" data-id="'+s.id+'"><span>'+esc(s.title)+'<small>'+platformName(s.source)+'</small></span>'+icon("next")+'</button>').join("")+'<button class="text-btn" data-do="compose">返回编辑</button>');break;
    case "pick-story": draft.ref=id;draft.mode="article";composer();break;
    case "publish": publish();break;
    case "close": sheet.close();break;
    case "channel": if(state.channel!==id){state.channel=id;state.index=0;render();} break;
    case "voices": if(!player.paused || speechStatus==="playing") void toggleSound();voiceSheet();break;
    case "voice": state.voice=id;sheet.close();render();break;
    case "sample":
      preview.src=recordings[id+"-summary-inventory"];
      preview.play().then(()=>{const n=document.querySelector("#preview-note");if(n)n.textContent="正在试听"+voices[id];}).catch(()=>{const n=document.querySelector("#preview-note");if(n)n.textContent="试听已停止";});
      break;
    case "previous": case "next": {
      const wasPlaying=!player.paused || speechStatus==="playing";
      state.index+=action==="next"?1:-1; render(); if(wasPlaying) void toggleSound();
      break;
    }
    case "toggle": void toggleSound();break;
  }
});
document.addEventListener("input",e=>{
  if(e.target.id==="opinion"){draft.body=e.target.value;sheet.querySelector('[data-do="publish"]').disabled=!draft.body.trim();}
  if(e.target.id==="seek" && Number.isFinite(player.duration)) player.currentTime=Number(e.target.value);
});
document.addEventListener("change",e=>{if(e.target.id==="platform"){state.platform=e.target.value;render();document.querySelector("#platform").focus();}});
sheet.addEventListener("close",()=>{preview.pause();if(sheetReturn?.isConnected)sheetReturn.focus({preventScroll:true});});
preview.addEventListener("ended",()=>{const n=document.querySelector("#preview-note");if(n)n.textContent="试听结束";});
for(const event of ["loadedmetadata","play","pause","timeupdate","durationchange"]) player.addEventListener(event,updatePlayer);
player.addEventListener("ended",advance);
window.addEventListener("pagehide",()=>{stopSound();preview.pause();});
render();
