// Signed-in reading surface. No operator dashboard, token injection or worker routes.
import { reading, reader, readingList } from "./reading.mjs";
import { invalidate } from "./api.mjs";

const view = document.querySelector("#view");
const dialog = document.querySelector("#official");
const account = document.querySelector("#account");
account.textContent = globalThis.tangMember.nickname || "我的账户";
account.title = "管理我的账户";
const theme = document.querySelector("#theme");
const dark = () => document.documentElement.dataset.theme === "dark";
function label() { theme.textContent = dark() ? "浅色模式" : "深色模式"; }
theme.onclick = () => {
  const next = dark() ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem("lk.pc.theme", next);
  label();
};
label();

let pending;
function clearOfficial() {
  pending?.abort();
  pending = null;
  dialog.querySelector("p").textContent = "";
}
dialog.addEventListener("close", clearOfficial);
document.addEventListener("visibilitychange", () => { if (document.hidden) dialog.close(); });
async function showOfficial(article) {
  clearOfficial();
  const task = pending = new AbortController();
  const output = dialog.querySelector("p");
  output.textContent = "正在读取第 " + article.version + " 版正式摘要…";
  dialog.showModal();
  try {
    const res = await fetch("/v1/contents/" + article.id + "/versions/" + article.version + "/processing", {
      cache: "no-store", redirect: "error", signal: AbortSignal.any([task.signal, AbortSignal.timeout(12000)])
    });
    if (!res.ok) throw Error("unavailable");
    const data = await res.json();
    if (task !== pending) return;
    if (data.input_content_version !== article.version) throw Error("version");
    output.textContent = data.summary || "这一版还没有正式摘要。";
  } catch {
    if (task === pending) output.textContent = "无法读取这一版的正式摘要。";
  }
}

function route() {
  if (dialog.open) dialog.close();
  const id = /^#\/read\/([a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12})$/i.exec(location.hash)?.[1];
  if (id) return reader(view, id, { showOfficial });
  document.title = "成员阅读 · 领宽科技";
  return readingList(view, route, { member: true });
}
document.querySelector("#refresh").onclick = () => {
  invalidate();
  reading.list = null;
  route();
};
view.addEventListener("click", event => {
  if (event.target.closest('[data-act="reload"]')) document.querySelector("#refresh").click();
});
window.addEventListener("hashchange", route);
route();
