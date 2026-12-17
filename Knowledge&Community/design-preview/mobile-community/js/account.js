// 身份与账号：登录、首次激活、重置密码、个人资料、账号与安全、修改密码；管理员：成员、举报、引用许可、操作记录。
import { gapTag, avatar, banner, busy, button, confirmSheet, el, failText, go, icon, read, replace, sheet, skeleton, stateBlock, toast, topbar, when, write } from "./core.js";
import { audit, people, reports, session, sessions, sourceById, sources } from "./data.js";
import { person } from "./opinion.js";

const isAdmin = () => session.me.role === "admin";
const field = (label, input, extra) => el("label", "field", el("span", null, label), input, extra || null);
function input(type = "text", attrs = {}) {
  const node = el("input", "input");
  node.type = type;
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}
function password(placeholder, autocomplete) {
  const node = input("password", { autocomplete, placeholder, maxlength: "128" });
  const eye = button("icon-btn", icon("eye"), () => { const show = node.type === "password"; node.type = show ? "text" : "password"; eye.replaceChildren(icon(show ? "eyeOff" : "eye")); eye.setAttribute("aria-label", show ? "隐藏密码" : "显示密码"); }, { "aria-label": "显示密码" });
  return { node, wrap: el("div", "pw", node, eye) };
}
function rules(pw, login) {
  const list = el("ul", "rules");
  const paint = () => {
    const v = pw.value;
    list.replaceChildren(el("li", v.length >= 15 && v.length <= 128 ? "ok" : null, "15–128 个字符，可以是一句好记的话"), el("li", v && v !== login() ? "ok" : null, "不能与账号相同"));
  };
  pw.addEventListener("input", paint);
  paint();
  return list;
}

// ── 登录 / 首次激活 / 重置密码 ──
export function loginPage(page, { query, path }) {
  const mode = path.endsWith("/activate") ? "activate" : path.endsWith("/reset") ? "reset" : "login";
  const next = query.get("next") || "/";
  const box = el("main", "login");
  const brandMark = el("span", "brand-mark");
  brandMark.setAttribute("aria-hidden", "true");
  box.append(el("div", "login-brand", brandMark, "领宽科技"));
  const notice = el("div");
  if (query.get("changed")) notice.append(banner("ok", "密码已更新，所有设备都已退出。请用新密码登录。"));
  if (query.get("expired")) notice.append(banner("warn", "登录已过期，请重新登录。登录后会回到你刚才的页面，上一位用户的私人内容已从本机清除。"));
  // 评审台用地址参数 demo= 直接查看几种失败提示，产品画面里不放评审控件。
  const demo = { wrong: ["danger", "账号或密码不正确。如果账号已停用或尚未激活，也会看到这条提示，请联系企业管理员。"], locked: ["danger", "尝试次数过多，请 10 分钟后再试。"], offline: ["danger", "网络连接失败，请检查网络后重试。输入的内容已保留。"] }[query.get("demo")];
  if (demo) notice.append(banner(...demo));
  let org = "lingkuan";
  const orgInput = input("text", { autocomplete: "organization", value: org, maxlength: "64" });
  const orgChip = el("div", "org-chip", icon("building"), el("span", null, "企业 ", el("b", null, org)), button(null, "更换", () => { orgChip.replaceWith(field("企业代码", orgInput)); orgInput.focus(); }));
  const account = input("text", { autocomplete: "username", placeholder: "例如 reader.chen", autocapitalize: "none", spellcheck: "false", maxlength: "64" });
  const accErr = el("p", "err");
  if (mode === "login") {
    const pw = password("输入密码", "current-password");
    const pwErr = el("p", "err");
    const submit = button("btn primary block", "登录", () => signIn());
    box.append(el("h1", null, "企业成员登录"), el("p", "lead", "手机和电脑使用同一账号，划线、笔记和收藏两端同步。"), notice,
      el("form", "form", orgChip, field("账号", account, accErr), field("密码", pw.wrap, pwErr), submit),
      el("div", "login-links", button(null, "首次登录 · 激活账号", () => go(`/login/activate?next=${encodeURIComponent(next)}`)), button(null, "忘记密码", () => go(`/login/reset?next=${encodeURIComponent(next)}`))),
      el("p", "login-foot", "没有账号？成员账号由企业管理员开通，不提供公开注册。", el("br"), "为保护账号安全，12 小时没有操作或登录满 7 天后需要重新登录。"));
    box.querySelector("form").addEventListener("submit", (event) => { event.preventDefault(); signIn(); });
    async function signIn() {
      accErr.textContent = ""; pwErr.textContent = ""; account.removeAttribute("aria-invalid"); pw.node.removeAttribute("aria-invalid");
      if (!account.value.trim()) { accErr.textContent = "请输入账号"; account.setAttribute("aria-invalid", "true"); account.focus(); return; }
      if (!pw.node.value) { pwErr.textContent = "请输入密码"; pw.node.setAttribute("aria-invalid", "true"); pw.node.focus(); return; }
      await busy(submit, async () => {
        try {
          await write(() => true, { delay: 650 });
          session.role = account.value.trim() === "demo.admin" ? "admin" : "member";
          parent.postMessage({ type: "role", role: session.role }, "*");
          document.dispatchEvent(new Event("signed-in"));
          replace(next);
        } catch (error) { notice.replaceChildren(banner("danger", error.status === 0 ? "网络连接失败，请检查网络后重试。输入的内容已保留。" : failText(error, "登录"))); }
      }, "登录中…");
    }
  } else {
    const code = input("text", { autocomplete: "one-time-code", inputmode: "text", placeholder: mode === "activate" ? "管理员提供的激活码" : "管理员提供的重置码", maxlength: "64" });
    const pw = password("设置新密码", "new-password");
    const again = password("再输入一次", "new-password");
    const err = el("p", "err");
    const submit = button("btn primary block", mode === "activate" ? "激活并登录" : "重置并登录", () => finish());
    box.append(button("tb-text", [icon("back"), "返回登录"], () => replace(`/login?next=${encodeURIComponent(next)}`)),
      el("h1", null, mode === "activate" ? "首次登录：激活账号" : "重置密码"),
      el("p", "lead", mode === "activate" ? "企业管理员开通账号后会给你一个激活码，24 小时内有效。" : "请联系企业管理员生成重置码。重置码 15 分钟内有效，只能使用一次。"),
      notice,
      el("form", "form", orgChip, field("账号", account, accErr), field(mode === "activate" ? "激活码" : "重置码", code), field("新密码", pw.wrap, rules(pw.node, () => account.value.trim())), field("确认新密码", again.wrap, err), submit),
      el("p", "login-foot", mode === "reset" ? "管理员看不到你的新密码。重置后，其他设备上的登录会失效。" : "激活后即可在手机和电脑上登录。"));
    box.querySelector("button.tb-text").style.cssText = "align-self:flex-start;display:inline-flex;align-items:center;gap:2px;margin:18px 0 -8px -10px";
    box.querySelector("form").addEventListener("submit", (event) => { event.preventDefault(); finish(); });
    async function finish() {
      err.textContent = "";
      if (!account.value.trim() || !code.value.trim()) { err.textContent = "请填写账号和" + (mode === "activate" ? "激活码" : "重置码"); return; }
      if (pw.node.value.length < 15) { err.textContent = "新密码至少 15 个字符"; pw.node.focus(); return; }
      if (pw.node.value !== again.node.value) { err.textContent = "两次输入的密码不一致"; again.node.focus(); return; }
      await busy(submit, async () => {
        try { await write(() => true, { delay: 700 }); session.role = "member"; parent.postMessage({ type: "role", role: "member" }, "*"); toast(mode === "activate" ? "账号已激活" : "密码已重置"); document.dispatchEvent(new Event("signed-in")); replace(next); }
        catch (error) { notice.replaceChildren(banner("danger", error.status === 0 ? "网络连接失败，请重试。输入的内容已保留。" : "激活码或重置码无效或已过期，请联系管理员重新生成。")); }
      }, "提交中…");
    }
  }
  page.append(box);
}

// ── 个人资料 ──
export function profilePage(page) {
  const me = session.me;
  const save = button("tb-text primary", "保存", () => submit(), { disabled: "" });
  const nick = input("text", { maxlength: "40", value: me.name });
  const bio = el("textarea", "input");
  bio.maxLength = 500; bio.value = me.bio || ""; bio.placeholder = "介绍你的研究方向，同事在你的观点里能看到";
  const count = el("span", "counter", `${bio.value.length} / 500`);
  const status = el("div");
  const face = avatar(me, "lg");
  const dirty = () => { save.disabled = !(nick.value.trim() && (nick.value.trim() !== me.name || bio.value !== (me.bio || ""))); };
  nick.addEventListener("input", dirty);
  bio.addEventListener("input", () => { count.textContent = `${bio.value.length} / 500`; dirty(); });
  const file = el("input");
  file.type = "file"; file.accept = "image/jpeg,image/png,image/webp"; file.hidden = true;
  file.addEventListener("change", () => { const f = file.files[0]; file.value = ""; if (!f) return; if (f.size > 2 * 1024 * 1024) { status.replaceChildren(banner("danger", "头像图片不能超过 2 MB。")); return; } toast("头像已更新（示例）"); });
  page.append(topbar("个人资料", { fallback: "/me", actions: [save] }),
    el("div", "me-head", face, el("span", null, button("btn ghost small", "更换头像", () => file.click()), el("small", null, "JPG、PNG、WebP，不超过 2 MB")), file),
    el("div", "form", status, field("昵称", nick, el("p", "hint", "同事在观点、评论和消息里看到的名字，最多 40 字")), el("label", "field", el("span", null, "简介"), bio, count)),
    el("h2", "sec-h rule", "账号信息", el("small", null, "由企业管理员维护")),
    el("div", "rows plain", el("div", "row", el("span", "row-main", "登录账号"), el("span", "row-meta", me.login)), el("div", "row", el("span", "row-main", "企业代码"), el("span", "row-meta", session.org)), el("div", "row", el("span", "row-main", "角色"), el("span", "row-meta", isAdmin() ? "企业管理员" : "普通成员"))));
  async function submit() {
    if (!nick.value.trim()) return;
    await busy(save, async () => {
      try { await write(() => { me.name = nick.value.trim(); me.bio = bio.value; }); status.replaceChildren(); toast("资料已保存"); dirty(); }
      catch (error) { status.replaceChildren(banner("danger", failText(error, "保存"))); }
    }, "保存中");
  }
}

// ── 账号与安全 ──
export function securityPage(page) {
  const body = el("div");
  page.append(topbar("账号与安全", { fallback: "/me" }), body);
  async function load() {
    body.replaceChildren(skeleton(3));
    try { const list = await read(() => sessions.slice(), { main: true }); render(list); }
    catch (error) { body.replaceChildren(stateBlock({ tone: "error", title: "登录设备没有加载出来", action: "重试", onAction: load })); }
  }
  function render(list) {
    const others = list.filter((s) => !s.current);
    body.replaceChildren(el("h2", "sec-h", "登录设备", el("small", null, `${list.length} 台`)));
    for (const s of list) {
      const off = s.current ? null : button("btn ghost small", "下线", () => busy(off, async () => {
        try { await write(() => sessions.splice(sessions.indexOf(s), 1)); toast(`已让「${s.device}」下线`); load(); } catch (error) { toast(failText(error, "下线")); }
      }, "…"));
      body.append(el("div", "device", icon(s.device.includes("桌面") ? "laptop" : "phone"), el("span", "row-main", el("b", null, s.device, s.current ? el("span", "cur", "本机") : null), el("small", null, `${s.current ? "正在使用" : "最近活跃 " + when(s.seen)} · ${when(s.created)} 登录`)), off));
    }
    const allOthers = button("btn ghost block", `下线其他 ${others.length} 台设备`, async () => {
      if (!(await confirmSheet({ title: "下线其他设备？", text: "其他设备需要重新登录，本机保持登录。", ok: "全部下线" }))) return;
      await busy(allOthers, async () => {
        try { await write(() => { for (const s of others) sessions.splice(sessions.indexOf(s), 1); }); toast("其他设备已下线"); load(); }
        catch (error) { toast(failText(error, "下线")); load(); }
      }, "正在下线…");
    }, others.length ? {} : { disabled: "" });
    const wrap = el("div", "form", allOthers, el("p", "hint", "设备名称来自浏览器类型。12 小时没有操作或登录满 7 天后，设备会自动下线。"));
    body.append(wrap,
      el("h2", "sec-h rule", "密码"), el("div", "rows", button("row", [icon("key"), el("span", "row-main", "修改密码", el("small", null, "需要当前密码；改完后所有设备都要重新登录")), icon("chevronRight", "chev")], () => go("/me/password"))),
      el("h2", "sec-h rule", "退出"), el("div", "rows",
        button("row danger", [icon("logout"), el("span", "row-main", "退出登录", el("small", null, "只退出这台设备"))], async () => { if (await confirmSheet({ title: "退出登录？", text: "退出后，这台设备上不再显示你的划线、笔记、收藏和消息。", ok: "退出登录", danger: true })) document.dispatchEvent(new CustomEvent("sign-out", { detail: "本机" })); }),
        button("row danger", [icon("shield"), el("span", "row-main", "退出全部设备", el("small", null, "手机和电脑都需要重新登录"))], async () => { if (await confirmSheet({ title: "退出全部设备？", text: "所有设备（包括本机）都会立即退出登录。", ok: "全部退出", danger: true })) document.dispatchEvent(new CustomEvent("sign-out", { detail: "全部设备" })); })));
  }
  load();
}

export function passwordPage(page) {
  const current = password("当前密码", "current-password");
  const next = password("新密码", "new-password");
  const again = password("再输入一次", "new-password");
  const err = el("p", "err");
  const status = el("div");
  const submit = button("btn primary block", "更新密码", () => run());
  page.append(topbar("修改密码", { fallback: "/me/security", sample: false }), el("form", "form", banner("info", "修改后，包括这台设备在内的所有设备都会退出，需要用新密码重新登录。"), status, field("当前密码", current.wrap), field("新密码", next.wrap, rules(next.node, () => session.me.login)), field("确认新密码", again.wrap, err), submit, el("p", "hint", "更新后，其他设备上的登录会失效（以服务端实际处理为准）。")));
  page.querySelector("form").addEventListener("submit", (event) => { event.preventDefault(); run(); });
  async function run() {
    err.textContent = "";
    if (!current.node.value) { err.textContent = "请输入当前密码"; current.node.focus(); return; }
    if (next.node.value.length < 15) { err.textContent = "新密码至少 15 个字符"; next.node.focus(); return; }
    if (next.node.value !== again.node.value) { err.textContent = "两次输入的新密码不一致"; again.node.focus(); return; }
    await busy(submit, async () => {
      try { await write(() => true, { delay: 700 }); document.dispatchEvent(new CustomEvent("sign-out", { detail: "改密码" })); }
      catch (error) { status.replaceChildren(banner("danger", error.status === 0 ? "网络中断，密码没有更新，请重试。" : "当前密码不正确。")); }
    }, "更新中…");
  }
}

// ── 管理员：敏感操作前确认身份（服务端要求 10 分钟内重新验证） ──
let verifiedAt = 0;
function reauth() {
  if (Date.now() - verifiedAt < 10 * 60e3) return Promise.resolve(true);
  return new Promise((resolve) => {
    let ok = false;
    const pw = password("你的登录密码", "current-password");
    const err = el("p", "err");
    const go2 = button("btn primary", "确认", () => busy(go2, async () => {
      if (!pw.node.value) { err.textContent = "请输入密码"; return; }
      try { await write(() => true, { delay: 500 }); verifiedAt = Date.now(); ok = true; handle.close(); } catch (error) { err.textContent = failText(error, "验证"); }
    }, "验证中…"));
    const handle = sheet({ title: "确认是你本人", body: el("div", null, el("p", "confirm-text", "成员和权限相关的操作需要先验证密码，10 分钟内不再重复询问。"), el("div", "form", field("密码", pw.wrap, err))), foot: [go2], onClose: () => resolve(ok) });
    handle.node.querySelector(".form").style.padding = "12px 0 0";
  });
}
const adminOnly = (page, title, fallback = "/me") => {
  if (isAdmin()) return false;
  page.append(topbar(title, { fallback }), stateBlock({ tone: "denied", title: "需要企业管理员权限", text: "这个页面只对企业管理员开放；权限以服务端校验为准。" }));
  return true;
};
function codeSheet(title, code, note) {
  const copy = button("btn ghost small", [icon("copy"), "复制"], async () => { try { await navigator.clipboard.writeText(code); toast("已复制"); } catch { toast("复制失败，请手动抄写"); } });
  sheet({ title, body: el("div", null, el("p", "confirm-text", note), el("div", "code-box", el("code", null, code), copy), el("p", "sheet-note", "这个码只显示这一次，关闭后无法再次查看。请通过企业内部渠道单独发给本人。")) });
}

export function membersPage(page) {
  if (adminOnly(page, "成员管理")) return;
  let filter = "all";
  const q = input("search", { placeholder: "搜索昵称或账号" });
  q.className = "";
  const chips = el("div", "filters");
  const body = el("div");
  page.append(topbar("成员管理", { fallback: "/me", actions: [button("tb-text", "邀请", () => invite())] }), el("div", "search-wrap", el("label", "search", icon("search"), q)), chips, body);
  q.addEventListener("input", () => paint());
  async function load() { body.replaceChildren(skeleton(5)); try { await read(() => true, { main: true }); paint(); } catch (error) { body.replaceChildren(stateBlock({ tone: error.status === 403 ? "denied" : "error", title: error.status === 403 ? "需要企业管理员权限" : "成员列表没有加载出来", action: "重试", onAction: load })); } }
  const label = { active: "已激活", invited: "待激活", disabled: "已停用" };
  function paint() {
    const all = Object.values(people);
    chips.replaceChildren(...[["all", "全部", all.length], ["active", "已激活"], ["invited", "待激活"], ["disabled", "已停用"]].map(([v, l, n]) => button("chip", `${l} ${n ?? all.filter((p) => p.status === v).length}`, () => { filter = v; paint(); }, { "aria-pressed": String(filter === v) })));
    body.replaceChildren();
    const list = all.filter((p) => (filter === "all" || p.status === filter) && (!q.value || p.name.includes(q.value) || p.login.includes(q.value)));
    if (!list.length) { body.append(stateBlock({ title: "没有符合条件的成员" })); return; }
    for (const p of list) body.append(button("mem", [avatar(p, "md"), el("span", "row-main", el("b", null, p.name, p.role === "admin" ? el("span", "role", "管理员") : null), el("small", null, p.login)), el("span", `st ${p.status}`, label[p.status]), icon("chevronRight", "chev")], () => manage(p)));
  }
  function manage(p) {
    const list = el("div");
    const opt = (name, text, sub, run, cls = "") => list.append(button(`opt ${cls}`, [icon(name), el("span", null, text, sub ? el("small", null, sub) : null)], async () => { handle.close(); if (await reauth()) run(); }));
    if (p.status === "invited") opt("key", "重新生成激活码", "旧激活码立即失效，新码 24 小时内有效", async () => { try { await write(() => true); codeSheet("激活码", "LK-7Q4M-9X2D", `把激活码发给 ${p.name}，对方在登录页选择「首次登录 · 激活账号」。`); } catch (error) { toast(failText(error, "生成")); } });
    if (p.status === "active" && p.id !== session.me.id) opt("key", "生成重置码", "15 分钟内有效；对方重置后其他设备会下线", async () => { try { await write(() => true); codeSheet("重置码", "RS-31KD-QW8P", `把重置码发给 ${p.name}，对方在登录页选择「忘记密码」。`); } catch (error) { toast(failText(error, "生成")); } });
    if (p.id !== session.me.id) {
      opt("shield", p.role === "admin" ? "设为普通成员" : "设为企业管理员", "需要填写原因", () => reasonSheet(`${p.role === "admin" ? "设为普通成员" : "设为企业管理员"}：${p.name}`, async () => { p.role = p.role === "admin" ? "member" : "admin"; }));
      if (p.status !== "invited") opt(p.status === "disabled" ? "check" : "logout", p.status === "disabled" ? "启用账号" : "停用账号", p.status === "disabled" ? "恢复登录" : "立即下线全部设备，不能再登录", () => reasonSheet(`${p.status === "disabled" ? "启用" : "停用"}：${p.name}`, async () => { p.status = p.status === "disabled" ? "active" : "disabled"; }, p.status !== "disabled"), p.status === "disabled" ? "" : "danger");
    } else list.append(el("p", "sheet-note", "不能修改自己的角色或停用自己。"));
    const handle = sheet({ title: p.name, body: el("div", null, el("p", "hint", `${p.login} · ${p.role === "admin" ? "企业管理员" : "普通成员"} · ${label[p.status]}`), list) });
  }
  function reasonSheet(title, apply, danger) {
    const why = el("textarea", "input");
    why.placeholder = "原因（必填，1–500 字）"; why.maxLength = 500;
    const err = el("p", "err");
    const ok = button(`btn ${danger ? "danger" : "primary"}`, "确认", () => busy(ok, async () => {
      if (!why.value.trim()) { err.textContent = "请填写原因"; why.focus(); return; }
      try { await write(apply); audit.unshift({ id: "e" + Date.now(), actor: session.me.id, action: title.split("：")[0], target: title.split("：")[1], at: Date.now() }); handle.close(); toast("已更新"); paint(); }
      catch (error) { err.textContent = error.status === 412 ? "成员信息已被其他管理员修改，已刷新，请重新操作。" : failText(error); }
    }, "提交中…"));
    const handle = sheet({ title, body: el("div", null, el("p", "sheet-note", "调整角色或停用后，这位成员的所有设备会立即退出。"), why, err, gapTag("G25", "原因必填，但目前不会写入操作记录")), foot: [ok] });
  }
  function invite() {
    const login = input("text", { placeholder: "小写字母、数字、点、横线，3–64 位", autocapitalize: "none", maxlength: "64" });
    const nick = input("text", { placeholder: "同事看到的名字", maxlength: "40" });
    let role = "member";
    const seg = el("div", "seg", ...[["member", "普通成员"], ["admin", "企业管理员"]].map(([v, l]) => button(null, l, (e) => { role = v; for (const b of seg.children) b.setAttribute("aria-pressed", String(b === e.currentTarget)); }, { "aria-pressed": String(v === role) })));
    const err = el("p", "err");
    const ok = button("btn primary", "生成激活码", () => busy(ok, async () => {
      if (!/^[a-z0-9][a-z0-9._-]{2,63}$/.test(login.value)) { err.textContent = "账号格式不对：小写字母或数字开头，3–64 位"; login.focus(); return; }
      if (!nick.value.trim()) { err.textContent = "请填写昵称"; nick.focus(); return; }
      if (!(await reauth())) return;
      try { await write(() => { const id = "u" + Date.now(); people[id] = { id, name: nick.value.trim(), login: login.value, role, status: "invited", tone: 2 }; }); handle.close(); paint(); codeSheet("激活码", "LK-5F8R-2N7C", `已邀请 ${nick.value.trim()}。把激活码发给对方，24 小时内有效。`); }
      catch (error) { err.textContent = error.status === 409 ? "这个账号已经存在" : failText(error, "邀请"); }
    }, "提交中…"));
    const handle = sheet({ title: "邀请成员", body: el("div", "form", field("账号", login), field("昵称", nick), el("div", "field", el("span", null, "角色"), seg), err), foot: [ok] });
    handle.node.querySelector(".form").style.padding = "4px 0 0";
  }
  load();
}

export function auditPage(page) {
  if (adminOnly(page, "操作记录")) return;
  const body = el("div");
  page.append(topbar("操作记录", { fallback: "/me" }), body);
  read(() => audit, { main: true }).then((items) => {
    body.replaceChildren(el("p", "hint", "记录成员、角色、群组和引用许可的变更。私人划线、笔记和阅读历史不会出现在这里。"), gapTag("G25 G26", "变更原因不入库，也不能按时间或操作人筛选"));
    body.firstChild.style.padding = "10px var(--right) 4px var(--left)";
    body.lastChild.style.margin = "0 var(--right) 6px var(--left)";
    if (!items.length) body.append(stateBlock({ title: "还没有操作记录" }));
    for (const e of items) body.append(el("div", "log", el("p", null, el("b", null, person(e.actor).name), ` ${e.action} · ${e.target}`), el("small", null, when(e.at))));
  }, (error) => body.replaceChildren(stateBlock({ tone: error.status === 403 ? "denied" : "error", title: error.status === 403 ? "需要企业管理员权限" : "操作记录没有加载出来" })));
}

export function reportsPage(page) {
  if (adminOnly(page, "举报处理")) return;
  let tab = "pending";
  const head = el("div");
  const body = el("div");
  page.append(topbar("举报处理", { fallback: "/me" }), head, body);
  async function load() {
    const pending = reports.filter((r) => r.status === "pending").length;
    head.replaceChildren(el("nav", "subtabs", button("channel", ["待处理", el("span", "n", String(pending))], () => { tab = "pending"; load(); }, { "aria-pressed": String(tab === "pending") }), button("channel", "已处理", () => { tab = "closed"; load(); }, { "aria-pressed": String(tab === "closed") })));
    head.append(el("p", "hint", "举报人身份不向管理员显示。群组里的举报，只有已加入该群组的管理员能看到和处理（G23）。"));
    head.lastChild.style.padding = "8px var(--right) 0 var(--left)";
    body.replaceChildren(skeleton(3));
    try {
      const list = await read(() => reports.filter((r) => (tab === "pending") === (r.status === "pending")), { main: true });
      body.replaceChildren();
      if (!list.length) { body.append(stateBlock({ title: tab === "pending" ? "没有待处理的举报" : "还没有处理记录" })); return; }
      for (const r of list) {
        const node = el("div", "rep", el("div", "rep-top", el("b", null, r.target === "post" ? "观点被举报" : "评论被举报"), el("time", null, when(r.at))),
          el("div", "cite", el("span", "cite-post", avatar(person(r.author), "xs"), el("b", null, person(r.author).name), el("span", null, r.where)), el("span", "cite-body", r.excerpt)),
          el("p", "rep-reason", el("span", null, "原因："), r.reason));
        if (r.status === "pending") node.append(el("div", "acts", button("btn ghost small", "驳回", () => decide(r, "dismissed")), button("btn danger small", "下架内容", () => decide(r, "hidden"))));
        else node.append(el("p", "rep-reason", el("span", `verdict ${r.status}`, r.status === "hidden" ? "已下架" : "已驳回"), ` · ${person(r.reviewer).name} · ${when(r.decided)} · ${r.note}`));
        body.append(node);
      }
      if (tab === "closed") body.append(el("p", "foot-note", "下架目前不能撤销；如需恢复，需要后端补充恢复接口（见接口缺口清单）。"));
    } catch (error) { body.replaceChildren(stateBlock({ tone: "error", title: "举报没有加载出来", action: "重试", onAction: load })); }
  }
  function decide(r, verdict) {
    const why = el("textarea", "input");
    why.placeholder = "处理说明（必填，举报人和操作记录可见）"; why.maxLength = 500;
    const err = el("p", "err");
    const ok = button(`btn ${verdict === "hidden" ? "danger" : "primary"}`, verdict === "hidden" ? "确认下架" : "确认驳回", () => busy(ok, async () => {
      if (!why.value.trim()) { err.textContent = "请填写处理说明"; why.focus(); return; }
      try { await write(() => Object.assign(r, { status: verdict, reviewer: session.me.id, decided: Date.now(), note: why.value.trim() })); handle.close(); toast(verdict === "hidden" ? "已下架" : "已驳回"); load(); }
      catch (error) { err.textContent = error.status === 409 ? "这条举报已被其他管理员处理，已刷新列表。" : failText(error, "处理"); }
    }, "提交中…"));
    const handle = sheet({ title: verdict === "hidden" ? "下架被举报的内容" : "驳回举报", body: el("div", null, el("p", "confirm-text", verdict === "hidden" ? "下架后作者和所有成员都看不到这条内容，目前不能撤销。" : "内容保持可见，举报记为已驳回。"), why, err), foot: [ok] });
  }
  load();
}

export function quotesPage(page) {
  if (adminOnly(page, "来源引用许可")) return;
  const body = el("div");
  page.append(topbar("来源引用许可", { fallback: "/me" }), body);
  function paint() {
    body.replaceChildren(banner("info", "阅读权限和引用权限分开管理：关闭引用后，成员仍能阅读和私人划线，但不能把原文片段发到企业广场。"));
    const rows = el("div", "rows");
    for (const s of sources) rows.append(button("row", [icon("link"), el("span", "row-main", s.name, el("small", null, s.allow ? `允许引用 · 每次最多 ${s.max} 字` : `未开通 · ${s.basis}`)), el("span", `st ${s.allow ? "active" : "disabled"}`, s.allow ? "已开通" : "未开通"), icon("chevronRight", "chev")], () => edit(s)));
    body.append(rows, gapTag("G17", "没有来源许可列表接口：降级时按来源的最新文章逐个读取，授权依据无法回显"));
    body.lastChild.style.margin = "14px var(--right) 0 var(--left)";
  }
  function edit(s) {
    const allow = el("input"); allow.type = "checkbox"; allow.checked = s.allow;
    const max = input("number", { min: "0", max: "12000", value: String(s.max) });
    const basis = input("text", { value: s.basis, maxlength: "200", placeholder: "依据，例如：已签署转载授权" });
    const err = el("p", "err");
    const ok = button("btn primary", "保存", () => busy(ok, async () => {
      const n = Number(max.value);
      if (allow.checked && !(n > 0 && n <= 12000)) { err.textContent = "单次摘录上限需在 1–12000 字之间"; return; }
      if (!basis.value.trim()) { err.textContent = "请填写依据"; return; }
      if (!(await reauth())) return;
      try { await write(() => Object.assign(s, { allow: allow.checked, max: allow.checked ? n : 0, basis: basis.value.trim() })); audit.unshift({ id: "e" + Date.now(), actor: session.me.id, action: allow.checked ? "开通来源引用" : "关闭来源引用", target: s.name, reason: basis.value.trim(), at: Date.now() }); handle.close(); toast("引用许可已更新"); paint(); }
      catch (error) { err.textContent = error.status === 412 ? "已被其他管理员修改，已刷新，请重新确认。" : failText(error, "保存"); }
    }, "保存中…"));
    const handle = sheet({ title: s.name, body: el("div", "form", el("label", "check", allow, "允许成员引用这个来源的原文"), field("单次摘录上限（字）", max), field("依据", basis), err, el("p", "hint", "已经发布的观点保留发布时的引文；关闭后新发布的观点不能再引用。")), foot: [ok] });
    handle.node.querySelector(".form").style.padding = "4px 0 0";
  }
  read(() => sources, { main: true }).then(paint, () => body.replaceChildren(stateBlock({ tone: "error", title: "来源列表没有加载出来" })));
}
export { sourceById };
