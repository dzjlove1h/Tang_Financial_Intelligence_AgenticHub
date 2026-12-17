// 群组：我的群组、群组页、成员编辑（管理员，先核对差异再保存）、变更记录、归档。
import { ApiError, avatar, back, banner, busy, button, confirmSheet, el, failText, go, icon, read, replace, sheet, skeleton, stateBlock, toast, topbar, when, write } from "./core.js";
import { groupById, groupLog, groups, joined, people, session } from "./data.js";
import { opItem, visiblePosts } from "./opinion.js";

const isAdmin = () => session.me.role === "admin";

export function groupList(page) {
  const create = isAdmin() ? button("tb-text", "新建", () => go("/plaza/group/new/edit")) : null;
  const body = el("div");
  page.append(topbar(isAdmin() ? "群组管理" : "我的群组", { fallback: "/plaza", actions: [create] }), body);
  async function load() {
    body.replaceChildren(skeleton(3));
    try {
      const list = await read(() => groups.filter((g) => isAdmin() || joined(g)), { main: true });
      body.replaceChildren();
      if (isAdmin()) body.append(banner("info", "管理员可以管理所有群组的成员，但只有加入群组后才能看到组内观点。"));
      const active = list.filter((g) => !g.archived_at);
      if (!active.length) { body.append(stateBlock({ title: "你还没有加入任何群组", text: "群组由企业管理员创建。加入后，组内观点只有组内成员能看到。" })); return; }
      const rows = el("div", "rows");
      for (const g of active) {
        const member = joined(g);
        rows.append(button("row", [icon("people"), el("span", "row-main", g.name, el("small", null, member ? "已加入 · 组内观点仅成员可见" : "未加入 · 看不到组内观点")), isAdmin() ? el("span", "row-meta", "管理") : null, icon("chevronRight", "chev")],
          () => go(member ? `/plaza/group/${g.id}` : `/plaza/group/${g.id}/edit`)));
      }
      body.append(el("h2", "sec-h", "进行中", el("small", null, `${active.length} 个`)), rows);
      const archived = list.filter((g) => g.archived_at);
      if (archived.length && isAdmin()) {
        const box = el("details");
        box.append(el("summary", "sec-h", `已归档 ${archived.length} 个`, el("small", null, "只读，成员看不到")));
        for (const g of archived) box.append(button("row", [icon("archive"), el("span", "row-main", g.name, el("small", null, `${when(g.archived_at)} 归档`)), icon("chevronRight", "chev")], () => go(`/plaza/group/${g.id}/log`)));
        body.append(box);
      }
    } catch (error) { body.replaceChildren(stateBlock({ tone: "error", title: "群组没有加载出来", action: "重试", onAction: load })); }
  }
  load();
}

export function groupPage(page, { params }) {
  const g = groupById(params.id);
  const body = el("div");
  const menu = button("icon-btn", icon("more"), () => openMenu(), { "aria-label": "群组操作" });
  const fab = button("fab-write", [icon("pen"), "在组内写观点"], () => go(`/plaza/compose?group=${g.id}`));
  page.append(topbar(g?.name || "群组", { fallback: "/plaza/groups", actions: [menu] }), body);
  async function load() {
    body.replaceChildren(skeleton(4));
    fab.remove();
    try {
      const items = await read(() => { if (!g || !joined(g)) throw new ApiError(403, "不在群组"); return visiblePosts(g.id); }, { main: true });
      body.replaceChildren(el("div", "d-scope", icon("lock"), "仅组内成员可见 · 组内内容不能被引用到企业公开区或其他群组"));
      body.firstChild.style.padding = "10px var(--right) 2px var(--left)";
      if (!items.length) body.append(stateBlock({ title: "组里还没有观点", text: "在组内发布的观点、回复和引用都只在组内。", action: "在组内写观点", onAction: () => fab.click() }));
      const list = el("div");
      items.forEach((post) => list.append(opItem(post, { showGroup: false })));
      body.append(list);
      page.append(fab);
    } catch (error) {
      body.replaceChildren(error.status === 403
        ? stateBlock({ tone: "denied", title: g ? `你不在「${g.name}」` : "群组不存在", text: "组内观点只有成员可见；管理员也需要先把自己加入群组。已打开的组内内容已从本机清除。", action: isAdmin() && g ? "管理成员" : "回到我的群组", onAction: () => replace(isAdmin() && g ? `/plaza/group/${g.id}/edit` : "/plaza/groups") })
        : stateBlock({ tone: "error", title: "组内观点没有加载出来", action: "重试", onAction: load }));
    }
  }
  function openMenu() {
    if (!g) return;
    const list = el("div");
    const opt = (name, label, note, run, cls = "") => list.append(button(`opt ${cls}`, [icon(name), el("span", null, label, note ? el("small", null, note) : null)], () => { handle.close(); run(); }));
    if (isAdmin()) {
      opt("people", "编辑名称与成员", "保存前会列出加入和移出的名单", () => go(`/plaza/group/${g.id}/edit`));
      opt("list", "变更记录", "谁在什么时候改了名称或成员", () => go(`/plaza/group/${g.id}/log`));
      opt("archive", "归档群组", "归档后成员看不到组内观点，记录保留", async () => {
        if (!(await confirmSheet({ title: `归档「${g.name}」？`, text: "归档后所有成员（包括你）都看不到组内观点，也不能再发布；变更记录保留。", ok: "归档", danger: true }))) return;
        try { await write(() => { g.archived_at = Date.now(); }); toast("已归档"); document.dispatchEvent(new Event("plaza-changed")); replace("/plaza/groups"); } catch (error) { toast(failText(error, "归档")); }
      }, "danger");
    }
    opt("logout", "退出群组", "退出后看不到组内观点；你发布过的内容仍留在组内", async () => {
      if (!(await confirmSheet({ title: `退出「${g.name}」？`, text: "退出后你将看不到组内观点、组内搜索结果和收藏的组内内容。你发布过的观点和评论仍留在组内。", ok: "退出", danger: true }))) return;
      try { await write(() => { g.members = g.members.filter((id) => id !== session.me.id); g.revision += 1; }); toast("已退出群组，相关内容已从本机清除"); document.dispatchEvent(new Event("plaza-changed")); replace("/plaza/groups"); }
      catch (error) { toast(failText(error, "退出群组")); }
    }, "danger");
    const handle = sheet({ title: g.name, body: list });
  }
  load();
}

export function groupEdit(page, { params }) {
  const creating = params.id === "new";
  const g = creating ? { id: "new", name: "", members: [session.me.id], revision: 0 } : groupById(params.id);
  if (!isAdmin()) { page.append(topbar("编辑群组", { fallback: "/plaza/groups" }), stateBlock({ tone: "denied", title: "需要企业管理员权限", text: "群组由企业管理员创建和维护。" })); return; }
  const before = new Set(g.members);
  const chosen = new Set(g.members);
  const name = el("input", "input");
  name.value = g.name; name.maxLength = 48; name.placeholder = "例如：宏观策略组";
  const nameErr = el("p", "err");
  const q = el("input");
  q.type = "search"; q.placeholder = "搜索成员昵称或账号";
  let filter = "all";
  const chips = el("div", "filters");
  const list = el("div");
  const summary = el("span");
  const review = button("btn primary small", "核对变更", () => openReview(), { disabled: "" });
  const bar = el("div", "diff-bar", summary, review);
  page.append(...[topbar(creating ? "新建群组" : "编辑群组", { fallback: "/plaza/groups" }),
    el("div", "form", el("label", "field", el("span", null, "群组名称"), name, nameErr)),
    !creating && !joined(g) ? banner("info", "你不在这个群组里。勾选自己即可加入，加入后才能看到组内观点。") : null,
    el("div", "search-wrap", el("label", "search", icon("search"), q)), chips, list, bar].filter(Boolean));
  const roster = Object.values(people).filter((p) => p.status !== "invited");
  function paintChips() {
    const opts = [["all", "全部"], ["in", `已选 ${chosen.size}`], ["out", "未选"]];
    chips.replaceChildren(...opts.map(([v, label]) => button("chip", label, () => { filter = v; paintChips(); paintList(); }, { "aria-pressed": String(filter === v) })),
      button("chip", "选中当前结果", () => { for (const p of visible()) if (p.status === "active") chosen.add(p.id); paintChips(); paintList(); }));
  }
  const visible = () => roster.filter((p) => (!q.value || p.name.includes(q.value) || p.login.includes(q.value)) && (filter === "all" || (filter === "in") === chosen.has(p.id)));
  function paintList() {
    list.replaceChildren();
    const rows = visible();
    if (!rows.length) list.append(el("p", "end-note", "没有匹配的成员"));
    for (const p of rows) {
      const box = el("input");
      box.type = "checkbox"; box.checked = chosen.has(p.id); box.disabled = p.status === "disabled";
      box.setAttribute("aria-label", `${p.name}${box.checked ? "已在群组" : "不在群组"}`);
      box.addEventListener("change", () => { box.checked ? chosen.add(p.id) : chosen.delete(p.id); paintChips(); paintDiff(); });
      list.append(el("label", "mem", avatar(p, "md"), el("span", "row-main", el("b", null, p.name), el("small", null, `${p.login}${p.id === session.me.id ? " · 你" : ""}${p.status === "disabled" ? " · 已停用，不能加入" : ""}`)), box));
    }
    paintDiff();
  }
  function diff() {
    return { add: [...chosen].filter((id) => !before.has(id)), remove: [...before].filter((id) => !chosen.has(id)), renamed: name.value.trim() !== g.name };
  }
  function paintDiff() {
    const d = diff();
    summary.replaceChildren(...(d.add.length || d.remove.length || d.renamed ? [d.add.length ? el("b", "add", `加入 ${d.add.length}`) : null, d.add.length && d.remove.length ? " · " : null, d.remove.length ? el("b", "rm", `移出 ${d.remove.length}`) : null, d.renamed ? ((d.add.length || d.remove.length) ? " · 改名" : "改名") : null].filter(Boolean) : ["没有改动"]));
    review.disabled = !(d.add.length || d.remove.length || d.renamed);
  }
  function openReview() {
    const value = name.value.trim();
    if (!value) { name.setAttribute("aria-invalid", "true"); nameErr.textContent = "请填写群组名称（1–48 字）"; name.focus(); return; }
    name.removeAttribute("aria-invalid"); nameErr.textContent = "";
    const d = diff();
    const names = (ids) => ids.map((id) => people[id].name).join("、");
    const status = el("div");
    const ok = button("btn primary", "确认保存", () => busy(ok, async () => {
      try {
        await write(() => { g.name = value; g.members = [...chosen]; g.revision += 1; if (creating) { g.id = "g" + Date.now(); groups.push(g); } (groupLog[g.id] ||= []).unshift({ actor: session.me.id, what: creating ? `创建群组，加入 ${names(d.add.filter((id) => id !== session.me.id)) || "（仅自己）"}` : [d.renamed ? `改名为「${value}」` : "", d.add.length ? `加入 ${names(d.add)}` : "", d.remove.length ? `移出 ${names(d.remove)}` : ""].filter(Boolean).join("，"), at: Date.now() }); });
        handle.close(); toast(creating ? "群组已创建" : "已保存，相关成员的页面会同步更新"); document.dispatchEvent(new Event("plaza-changed")); replace(joined(g) ? `/plaza/group/${g.id}` : "/plaza/groups");
      } catch (error) { status.replaceChildren(banner("danger", error.status === 412 ? "群组已被其他管理员修改，已载入最新名单，请重新核对。" : failText(error, "保存"))); }
    }, "保存中…"));
    const handle = sheet({ title: "核对变更", body: el("div", "diff-list",
      d.renamed ? el("div", null, el("h4", null, "名称"), el("p", null, `${g.name || "（新建）"} → ${value}`)) : null,
      d.add.length ? el("div", null, el("h4", "add", `加入 ${d.add.length} 人`), el("p", null, names(d.add))) : null,
      d.remove.length ? el("div", null, el("h4", "rm", `移出 ${d.remove.length} 人`), el("p", null, names(d.remove))) : null,
      d.remove.includes(session.me.id) ? banner("warn", "名单里移出了你自己：保存后你也看不到组内观点，之后可以在群组管理里重新加入。") : null,
      el("p", "sheet-note", "移出的成员会立即看不到组内观点；他们已打开的页面、搜索结果和收藏里的组内内容会一起失效。"), status), foot: [button("btn ghost", "返回修改", () => handle.close()), ok] });
  }
  q.addEventListener("input", paintList);
  name.addEventListener("input", paintDiff);
  paintChips(); paintList();
}

export function groupLogPage(page, { params }) {
  const g = groupById(params.id);
  const body = el("div");
  page.append(topbar("变更记录", { fallback: `/plaza/group/${params.id}` }), body);
  if (!isAdmin()) { body.append(stateBlock({ tone: "denied", title: "需要企业管理员权限" })); return; }
  read(() => groupLog[params.id] || [], { main: true }).then((items) => {
    body.replaceChildren(el("h2", "sec-h", g?.name || "群组", el("small", null, g?.archived_at ? "已归档" : "")));
    if (!items.length) body.append(stateBlock({ title: "还没有变更记录" }));
    for (const e of items) body.append(el("div", "log", el("p", null, el("b", null, people[e.actor].name), " ", e.what), el("small", null, when(e.at))));
  }, () => body.replaceChildren(stateBlock({ tone: "error", title: "记录没有加载出来" })));
}
