"use strict";
const $ = id => document.getElementById(id);
const params = new URLSearchParams(location.search);
const fromReader = params.get("reader") === "1";
const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("tang-auth") : null;
const role = value => value === "admin" ? "管理员" : "普通成员";
const at = date => new Date(date).toLocaleString("zh-CN", { hour12: false });
const fields = form => Object.fromEntries(new FormData(form));
const notice = text => { $("status").textContent = text; };
const actions = { login:"登录", logout:"退出", activate:"激活账号", issue_activate:"签发激活码",
  issue_reset:"签发重置码", reset:"重置密码", invite_member:"邀请普通成员", invite_admin:"邀请管理员",
  member_member_disabled:"停用普通成员", member_admin_disabled:"停用管理员", profile_updated:"更新资料",
  logout_all:"退出所有设备", password_changed:"修改密码", reauthenticate:"再次验证", revoke_device:"下线设备",
  ownership_apply:"来源转为企业公共", legacy_bound:"旧成员绑定账号" };
const errors = {401:"登录信息无效，或会话已结束。请核对企业、账号和密码。",403:"请核对当前密码、操作权限或重新登录。",
  404:"记录已失效，请刷新。",409:"账号已存在或该操作与当前状态冲突。",412:"另一台设备已更新这条记录，请刷新后重试。",
  413:"请选择不超过 2 MB 的图片。",422:"请检查填写的内容、密码强度、验证码或图片格式。",429:"尝试过于频繁，请稍后再试。"};
let session, mode, revision, cursor, reader = false;
const names = new Map();
function handle(task) {
  return async event => {
    event?.preventDefault();
    const button = event?.submitter || event?.currentTarget;
    if (button?.tagName === "BUTTON") button.disabled = true;
    notice("");
    try { await task(event); } catch (error) { notice(error.message || "操作失败，请重新尝试。"); }
    finally { if (button) button.disabled = false; }
  };
}
async function api(path, method="GET", body, match) {
  const headers = {};
  if (session) headers["X-Session-ID"] = session.session_id;
  const upload = body instanceof File;
  if (session && method !== "GET") headers["X-CSRF-Token"] = session.csrf_token;
  if (match !== undefined) headers["If-Match"] = String(match);
  if (body) headers["Content-Type"] = upload ? "application/octet-stream" : "application/json";
  const result = await fetch("/v1/"+path, { method, headers, cache:"no-store",
    body:upload ? body : JSON.stringify(body) });
  reader = result.headers.get("X-Reader-Gateway") === "1";
  const data = result.status === 204 ? {} : await result.json();
  if (result.ok) return data;
  if (result.status === 401 && session) location.replace("/ui/account.html");
  if (data.detail === "Reauthentication required") {
    await verify();
    return api(path, method, body, match);
  }
  const error = new Error(errors[result.status] || "服务暂时不可用，请稍后重试。");
  error.status = result.status;
  throw error;
}
function verify() {
  return new Promise((resolve, reject) => {
    const box = $("verify");
    let confirmed = false;
    box.onclose = () => {
      $("reauth").reset();
      if (!confirmed) reject(new Error("已取消操作。"));
    };
    $("cancel").onclick = () => box.close();
    $("reauth").onsubmit = handle(async () => {
      try {
        await api("auth/reauthenticate","POST",fields($("reauth")));
        confirmed = true;
        resolve();
      } catch (error) { confirmed = true; reject(error); }
      finally { box.close(); }
    });
    box.showModal();
  });
}
function entry(value) {
  mode = value;
  const login = value === "login";
  $("credentials").hidden = $("credentials").disabled = !login;
  $("recovery").hidden = $("recovery").disabled = login;
  $("entryTitle").textContent = login ? "成员登录" : value === "activate" ? "首次激活" : "重置密码";
  $("enter").textContent = login ? "登录" : value === "activate" ? "激活账号" : "确认重置";
  for (const button of document.querySelectorAll("[data-mode]")) button.hidden = login === (button.dataset.mode === "login");
}
for (const button of document.querySelectorAll("[data-mode]")) button.onclick = handle(() => entry(button.dataset.mode));
$("access").onsubmit = handle(async () => {
  const data = fields($("access"));
  if (mode !== "login") {
    await api(mode === "activate" ? "auth/activate" : "auth/password/reset","POST",data);
    $("access").reset();
    entry("login");
    return notice("设置成功，请使用新密码登录。");
  }
  data.device_label = matchMedia("(max-width: 760px)").matches ? "手机浏览器" : "桌面浏览器";
  session = await api("auth/login","POST",data);
  $("access").reset();
  channel?.postMessage("changed");
  if (reader && fromReader) return location.replace("/");
  await home();
});
function line(list,title,subtitle) {
  const row = document.createElement("div");
  row.className = "line";
  const caption = document.createElement("small");
  caption.textContent = subtitle;
  row.append(title, caption);
  $(list).append(row);
  return row;
}
function action(row,text,fn) {
  const b = document.createElement("button");
  b.textContent = text;
  b.onclick = handle(fn);
  row.append(b);
}
function profile(data) {
  revision = data.revision;
  for (const key of ["nickname","bio"]) $("profile").elements[key].value = data[key];
  $("hello").textContent = data.nickname;
  $("photo").replaceChildren(Array.from(data.nickname)[0]);
  if (data.avatar_url) {
    const img = new Image();
    img.alt = data.nickname;
    img.src = data.avatar_url+"?v="+revision;
    $("photo").replaceChildren(img);
  }
  $("remove").hidden = !data.avatar_url;
}
$("profile").onsubmit = handle(async () => {
  profile(await api("me","PATCH",fields($("profile")),revision));
  notice("资料已保存。");
});
$("avatar").onchange = handle(async () => {
  const file = $("avatar").files[0];
  if (!file) return;
  $("avatar").value = "";
  if (file.size > 2097152) throw new Error(errors[413]);
  profile(await api("me/avatar","PUT",file,revision));
});
$("remove").onclick = handle(async () => profile(await api("me/avatar","DELETE",undefined,revision)));
async function devices() {
  const {items} = await api("auth/sessions");
  $("devices").replaceChildren();
  for (const item of items) {
    const row = line("devices",item.device_label+(item.current ? " · 当前设备" : ""),"最近使用 "+at(item.last_seen_at));
    if (!item.current) action(row,"下线",async () => {
      await api("auth/sessions/"+item.id,"DELETE");
      await devices();
    });
  }
}
function finish() {
  channel?.postMessage("changed");
  location.replace("/ui/account.html"+(reader ? "?reader=1" : ""));
}
$("exit").onclick = handle(async () => { await api("auth/logout","POST"); finish(); });
$("exitAll").onclick = handle(async () => {
  if (confirm("确认退出所有设备？")) { await api("auth/logout-all","POST"); finish(); }
});
$("change").onsubmit = handle(async () => {
  await api("auth/password/change","POST",fields($("change")));
  finish();
});
async function issue(person) {
  const purpose = person.status === "invited" ? "activate" : "reset";
  const label = purpose === "activate" ? "激活码" : "重置码";
  if (!confirm("为 "+person.login+" 生成"+label+"？旧验证码将失效。")) return;
  const data = await api("admin/members/"+person.user_id+"/tickets","POST",{purpose});
  $("codeTitle").textContent = person.login+" · "+label;
  $("expires").textContent = "有效至 "+at(data.expires_at);
  const output = $("code").querySelector("output");
  output.textContent = data.ticket;
  $("code").onclose = () => { output.textContent = ""; };
  $("code").querySelector("button").onclick = () => $("code").close();
  $("code").showModal();
  await audit();
}
async function change(person,values,reason) {
  if (!confirm(reason+" · "+person.login+"？该成员需要重新登录。")) return;
  await api("admin/members/"+person.user_id,"PATCH",{...values,reason},person.revision);
  await members();
}
async function members(next) {
  const data = await api("admin/members"+(next ? "?cursor="+next : ""));
  if (!next) $("members").replaceChildren();
  for (const person of data.items) {
    names.set(person.user_id,person.login);
    const row = line("members",person.nickname+" · "+person.login,
      role(person.role)+" · "+({invited:"待激活",active:"正常",disabled:"已停用"})[person.status]);
    if (person.user_id === session.user_id) continue;
    const disabled = person.status === "disabled";
    if (!disabled) action(row,person.status === "invited" ? "生成激活码" : "重置密码",() => issue(person));
    const status = disabled ? "active" : "disabled";
    const label = disabled ? "启用账号" : "停用账号";
    action(row,label,() => change(person,{status},label));
    const target = person.role === "admin" ? "member" : "admin";
    action(row,"设为"+role(target),() => change(person,{role:target},"设为"+role(target)));
  }
  cursor = data.next_cursor;
  $("more").hidden = !cursor;
  await audit();
}
$("more").onclick = handle(() => members(cursor));
$("invite").onsubmit = handle(async () => {
  const body = fields($("invite"));
  if (body.role === "admin" && !confirm("确认授予企业管理权限？")) return;
  const person = await api("admin/members","POST",body);
  $("invite").reset();
  await members();
  await issue({...body,...person});
});
async function audit() {
  const {items} = await api("admin/audit-events?limit=8");
  $("events").replaceChildren();
  for (const item of items) line("events", (names.get(item.actor_id) || item.actor_kind)+" · "+(actions[item.action] || item.action),
    at(item.created_at)+" · "+(item.result === "success" ? "成功" : item.result));
}
$("reloadEvents").onclick = handle(audit);
async function home() {
  $("signin").hidden = $("kicker").hidden = true;
  $("home").hidden = $("top").hidden = false;
  for (const link of document.querySelectorAll(".reader")) link.hidden = !reader;
  $("identity").textContent = session.org_code+" / "+session.login+" · "+role(session.role);
  $("admin").hidden = session.role !== "admin";
  profile(await api("me"));
  await devices();
  if (session.role === "admin") await members();
}
if (channel) channel.onmessage = () => location.reload();
window.addEventListener("pageshow",event => { if (event.persisted) location.reload(); });
handle(async () => {
  try { session = await api("auth/session"); }
  catch (e) {
    if (e.status !== 401) throw e;
    $("signin").hidden = false;
    entry("login");
    return;
  }
  await home();
})();
