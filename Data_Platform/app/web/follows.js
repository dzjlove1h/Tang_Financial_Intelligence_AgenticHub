"use strict";
(() => {
  const panel = $("follow-panel"), message = $("follow-message"), results = $("matches");
  const form = $("discover"), input = $("locator");
  const service = (path, method, body) => api(path, method, body, "/v2/");
  const hints = {wechat:"公众号全名、gh_ 原始 ID、主页或微信文章链接",xiaohongshu:"关键词、昵称、小红书号、主页或笔记链接",
    x:"用户名、@账号、主页或推文链接",douyin:"博主名称、个人主页或作品分享链接"};
  const tips = {
    x_unexpected_redirect:"原站重定向，未确认作者。",x_http_429:"原站限制访问，已停止本次采集。",
    redirect:"原站发生跳转，已停止读取。",x_access_denied:"X 拒绝了访问。",x_profile_not_found:"原站查无该账号。",
    x_fetch_failed:"无法连接 X，请检查网络和证书。",x_profile_protected:"账号内容受保护。",
    x_latest_mismatch:"登录页与公开主页的最新推文不一致，已停止写入。请稍后重新核对。",
    x_account_id_changed:"当前用户名对应的作者 ID 已变更，请重新确认作者。",
    x_timeline_unavailable:"未能读取作者的原创列表。",x_author_mismatch:"推文作者与账号不一致。",
    wechat_reader_not_configured:"本机微信索引未授权，可粘贴官方文章链接。",
    wechat_desktop_pending:"正在等待微信桌面读取。请保持微信搜一搜页面打开。",
    wechat_choice_expired:"本次请求已过期，请检查本机微信桌面进程后重新搜索。",
    wechat_desktop_busy:"微信正在处理其他采集或查询。请等它完成后重新搜索。",
    wechat_desktop_disabled:"当前成员未开启微信桌面查询。",
    weixinmp_account_ambiguous:"存在无法区分的同名公众号，请改用具体文章链接。",
    weixinmp_profile_identity_mismatch:"微信主页与所选账号不符，已停止。",
    weixinmp_profile_already_open:"该公众号主页已打开。请自行刷新后使用普通搜索。",
    weixinmp_profile_not_rendered:"未能核实公众号主页，请检查微信。",
    weixinmp_profile_not_refreshed:"未检测到新资料，不能确认最新文章。请在微信中检查该主页。",
    weixinmp_latest_unconfirmed:"无法确认最新头条，已停止。",
    weixinmp_article_card_missing:"公众号主页没有可核对的文章。",
    weixinmp_search_stale:"微信搜索页已变化，请重新搜索并保持页面打开。",
    weixinmp_verification_required:"微信要求验证，请本人在微信完成验证。",
    weixinmp_search_limited:"微信搜索受限，已停止。请稍后重试。",
    weixinmp_refresh_failed:"微信桌面读取失败，请检查登录状态和搜一搜页面。",
    weixinmp_login_required:"请先在电脑微信登录，再重新搜索。",
    weixinmp_control_unavailable:"微信控件暂不可见。请保持窗口可见，重新搜索。",
    weixinmp_request_failed:"微信原文请求失败，请检查网络。",
    weixinmp_http_error:"微信原文暂不可访问，已停止。请在微信中确认是否可读。",
    weixinmp_redirect:"微信原文发生跳转，已停止。请在微信中检查访问条件。",
    weixinmp_profile_cache_stale:"微信主页资料已过期，请先刷新公众号主页。",
    weixinmp_profile_cache_unavailable:"微信主页资料暂不可读，请检查本机微信。",
    weixinmp_article_identity_mismatch:"原文身份与公众号主页不一致，已停止。",
    weixinmp_title_mismatch:"原文标题已变化，请重新核对最新文章。",
    worker_lease_expired:"采集进程超时，任务已由队列接管。",
    wechat_lookup_pending:"等待本机微信只读索引，请稍候。",wechat_not_found:"本机索引中没有匹配此全名或原始 ID 的公众号。",
    wechat_ambiguous:"存在多个同名公众号，请粘贴具体文章链接。",wechat_cache_unavailable:"本机微信索引暂不可读。",
    wechat_cache_stale:"微信资料已过期。可先关注，再打开该公众号主页刷新文章列表。",
    waiting_for_refresh:"正在等微信更新公众号资料，检测到更新会自动获取一篇。也可在微信里手动刷新公众号主页。",
    wechat_refresh_timeout:"24 小时内未完成刷新。请刷新微信主页后点击单次采集。",
    latest_unconfirmed:"原站没有可核实的最新发布时间。",exact_handle_required:"请输入准确的 X 用户名或主页地址。",
    platform_disabled:"平台采集已关闭，可仅保存关注。", login_required:"本地会话需要登录。",
    no_new_visible_cards:"主页作品区未显示可核对的作品，无法判断最新一条。可粘贴公开作品链接手动获取。", profile_redirected:"主页发生跳转，请确认作者。",
    TimeoutError:"原站页面读取超时，请核对链接后再决定是否重新获取。",
    douyin_manual_only:"抖音只支持手动获取。", publication_time_missing:"原站未提供可核对的发布时间。",
    missing_profile_note_link:"小红书主页未提供可读取的笔记链接。",
    profile_check_required:"请选择账号，核对主页和最新发布时间。",
    invalid_search_term:"请使用 1 至 64 个字的关键词、昵称、小红书号或官方链接。",
    search_unconfirmed:"暂时无法核对原站搜索结果，请使用作者主页链接。",
    no_matching_users:"原站没有匹配的用户。", publication_time_mismatch:"笔记与主页发布时间不一致，已停止采集。",
    background_only:"微信只允许后台采集，请先配置后台采集器。", manual_only:"仅在你点击时获取一次。",
    background_check_required:"需由本机微信后台核验最新文章。", list_unavailable:"暂时无法读取作品列表。",
    author_identity_unverified:"原站没有提供足够的作者身份证明。", author_mismatch:"链接作者与账号不符。",
    legacy_identity_review:"已有来源的身份需要人工核对。", identity_conflict:"账号标识与已有记录冲突。",
    rate_limited:"平台限制访问，请稍后再试。", verification_required:"原站要求验证，已停止读取。",
    invalid_platform_url:"请使用所选平台的官方 HTTPS 链接。", official_link_required:"查找新账号需要官方链接。",
    page_has_no_selected_content:"当前页面没有可验证的作者资料。", page_unavailable:"原站页面暂不可读。",
    candidate_expired:"候选资料已过期，请重新搜索。", candidate_not_found:"候选已失效，请重新搜索。",
    archived:"来源已归档。", paused:"来源已暂停。", cancelled:"任务已停止。", policy_blocked:"现有留存规则禁止保存。",
    storage_consent_required:"请先确认内容留存期限。", source_inactive:"来源当前不可采集。",
    browser_lookup_pending:"正在用本机浏览器核验作者…", browser_unavailable:"无法启动本机只读浏览器。",
    reader_busy:"本机查询较多，稍后再试。", session_busy:"请等待本机登录窗口关闭。",
    author_or_work_mismatch:"该作品不属于所选博主，未入库。", douyin_work_required:"请粘贴抖音视频或图文作品链接。",
    browser_reader_not_configured:"本机浏览器未授权。",video_unavailable:"原站未提供可读取的视频。",
    network_error:"暂时无法连接原站。", access_denied:"原站拒绝了访问，请检查内容是否公开。",
    URLError:"下载失败，请检查网络和本机证书。", subscription_cancelled:"订阅已取消。"
  };
  const jobs = {queued:"等待工作进程",running:"采集中",retrying:"等待重试",failed:"采集失败",succeeded:"本次任务完成"};
  const failureStages = {launch:"启动采集",worker:"执行任务",discovery:"查找最新内容",detail:"读取详情",ingestion:"写入文章",archive:"保存媒体"};
  function reason(code,network=platform) {
    if (code==="login_required" && network==="douyin")
      return "抖音要求登录才能读取此页面，已停止。其他公开作品可单独尝试。";
    if (code==="login_required" && ["xiaohongshu","x"].includes(network))
      return "请在本机专用登录窗口完成官网验证后重试。无需提供密码、验证码或 Cookie。";
    return tips[code] || code || "";
  }
  const stamp = s => s ? new Date(s).toLocaleString("zh-CN",{hour12:false}) : "";
  const operation = () => ({operation_id:crypto.randomUUID()});
  const meta = (...items) => element("p",items.filter(Boolean).join(" · "),"meta");
  let platform = "wechat", view = "search", revision = 0, timer;
  function reset() {
    clearTimeout(timer);
    panel.hidden = true;
    panel.replaceChildren();
    results.replaceChildren();
    message.textContent = "";
    return ++revision;
  }
  function run(btn, fn) {
    return async event => {
      event.preventDefault();
      if (btn.disabled) return;
      btn.disabled = true;
      message.textContent = "";
      try { await fn(); }
      catch (error) { message.textContent = reason(error.message); }
      finally { btn.disabled = false; }
    };
  }
  function button(label, fn, primary=false) {
    const b = element("button",label,primary ? "" : "secondary");
    b.type = "button";
    b.onclick = run(b,fn);
    return b;
  }
  let selectedNetwork = 0, searchKind = "auto", desktopId;
  const desktopButton = button("在微信搜一搜",async()=>{
    if (platform!=="wechat" || !input.reportValidity() || !input.value.trim()) return;
    reset();
    searchKind = "wechat_client";
    desktopId = crypto.randomUUID();
    await list();
  });
  const peopleButton = button("按昵称查找",async()=>{
    if (platform!=="x" || !input.reportValidity() || !input.value.trim()) return;
    reset();
    searchKind = "nickname";
    await list();
  });
  peopleButton.hidden = true;
  form.querySelector(".query-line").append(peopleButton,desktopButton);
  async function selectNetwork(p) {
    const selected = ++selectedNetwork;
    searchKind = "auto";
    peopleButton.hidden = true;
    desktopButton.hidden = true;
    platform = p;
    reset();
    for (const b of $("networks").children) b.setAttribute("aria-pressed",b.value===p);
    input.value = "";
    input.placeholder = hints[p];
    $("entry-help").textContent = p==="wechat"?"输入公众号全名或 gh_ 开头的原始 ID 查询本机资料，也可粘贴主页或文章链接。仅后台读取。":
      p==="xiaohongshu"?"本机已授权并登录后，可查找小红书用户。选中后会核对主页，请确认小红书号及简介。":"昵称仅搜索本地。查找新博主请" +
      (p==="x" ? "输入准确用户名或原站链接。" : "粘贴官方链接。") +
      (p==="douyin" ? "粘贴作品链接只获取该作品，粘贴主页链接可手动查找最新一条。" : "");
    if (p==="x" || p==="douyin" || p==="wechat") {
      const access = await service("account-capabilities?platform="+p).catch(()=>null);
      if (selected!==selectedNetwork || !access) return;
      if (p==="wechat") {
        if (access.wechat_desktop) {
          desktopButton.hidden=false;
          input.placeholder="关键词、公众号全名、gh_ ID、主页或文章链接";
          $("entry-help").textContent="普通搜索只读本机资料或公开链接。用关键词或全名点击“在微信搜一搜”会短暂占用微信。请保留搜索页，选择账号后将打开主页刷新文章，不会操作真实关注。";
        }
        return;
      }
      if (p==="x" && access.external_keyword_search) {
        peopleButton.hidden = false;
        input.placeholder = "博主昵称、关键词、@账号、主页或推文链接";
        $("entry-help").textContent="输入昵称或关键词可查找 X 用户。纯英文用户名用搜索，英文关键词用“按昵称查找”。选择后核对原站作者 ID。";
      }
      if (!access.local_session_configured) {
        if (p==="douyin") $("entry-help").textContent+=" 公开链接可免登录试读，遇到验证即停止。";
        return;
      }
      $("entry-help").textContent += p==="x"
        ? " 已配置本机会话，采集时会核对官网登录状态和最新推文。"
        : " 已配置本机会话，手动读取时会核对官网登录状态。";
    }
  }
  for (const p of Object.keys(hints)) {
    const btn = button(platforms[p],()=>selectNetwork(p));
    btn.value = p;
    $("networks").append(btn);
  }
  if ($("workspace").hidden) {
    const ready = new MutationObserver(()=>{
      if (!$("workspace").hidden) {
        ready.disconnect();
        selectNetwork(platform);
      }
    });
    ready.observe($("workspace"),{attributes:true,attributeFilter:["hidden"]});
  } else selectNetwork(platform);
  input.oninput = reset;
  const tabs = document.querySelectorAll("#subscriptions [data-view]");
  for (const tab of tabs) {
    tab.onclick = run(tab,async()=>{
      view = tab.dataset.view;
      for (const b of tabs) b.setAttribute("aria-pressed",b===tab);
      form.hidden = view!=="search";
      reset();
      if (form.hidden) await list();
      else input.focus();
    });
  }
  form.onsubmit = run(form.querySelector(".query-line button"),async()=>{
    reset();
    searchKind = "auto";
    if (input.value.trim()) await list();
  });
  async function list(cursor,polls=0) {
    const rev = revision;
    message.textContent = view==="search" ? "正在核对本地来源与原站身份…" : "正在读取关注…";
    const data = view==="search"
      ? await service("accounts/search","POST",{platform,query:input.value.trim(),cursor,limit:10,
        ...(platform==="wechat" && searchKind==="wechat_client"?
          {match:searchKind,operation_id:desktopId,mode:"external",limit:20,poll_only:polls>0}:{}),
        ...(platform==="x" && searchKind==="nickname"?{match:"nickname"}:{})})
      : await service("follows?state="+view+"&limit=10"+(cursor?"&cursor="+cursor:""));
    if (rev!==revision) return;
    const state = data.external_status;
    const waiting = ["wechat_lookup_pending","browser_lookup_pending","wechat_desktop_pending"].includes(state);
    if (waiting) {
      if (polls>=(state==="wechat_lookup_pending"?16:36)) {
        message.textContent="本机查询未及时响应，请检查后台读取进程。";
      } else {
        message.textContent=reason(state);
        timer=setTimeout(async()=>{
          if (revision!==rev) return;
          try { await list(cursor,polls+1); }
          catch (e) { if (revision===rev) message.textContent=reason(e.message); }
        },2500);
      }
    }
    if (!cursor) results.replaceChildren();
    results.querySelector(".more")?.remove();
    for (const item of data.items) results.append(row(item));
    if (!waiting) message.textContent = [state && !["ok","not_requested"].includes(state) ? reason(state) : "",
      results.childElementCount ? "" : view==="search"?"未找到匹配账号。":"暂无记录。"].filter(Boolean).join(" ");
    if (data.next_cursor) {
      const more = button("加载更多",()=>list(data.next_cursor));
      more.classList.add("more");
      results.append(more);
    }
  }
  async function checkedProfile(item,rev) {
    const desktop = item.evidence_kind==="wechat_search";
    if (!desktop && item.evidence_kind !== "user_search") return item;
    message.textContent="正在核对所选账号的主页与作者 ID…";
    for (let i=0; i<32 && rev===revision; i++) {
      const result=await service("accounts/resolve","POST",desktop?
        {platform:"wechat",input:item.display_name,wechat_choice_id:item.wechat_choice_id,poll_only:i>0}:
        {platform:item.platform,input:item.home_url,
        ...(item.platform==="x"?{candidate_id:item.candidate_id}:{})});
      if (rev!==revision) return null;
      if (["browser_lookup_pending","wechat_desktop_pending"].includes(result.external_status)) {
        await new Promise(resolve=>setTimeout(resolve,2500));
        continue;
      }
      if (result.external_status!=="ok") throw new Error(result.external_status);
      const profile=result.items[0];
      if (result.items.length!==1 || (desktop?
          profile.reader!=="wechat_desktop" || !profile.external_account_id ||
          profile.display_name!==item.display_name || profile.issuer!==item.issuer :
          profile.evidence_kind!=="profile" || profile.external_account_id!==item.external_account_id))
        throw new Error("author_mismatch");
      message.textContent="已核对主页。请确认博主身份和采集设置。";
      return profile;
    }
    if (rev===revision) throw new Error("TimeoutError");
    return null;
  }
  function row(p) {
    const r = element("div",undefined,"follow-row"), info = element("div");
    const fallback = element("span",p.display_name.slice(0,1),"follow-avatar");
    if (p.avatar_url?.startsWith("https://")) {
      const img = element("img",undefined,"follow-avatar");
      img.alt = ""; img.referrerPolicy = "no-referrer"; img.loading = "lazy";
      img.onerror = ()=>img.replaceWith(fallback);
      img.src = p.avatar_url;
      r.append(img);
    } else r.append(fallback);
    const verified = Boolean(p.candidate_id);
    const identity = element("p");
    identity.append(element("strong",p.display_name)," · "+platforms[p.platform]);
    if (p.home_url?.startsWith("https://")) {
      const home = element("a","原站主页 ↗");
      home.href = p.home_url; home.target = "_blank"; home.rel = "noopener noreferrer";
      identity.append("　",home);
    }
    if (p.wechat_choice_id) info.append(identity,meta("微信搜一搜",p.issuer,"选择后核对身份和关注状态",stamp(p.observed_at)));
    else info.append(identity,meta(p.evidence_kind==="wechat_profile_cache"?(p.matched_by==="article"?"微信本机头条链接匹配":p.matched_by==="home"?"微信本机主页匹配":"微信本机资料"):p.evidence_kind==="user_search"?"原站用户搜索":verified?"原站核验":"本地来源",p.scope==="organization"?"企业公共":"个人",
      p.handle,p.external_account_id?"ID "+p.external_account_id:"身份待核实",p.subscribed?"已关注":"未关注"));
    if (p.bio) info.append(meta(p.bio));
    if (verified) info.append(meta(p.verification===true ? "已认证":"",
      p.followers_count!=null ? p.followers_count.toLocaleString("zh-CN")+" 位粉丝":"",
      p.latest_published_at?"最近发布 "+stamp(p.latest_published_at):"", "资料时间 "+stamp(p.observed_at),
      reason(p.reason_code) || "可申请采集"));
    else if (!p.wechat_choice_id) info.append(meta(states[p.business_status],jobs[p.job_status],reason(p.reason_code,p.platform)));
    const select = (verified || p.wechat_choice_id) && !p.subscribed;
    r.append(info,button(select?"选择账号":p.subscribed?"管理关注":"查看来源",async()=>{
      const rev = ++revision;
      clearTimeout(timer);
      panel.hidden = true;
      if (select) {
        const checked=await checkedProfile(p,rev);
        if (rev!==revision || !checked) return;
        const candidate = await service("account-candidates/"+checked.candidate_id+"/validate","POST");
        if (rev!==revision) return;
        if (!candidate.subscribed) confirm(candidate);
        else await manage(candidate.source_id,rev);
      } else await manage(p.source_id,rev);
      if (rev===revision) panel.scrollIntoView({block:"nearest"});
    },select));
    return r;
  }
  function frequency(value=0) {
    const select = element("select");
    const options = {0:"仅手动",900:"每 15 分钟",3600:"每小时",21600:"每 6 小时",86400:"每天"};
    if (!(value in options)) options[value]="每 "+value+" 秒";
    for (const [k,label] of Object.entries(options)) select.add(new Option(label,k));
    select.value = String(value);
    select.setAttribute("aria-label","采集频率");
    return select;
  }
  function confirm(p) {
    panel.hidden = false;
    panel.replaceChildren(element("h3","关注 "+p.display_name),meta("个人关注",p.external_account_id));
    if (p.reader==="wechat_desktop") {
      panel.append(meta(p.issuer,"最近发布 "+stamp(p.latest_published_at),"主页刷新 "+stamp(p.profile_observed_at)));
      if (p.bio) panel.append(meta(p.bio));
    }
    if (p.platform==="xiaohongshu" || p.platform==="x") {
      panel.append(meta(p.handle?(p.platform==="x"?"@":"小红书号 ")+p.handle:"",p.verification===true?"已认证":"",
        p.followers_count!=null ? p.followers_count.toLocaleString("zh-CN")+" 位粉丝":"",
        p.latest_published_at?"最近发布 "+stamp(p.latest_published_at):""));
      if (p.bio) panel.append(meta(p.bio));
    }
    const controls = element("div",undefined,"follow-actions");
    if (p.can_request || p.can_wait_for_refresh) {
      const once = p.platform==="douyin";
      if (p.can_wait_for_refresh) panel.append(meta("最长等待 24 小时。微信更新主页资料后自动获取最新一篇，期间不会弹出微信窗口。"));
      panel.append(meta((p.work_url?"只取指定作品 "+p.work_url+"。":"只取最新一条。")+"缺少留存规则时，按以下天数保存正文和媒体"+
        (p.platform!=="x"?"及原始数据":"")+"。保留已有规则。"));
      const label = element("label","留存天数"), days = element("input"), freq = frequency();
      days.type="number"; days.min="1"; days.max="36500"; days.value="1"; days.required=true;
      label.append(days);
      controls.append(label);
      if (!once) controls.append(freq);
      controls.append(button(p.can_wait_for_refresh?"关注，等微信刷新":p.work_url?"关注并获取此作品":once?"关注并从主页获取一次":"关注并获取最新",async()=>{
        if (!days.reportValidity()) return;
        await submit({initial_fetch:p.can_wait_for_refresh?"when_fresh":p.work_url?"specified":"latest_one",storage_days:days.valueAsNumber,interval_seconds:Number(freq.value)||null});
      },true));
    } else panel.append(meta(reason(p.reason_code)));
    controls.append(button("仅保存关注",()=>submit({initial_fetch:"none"})));
    panel.append(controls);
    const rev = revision;
    let pending;
    async function submit(fields) {
      if (rev!==revision || pending) return;
      pending = true;
      for (const b of controls.querySelectorAll("button")) b.disabled = true;
      try {
        const reply = await service("follows","POST",{candidate_id:p.candidate_id,...operation(),...fields});
        if (rev!==revision) return;
        await after(reply.source_id,reply.initial_job_id?"已关注，首采任务已提交。":"已保存本地关注。");
      } finally {
        for (const b of controls.querySelectorAll("button")) b.disabled = false;
        pending = false;
      }
    }
  }
  async function after(sid, notice) {
    const rev = reset();
    await refresh();
    if (rev!==revision) return;
    if (view!=="search") await list();
    if (rev!==revision) return;
    message.textContent = notice;
    await manage(sid,rev);
  }
  async function manage(sid, rev, ticks=0) {
    const path = "follows/"+sid+"/";
    const old = "sources/"+sid+"/";
    const s = await service(path+"status");
    if (rev!==revision) return;
    const active = ["queued","running","retrying"].includes(s.job_status);
    const personal = s.scope==="personal";
    const paused = s.business_status==="paused";
    const status = s.refresh_deadline?"等待刷新至 "+stamp(s.refresh_deadline):s.result==="stored"?"已入库":s.result==="unchanged"?"没有更新":jobs[s.job_status];
    const actions = element("div",undefined,"follow-actions");
    panel.hidden = false;
    panel.replaceChildren(element("h3",s.display_name+" · "+(s.subscribed?"已关注":"未关注")),
      meta(platforms[s.platform],states[s.business_status],!s.platform_enabled?"平台未开启":"",
        s.platform==="douyin"?"仅手动":"",s.purpose==="specified"?"指定作品":"",s.reason_code==="cancelled"?"已停止":status,
        s.purpose==="specified" && s.failure_stage==="discovery"?"核对指定作品":failureStages[s.failure_stage],
        reason(s.reason_code,s.platform),
        s.next_retry_at?"最早重试 "+stamp(s.next_retry_at):"",
        s.next_run_at?"下次采集 "+stamp(s.next_run_at):""),actions);
    if (s.platform==="douyin" && s.job_status==="failed" && s.reason_code!=="cancelled")
      panel.append(meta("本次已停止，不会自动重试。请确认链接和访问条件后再手动获取。"));
    else if (["xiaohongshu","x"].includes(s.platform) && s.job_status==="failed" && s.reason_code==="login_required")
      panel.append(meta("完成官网验证后，关闭专用窗口再手动重试。无需退出账号。"));
    const refreshStatus = ()=>manage(sid,++revision);
    const mutate = async (request,label)=>{
      await request;
      if (rev===revision) await after(sid,label);
    };
    if (personal && s.subscribed && s.business_status!=="archived") {
      if (!paused && s.platform_enabled && s.external_account_id && !active) {
        if (s.platform==="wechat" && s.job_status==="failed" && s.job_collector_type==="weixinmp_v2"
            && !s.storage_pending && !["cancelled","wechat_refresh_timeout"].includes(s.reason_code)) {
          panel.append(meta("请先解决上述问题，再重试原任务。重试只读取后台资料。"));
          actions.append(button("重试原任务",()=>mutate(
            api(old+"collection-jobs/"+s.job_id+"/retry","POST"),"已提交后台重试。")));
        }
        const days=element("input");
        if (s.storage_pending) {
          const label=element("label","正文、媒体"+(s.platform==="x"?"":"及原始数据")+"留存天数");
          days.type="number"; days.min="1"; days.max="36500"; days.value="1"; days.required=true;
          label.append(days);
          actions.append(label);
        }
        if(s.platform==="douyin"){
          if(s.purpose==="latest_one" && ["list_unavailable","no_new_visible_cards","latest_unconfirmed"].includes(s.reason_code))
            actions.append(meta("未确认主页最新作品。可粘贴该作者的公开作品链接，只获取指定作品。"));
          const link=element("input");
          link.placeholder="抖音作品或分享链接";
          link.setAttribute("aria-label",link.placeholder);
          link.required=true;link.maxLength=2048;
          actions.append(link,button("获取指定作品",()=>{
            if(!link.reportValidity() || (s.storage_pending && !days.reportValidity())) return;
            return mutate(service(path+"works","POST",{...operation(),input:link.value,
              ...(s.storage_pending?{storage_days:days.valueAsNumber}:{})}),"已提交指定作品，核对作者后入库。");
          },true));
        }
        actions.append(button(s.platform==="douyin"?"从主页获取最新一条":"获取最新一条",()=>{
          if (s.storage_pending && !days.reportValidity()) return;
          return mutate(api(old+"collection-jobs","POST",
            {...operation(),...(s.storage_pending?{storage_days:days.valueAsNumber}:{}),
            ...(s.platform==="wechat"?{collector_type:"weixinmp_v2"}:{})}),"已提交单次采集。");
        },true));
      }
      if (!active && !s.storage_pending && s.platform!=="douyin" && s.external_account_id) {
        const selector = frequency(s.schedule_enabled?s.interval_seconds:0);
        actions.append(selector,button("保存频率",()=>mutate(api(old+"collection-schedule","PUT",
          {enabled:Boolean(+selector.value),interval_seconds:+selector.value||s.interval_seconds||3600}),"已保存频率。")));
      }
      const action = paused?"resume":"pause";
      actions.append(button(paused?"恢复采集":"暂停采集",()=>mutate(api(old+"actions/"+action,"POST"),paused?"已恢复。":"已暂停。")));
    }
    if (s.subscribed || s.business_status!=="archived") {
      actions.append(button(s.subscribed?"取消关注":"恢复关注",()=>mutate(
        service(path+(s.subscribed?"unsubscribe":"subscribe"),"POST",operation()),
        s.subscribed?"已取消本人关注，历史内容按原规则保留。":"已恢复关注。")));
    }
    actions.append(button("刷新状态",refreshStatus),button("查看最新入库",async()=>{
      clearTimeout(timer);
      const items = (await service(path+"contents?limit=1")).items;
      if (rev!==revision) return;
      if (!items.length) { message.textContent="该来源暂无已入库文章。"; return; }
      const d = await service("contents/"+items[0].id);
      if (rev!==revision) return;
      panel.querySelector(".follow-article")?.remove();
      const article = element("div",undefined,"follow-article");
      article.append(latestArticle(d),meta(d.author_name,stamp(d.published_at),d.ready_media_count+" 个媒体可读"),
        element("div",d.body_text || "暂无可读正文","follow-body"));
      panel.append(article);
    }));
    if (active && s.subscribed && ticks<20) {
      clearTimeout(timer);
      timer = setTimeout(async()=>{
        if (rev!==revision) return;
        try { await manage(sid,rev,ticks+1); }
        catch (e) { if (rev===revision) message.textContent=reason(e.message); }
      },3000);
    }
  }
})();
